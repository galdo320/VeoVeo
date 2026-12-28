"""Manual holds on motion events and their corresponding recording segments.

The guard applies to the indexed footage on the recording volume. It does not
create a backup, reconstruct missing footage or guarantee spare disk space.
"""
import os
import stat

from . import common as C

HOLD_MS = 60 * 86400 * 1000
PRE_ROLL_MS = 5000
# Independent feeds can arrive in either order. An AI alert may be late
# enough to miss a passing vehicle even when the archive is continuous.
ANALYSIS_PRE_ROLL_MS = 20000
POST_ROLL_MS = 20000

# Separate table so an existing database can be upgraded by any worker.
# Removing an event clears its hold even if SQLite reuses its numeric ID.
SCHEMA = """
CREATE TABLE IF NOT EXISTS event_protection (
  event_id INTEGER PRIMARY KEY, cam TEXT NOT NULL, start_ms INT NOT NULL,
  end_ms INT NOT NULL, until_ms INT NOT NULL);
CREATE INDEX IF NOT EXISTS hold_end ON event_protection(cam, end_ms);
CREATE INDEX IF NOT EXISTS retention_start ON segments(start_ms);
CREATE TRIGGER IF NOT EXISTS clear_event_hold AFTER DELETE ON events
BEGIN DELETE FROM event_protection WHERE event_id = OLD.id; END;
"""

# Evaluate against segment bounds so holds also cover footage indexed later.
# A hold on one camera never protects simultaneous recordings elsewhere.
# Preserve holds and active exports made against the old time of a repaired
# file as well. Never let an index correction shorten an existing hold.
_UNHELD = """NOT EXISTS (
    SELECT 1 FROM event_protection p WHERE p.cam = s.cam AND p.until_ms > :now
    AND ((p.end_ms > s.start_ms AND p.start_ms < s.start_ms + s.dur_ms) OR EXISTS (
        SELECT 1 FROM recording_clock c WHERE c.segment_id=s.id
        AND p.end_ms > c.old_start_ms AND p.start_ms < c.old_start_ms + c.old_dur_ms))
) AND NOT EXISTS (
    SELECT 1 FROM segment_readers r WHERE r.cam = s.cam AND r.until_ms > :now
    AND ((r.end_ms > s.start_ms AND r.start_ms < s.start_ms + s.dur_ms) OR EXISTS (
        SELECT 1 FROM recording_clock c WHERE c.segment_id=s.id
        AND r.end_ms > c.old_start_ms AND r.start_ms < c.old_start_ms + c.old_dur_ms))
)"""


def lead_ms(event_id, start):
    row = C.db().execute('SELECT person OR vehicle OR animal FROM event_ai '
                         'WHERE event_id=?', (event_id,)).fetchone()
    pending = not row and C.setting('ai_enabled') == '1' and 0 <= C.now_ms()-start <= 900000
    return ANALYSIS_PRE_ROLL_MS if pending or (row and row[0]) else PRE_ROLL_MS


def patch(handler, event_id, data):
    if not isinstance(data, dict) or not isinstance(data.get('protected'), bool):
        return handler.send_error_json(400, 'protected must be true or false')
    db = C.db()
    with db:
        db.execute('BEGIN IMMEDIATE')
        event = db.execute('SELECT * FROM events WHERE id=?', (event_id,)).fetchone()
        until = 0
        if event and data['protected']:
            until = C.now_ms() + HOLD_MS
            db.execute('INSERT OR REPLACE INTO event_protection '
                       '(event_id, cam, start_ms, end_ms, until_ms) VALUES (?, ?, ?, ?, ?)',
                       (event_id, event['cam'], event['start_ms'] - lead_ms(event_id, event['start_ms']),
                        (event['end_ms'] or event['start_ms']) + POST_ROLL_MS, until))
        elif event:
            db.execute('DELETE FROM event_protection WHERE event_id=?', (event_id,))
    if event is None:
        return handler.send_error_json(404, 'No such event')
    return handler.send_json({'ok': True, 'id': event_id, 'protected_until_ms': until})


def candidates(limit, cutoff=None, cam=None, *, excluded=()):
    """Filter out protected and newest segments *before* applying the batch cap."""
    sql = 'SELECT s.* FROM segments s WHERE '
    if cutoff is not None:
        sql += 's.start_ms < :cutoff AND s.start_ms+s.dur_ms <= :cutoff AND '
    if cam is not None:
        sql += 's.cam=:cam AND '
    params = {'now': C.now_ms(), 'limit': limit, 'cutoff': cutoff, 'cam': cam}
    if excluded:
        # Omit blocked cameras before taking the oldest rows. IDs always
        # remain bound values, including ones from a previous installation.
        skip = {f'skip{i}': cid for i, cid in enumerate(excluded)}
        sql += 's.cam NOT IN (' + ','.join(':' + key for key in skip) + ') AND '
        params.update(skip)
    sql += _UNHELD + """ AND NOT EXISTS (
        SELECT 1 FROM recording_deferred d WHERE d.id=s.id AND d.path=s.path AND d.retry_ms>:now
    ) AND EXISTS (
        SELECT 1 FROM segments newer WHERE newer.cam=s.cam AND newer.start_ms>s.start_ms
    ) ORDER BY s.start_ms, s.id LIMIT :limit"""
    return C.db().execute(sql, params).fetchall()


def orphan_cutoff(cam):
    """A held segment must not indefinitely retain unrelated event thumbnails."""
    row = C.db().execute('SELECT MIN(s.start_ms) FROM segments s WHERE s.cam=:cam AND ' + _UNHELD,
                         {'cam': cam, 'now': C.now_ms()}).fetchone()
    return row[0]


def delete_segment(row, keep, remove):
    """A hold may have been placed after the deletion batch was read."""
    db = C.db()
    with db:
        db.execute('BEGIN IMMEDIATE')
        current = db.execute('SELECT s.* FROM segments s WHERE s.id=:id AND s.path=:path AND '
                             'EXISTS (SELECT 1 FROM segments newer WHERE newer.cam=s.cam AND newer.start_ms>s.start_ms) AND ' + _UNHELD,
                             {'id': row['id'], 'path': row['path'], 'now': C.now_ms()}).fetchone()
        return remove(current, keep) if current else 0


def delete_event(event):
    """Keep explicit holds and other events with actual footage in a held segment."""
    db = C.db()
    with db:
        db.execute('BEGIN IMMEDIATE')
        orphan = db.execute("""
            SELECT e.cam,e.start_ms FROM events e WHERE e.id=? AND e.thumb IS ?
            AND NOT EXISTS (
                SELECT 1 FROM event_protection p WHERE p.event_id=e.id AND p.until_ms>?
            )
            AND NOT EXISTS (
                SELECT 1 FROM segments s WHERE s.cam=e.cam
                AND s.start_ms < COALESCE(e.end_ms, e.start_ms+1)
                AND s.start_ms+s.dur_ms > e.start_ms
            )
        """, (event['id'], event['thumb'], C.now_ms())).fetchone()
        if not orphan:
            return
        path = event['thumb']
        if path:
            root = C.recording_root()
            rel = os.path.relpath(path, root)
            name = '%d.jpg' % orphan['start_ms']
            if (not C.SAFE_ID.fullmatch(orphan['cam']) or not C.root_ok(path)
                    or rel != os.path.join(C.THUMB_DIRNAME, orphan['cam'], name)
                    or os.path.realpath(path) != os.path.join(os.path.realpath(root), rel)):
                return
            try:
                metadata = os.lstat(path)
                if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
                    return
                os.remove(path)
            except FileNotFoundError:
                pass
            except OSError:
                return  # retain the index entry and retry the file on the next pass
        db.execute('DELETE FROM events WHERE id=?', (event['id'],))
