"""Storage accounting, reserve monitoring and bounded FIFO retention."""
import errno
import json
import math
import os
import re
import stat
import tempfile
import time

from . import common as C, protection, record_health

GB = 1024 ** 3  # legacy reserve is GiB; recording budgets below are decimal
UNITS = {'MB': 10**6, 'GB': 10**9, 'TB': 10**12}
DAY = 86400000
INTERVAL = 15
BATCH = 80

# Build the old database's totals exactly once. SQLite serializes initialization
# across services. Subsequent changes are atomic with the segment index itself.
SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS recording_totals AS
    SELECT cam, COUNT(*) AS count, SUM(COALESCE(size,0)) AS bytes FROM segments GROUP BY cam;
CREATE UNIQUE INDEX IF NOT EXISTS recording_totals_cam ON recording_totals(cam);
CREATE TABLE IF NOT EXISTS recording_unlink(id INTEGER PRIMARY KEY, path TEXT, root TEXT);
CREATE TABLE IF NOT EXISTS recording_deferred(
    id INTEGER PRIMARY KEY, path TEXT NOT NULL, failures INTEGER NOT NULL, retry_ms INTEGER NOT NULL);
CREATE TRIGGER IF NOT EXISTS clear_recording_deferral AFTER DELETE ON segments BEGIN
    DELETE FROM recording_deferred WHERE id=OLD.id;
END;
CREATE TABLE IF NOT EXISTS recording_identity(path TEXT PRIMARY KEY, inode INTEGER, mtime_ns INTEGER);
CREATE TABLE IF NOT EXISTS recording_clock(
    segment_id INTEGER PRIMARY KEY, old_start_ms INTEGER NOT NULL, old_dur_ms INTEGER NOT NULL);
CREATE TRIGGER IF NOT EXISTS forget_recording_clock AFTER DELETE ON segments BEGIN
    DELETE FROM recording_clock WHERE segment_id=OLD.id;
END;
CREATE TRIGGER IF NOT EXISTS recording_added AFTER INSERT ON segments BEGIN
    INSERT INTO recording_totals(cam,count,bytes) VALUES(NEW.cam,1,COALESCE(NEW.size,0))
    ON CONFLICT(cam) DO UPDATE SET count=count+1,bytes=bytes+COALESCE(NEW.size,0);
END;
CREATE TRIGGER IF NOT EXISTS recording_removed AFTER DELETE ON segments BEGIN
    UPDATE recording_totals SET count=count-1,bytes=bytes-COALESCE(OLD.size,0) WHERE cam=OLD.cam;
    DELETE FROM recording_identity WHERE path=OLD.path;
    DELETE FROM recording_unlink WHERE id=OLD.id AND path=OLD.path;
END;
CREATE TRIGGER IF NOT EXISTS recording_changed AFTER UPDATE OF size,cam ON segments BEGIN
    UPDATE recording_totals SET count=count-1,bytes=bytes-COALESCE(OLD.size,0) WHERE cam=OLD.cam;
    INSERT INTO recording_totals(cam,count,bytes) VALUES(NEW.cam,1,COALESCE(NEW.size,0))
    ON CONFLICT(cam) DO UPDATE SET count=count+1,bytes=bytes+COALESCE(NEW.size,0);
END;
COMMIT;
"""


def remember_file(path):
    """Remember the file actually indexed, to protect a subsequent replacement."""
    st = os.stat(path, follow_symlinks=False)
    C.db().execute('INSERT OR IGNORE INTO recording_identity VALUES(?,?,?)',
                   (os.fspath(path), st.st_ino, st.st_mtime_ns))


def settings():
    return {
        'retention_mode': C.setting('retention_mode'),
        'retention_days': int(C.setting('retention_days')),
        'retention_free_gb': int(C.setting('retention_free_gb')),
        'retention_limit': json.loads(C.setting('retention_limit', 'null')),
        'camera_limits': json.loads(C.setting('camera_limits', '{}')),
    }


def _budget(value):
    if not isinstance(value, dict):
        raise ValueError('Enter an amount and a storage unit.')
    amount, unit = value.get('value'), value.get('unit')
    if (type(amount) not in (int, float) or not isinstance(unit, str) or unit not in (*UNITS, '%')
            or not 0 < amount <= (100 if unit == '%' else 10**18 / UNITS[unit])
            or unit != '%' and amount * UNITS[unit] < 10**6):
        raise ValueError('Use at least 1 MB or a percentage above 0 and up to 100.')
    return {'value': amount, 'unit': unit}


def apply_settings(data):
    """Validate the entire policy before writing it in the settings transaction."""
    policy = settings()
    changes = {k: data[k] for k in policy if k in data}
    if not changes:
        return
    for k, minimum, maximum in [('retention_days', 1, 3650), ('retention_free_gb', 0, 100000)]:
        if k in changes:
            if not re.fullmatch('[0-9]{1,6}', str(changes[k])) or not minimum <= int(changes[k]) <= maximum:
                raise ValueError('Invalid storage reserve or retention period.')
            changes[k] = int(changes[k])
    if 'retention_limit' in changes and changes['retention_limit'] is not None:
        changes['retention_limit'] = _budget(changes['retention_limit'])
    if 'camera_limits' in changes:
        caps = changes['camera_limits']
        known = {r[0] for r in C.db().execute('SELECT id FROM cameras')}
        if not isinstance(caps, dict) or not set(caps) <= known:
            raise ValueError('Review your camera selection.')
        changes['camera_limits'] = {k: _budget(v) for k, v in caps.items()}
    policy.update(changes)
    mode = policy['retention_mode']
    if mode not in ('days', 'free', 'capacity', 'combined', 'never'):
        raise ValueError('Invalid retention mode.')
    if mode in ('capacity', 'combined') and not policy['retention_limit']:
        raise ValueError('Set the recording limit first.')
    if mode == 'free' and policy['retention_free_gb'] < 1:
        raise ValueError('Reserve at least 1 GiB in this mode.')
    if mode in ('free', 'capacity', 'combined'):
        total = C.disk_usage(C.recording_root())[0]
        if total and policy['retention_free_gb'] * GB >= total:
            raise ValueError('The reserve must be smaller than this volume.')
    for k, v in changes.items():
        C.set_setting(k, json.dumps(v) if k in ('retention_limit', 'camera_limits') else v)
    C.set_setting('retention_revision', int(C.setting('retention_revision', '0')) + 1)


def _bytes(limit, pool):
    if not limit:
        return None
    return int(limit['value'] * (pool / 100 if limit['unit'] == '%' else UNITS[limit['unit']]))


def _cameras(now):
    # Take only two indexed bounds and one 24 h range per camera. Do not
    # repeatedly aggregate years of footage when several clients poll /state.
    db = C.db()
    ids = db.execute("""
        SELECT id, enabled AND recording AS active FROM cameras
        UNION ALL SELECT cam,0 FROM recording_totals WHERE count>0 AND cam NOT IN (SELECT id FROM cameras)
    """).fetchall()
    for cid, active in ids:
        row = db.execute('SELECT bytes,count FROM recording_totals WHERE cam=?', (cid,)).fetchone()
        oldest = db.execute('SELECT start_ms FROM segments WHERE cam=? ORDER BY start_ms LIMIT 1',
                            (cid,)).fetchone()
        newest = db.execute('SELECT start_ms+dur_ms FROM segments WHERE cam=? ORDER BY start_ms DESC LIMIT 1',
                            (cid,)).fetchone()
        size, dur = db.execute("""SELECT SUM(size), SUM(dur_ms) FROM segments
                                 WHERE cam=? AND start_ms BETWEEN ? AND ? AND dur_ms>0""",
                               (cid, now - DAY, now)).fetchone()
        pending = 0
        if active:
            health = record_health.read(cid)
            # A stale heartbeat, or a just-indexed file from that heartbeat,
            # must not put a camera over budget a second time.
            if (0 <= now - health['heartbeat_ms'] < record_health.HEARTBEAT_MS
                    and (not newest or health['last_write_ms'] > newest[0])):
                pending = max(0, int(health['pending_bytes']))
        yield {'id': cid, 'active': bool(active), 'segments': row[1] if row else 0,
               'recordings': (row[0] if row else 0) + pending, 'pending_bytes': pending,
               'oldest_ms': oldest[0] if oldest else None, 'newest_ms': newest[0] if newest else None,
               'bitrate': round(size * 8000 / dur) if dur and size else None,
               'per_day': round(size * DAY / dur) if dur and size and active else 0}


def _margin(rate):
    # One pass of estimated writes plus scheduling leeway, capped at 5% by caller.
    return math.ceil(rate * (INTERVAL + 5) / 86400)


def usage():
    now = C.now_ms()
    root = C.recording_root()
    total, free, used = C.disk_usage(root)
    cfg = settings()
    mode = cfg['retention_mode']
    rows = list(_cameras(now))
    rec = sum(c['recordings'] for c in rows)
    rate = sum(c['per_day'] for c in rows)
    reserve = cfg['retention_free_gb'] * GB if mode in ('free', 'capacity', 'combined') else 0
    # Adding VeoVeo's own usage back prevents a percentage allocation from
    # shrinking whenever VeoVeo writes another file. Other users still matter.
    pool = max(0, min(total, free + rec) - reserve)
    cap = _bytes(cfg['retention_limit'], pool) if mode in ('capacity', 'combined') else None
    max_days = cfg['retention_days'] if mode in ('days', 'combined') else None
    available = total > 0 and os.path.isdir(root)
    result = json.loads(C.setting('storage_check', '{}'))
    status = 'unverified'
    if not available:
        status = 'offline'
    elif result.get('root') == root:
        status = result['status'] if now - result['ts'] < INTERVAL * 4000 else 'stale'
    if available and status not in ('offline', 'read_only'):
        if not free:
            status = 'full'
        elif status != 'blocked' and (reserve >= total or free < reserve + _margin(rate)):
            status = 'low'
    available = available and status not in ('offline', 'read_only', 'full')
    limits = [min(pool, cap if cap is not None else pool) / rate] if rate and available else []
    until = []
    if max_days:
        limits.append(max_days)
        next_row = protection.candidates(1)
        if next_row:
            until.append(next_row[0]['start_ms'] + next_row[0]['dur_ms'] + max_days * DAY - now)
    if rate and reserve:
        until.append((free - reserve - _margin(rate)) * DAY / rate)
    if rate and cap is not None:
        until.append((cap - rec - min(cap // 20, _margin(rate))) * DAY / rate)
    for c in rows:
        limit = _bytes(cfg['camera_limits'].get(c['id']), pool) if mode != 'never' else None
        c['limit_bytes'] = limit
        if c['per_day'] and limit is not None:
            limits.append(limit / c['per_day'])
            until.append((limit - c['recordings'] - min(limit // 20, _margin(c['per_day']))) * DAY / c['per_day'])
    estimated = min(limits) if rate and available else None
    for c in rows:
        c['days'] = (min(pool, cap if cap is not None else pool) / rate if c['per_day'] and available else None)
        if c['days'] is not None:
            if max_days:
                c['days'] = min(max_days, c['days'])
            if c['limit_bytes'] is not None:
                c['days'] = min(c['days'], c['limit_bytes'] / c['per_day'])
    return {
        'root': root, 'status': status, 'available': available,
        'total': total, 'free': free, 'recordings': rec,
        'pending_bytes': sum(c['pending_bytes'] for c in rows),
        'other': max(0, used - rec), 'segments': sum(c['segments'] for c in rows),
        'oldest_ms': min((c['oldest_ms'] for c in rows if c['oldest_ms'] is not None), default=None),
        'newest_ms': max((c['newest_ms'] for c in rows if c['newest_ms'] is not None), default=None),
        'per_day': rate, 'per_camera': rows, 'limit_bytes': cap, 'reserve_bytes': reserve, 'pool': pool,
        'days': estimated, 'forecast_partial': any(c['active'] and not c['per_day'] for c in rows),
        'cleanup_ms': now + max(0, round(min(until))) if until and available else None,
    }


def _probe(root):
    """Only the storage service has a writable mount, so probe from there."""
    if os.path.islink(root) or not os.path.isdir(root) or not C.disk_usage(root)[0]:
        return 'offline'
    try:
        if os.statvfs(root).f_flag & os.ST_RDONLY:
            return 'read_only'
        with tempfile.TemporaryFile(dir=root) as f:
            f.write(b'.')
            f.flush()
    except OSError as e:
        if e.errno in (errno.ENOSPC, errno.EDQUOT):
            return 'full'
        if e.errno in (errno.EROFS, errno.EACCES, errno.EPERM):
            return 'read_only'
        return 'offline'
    return 'ok'


def delete_segment(row, keep, version=None):
    def remove(current, keep):
        if version is not None and C.setting('retention_revision', '0') != version:
            return 0
        # Recheck after the batch selection, under the same write lock as
        # the hold and reader checks. Do not defer a perfectly good file
        # or deduct its bytes from a quota when the *successor* is offline.
        if not _latest_present(current['cam'], current['start_ms']):
            return 0
        freed = _delete_segment(current, keep) if journaled else 0
        if not freed and current['path'] not in keep:
            # A stale or replaced file must neither be unlinked nor occupy a
            # slot in every FIFO pass. Keep the index and retry with backoff.
            db.execute('''INSERT INTO recording_deferred VALUES(:id,:path,1,:now+600000)
                          ON CONFLICT(id) DO UPDATE SET
                          failures=MIN(7,failures+1),path=:path,
                          retry_ms=:now+MIN(21600000,600000 << failures)''',
                       {'id': current['id'], 'path': current['path'], 'now': C.now_ms()})
        return freed

    # The filesystem and SQLite cannot commit atomically. A tiny write-ahead
    # intent survives a crash between unlink() and COMMIT. The DELETE trigger
    # clears it atomically with the index row during normal operation.
    db = C.db()
    journaled = C.root_ok(row['path']) and os.path.isfile(row['path'])
    if journaled:
        db.execute('INSERT OR IGNORE INTO recording_unlink VALUES (?,?,?)',
                   (row['id'], row['path'], C.recording_root()))
    freed = protection.delete_segment(row, keep, remove)
    if not freed:
        db.execute('DELETE FROM recording_unlink WHERE id=? AND path=?', (row['id'], row['path']))
    return freed


def _finish_unlinks(root):
    db = C.db()
    pending = db.execute('SELECT id,path FROM recording_unlink WHERE root=? LIMIT ?',
                         (root, BATCH)).fetchall()
    for segment, path in pending:
        with db:
            db.execute('BEGIN IMMEDIATE')
            if not C.root_ok(path) or C.recording_root() != root:
                continue
            try:
                os.lstat(path)
            except FileNotFoundError:
                # Only the recorded intent, plus a present sibling on this
                # mount, is evidence for repairing a missing index entry.
                missing = db.execute('SELECT cam,start_ms FROM segments WHERE id=? AND path=?',
                                     (segment, path)).fetchone()
                if not missing or not _latest_present(*missing):
                    continue
                db.execute('DELETE FROM segments WHERE id=? AND path=?', (segment, path))
            except OSError:
                continue
            db.execute('DELETE FROM recording_unlink WHERE id=? AND path=?', (segment, path))



def _matches_volume(row):
    """Check a closed file on this volume, including identity where recorded."""
    path = row['path']
    if not path or not row['cam'] or (row['size'] or 0) <= 0 or (row['dur_ms'] or 0) <= 0:
        return False
    root = C.recording_root()
    rel = os.path.relpath(path, root)
    if not C.SAFE_ID.fullmatch(row['cam']):
        return False
    camera = re.escape(row['cam'])
    # Only recognized indexed segment names may be unlinked. Skip open parts,
    # aliases, linked files and files which changed since validation.
    pattern = camera + r'/\d{4}-\d{2}-\d{2}/\d{2}/(?:\d{4}|\d{13}-[a-f0-9]{16}-\d{8,})\.mp4'
    if (not C.root_ok(path) or os.path.realpath(path) != os.path.join(os.path.realpath(root), rel)
            or not re.fullmatch(pattern, rel)):
        return False
    try:
        st = os.stat(path, follow_symlinks=False)
        identity = C.db().execute('SELECT inode,mtime_ns FROM recording_identity WHERE path=?', (path,)).fetchone()
        if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size != row['size']
                or identity and tuple(identity) != (st.st_ino, st.st_mtime_ns)):
            return False
        return True
    except OSError:
        return False


def _latest_present(camera, after=None):
    # One indexed lookup, even for a camera with years of footage. A stale
    # last row is not proof that an older, real recording can be erased.
    latest = C.db().execute('SELECT * FROM segments WHERE cam=? ORDER BY start_ms DESC LIMIT 1',
                            (camera,)).fetchone()
    if not latest or (after is not None and latest['start_ms'] <= after):
        return False
    return _matches_volume(latest)


def _delete_segment(row, keep):
    path = row['path']
    if path in keep or not _matches_volume(row):
        return 0
    rel = os.path.relpath(path, C.recording_root())
    try:
        os.remove(path)
    except FileNotFoundError:
        # A disconnected filesystem is not evidence that the index is stale.
        return 0
    except OSError as e:
        C.log('storage', 'Could not delete a recording', str(e), 'warn')
        return 0
    C.db().execute('DELETE FROM segments WHERE id=?', (row['id'],))
    # A concurrent writer can still be finalizing another clip in today's tree.
    if not rel.startswith(row['cam'] + '/' + time.strftime('%Y-%m-%d') + '/'):
        prune_dirs(os.path.dirname(path))
    return row['size']


def prune_dirs(path):
    root = os.path.realpath(C.recording_root())
    for _ in range(2):
        if not C.root_ok(path) or os.path.realpath(path) == root:
            return
        try:
            os.rmdir(path)
        except OSError:
            return
        path = os.path.dirname(path)


def drop_orphan_events():
    for cam in C.db().execute('SELECT id FROM cameras').fetchall():
        cutoff = protection.orphan_cutoff(cam['id'])
        if not cutoff:
            continue
        events = C.db().execute('SELECT id, thumb FROM events WHERE cam=? AND start_ms < ? '
                                'ORDER BY start_ms LIMIT 100', (cam['id'], cutoff))
        for ev in events.fetchall():
            protection.delete_event(ev)
        C.db().execute('DELETE FROM gaps WHERE cam=? AND end_ms IS NOT NULL AND end_ms < ?', (cam['id'], cutoff))


def run_once():
    result = {'removed': 0, 'freed': 0}
    root = C.recording_root()
    status = _probe(root)
    if status in ('offline', 'read_only'):
        return dict(result, status=status, skipped='root unavailable')
    _finish_unlinks(root)
    version = C.setting('retention_revision', '0')
    mode = C.setting('retention_mode')
    if mode == 'never':
        return dict(result, status=status)
    # Never reinterpret malformed on-disk policy data as a zero-byte limit.
    try:
        cfg = settings()
        if (mode not in ('capacity', 'combined', 'days', 'free')
                or not 1 <= cfg['retention_days'] <= 3650
                or not 0 <= cfg['retention_free_gb'] <= 100000
                or not isinstance(cfg['camera_limits'], dict)):
            raise ValueError
        if mode in ('capacity', 'combined'):
            _budget(cfg['retention_limit'])
        for cap in cfg['camera_limits'].values():
            _budget(cap)
    except (TypeError, ValueError):
        return dict(result, status='blocked', skipped='invalid policy')
    start = time.monotonic()
    stats = usage()
    if not stats['total'] or stats['reserve_bytes'] >= stats['total']:
        return dict(result, status='low', skipped='invalid reserve or offline')
    left = BATCH
    blocked = False
    initial_free = stats['free']
    prior = json.loads(C.setting('storage_reclaim', '{}'))
    delayed = (prior.get('root') == root and prior.get('revision') == version
               and C.now_ms() < prior['until'] and initial_free <= prior['free'])
    relative = ((mode in ('capacity', 'combined') and cfg['retention_limit']['unit'] == '%')
                or any(value['unit'] == '%' for value in cfg['camera_limits'].values()))
    if delayed and relative:
        # A disappearing pool can otherwise make a percentage limit shrink
        # after each deletion, even though zero space was made available.
        return dict(result, status='blocked', skipped='awaiting storage reclaim')

    def clean(excess=None, cam=None, cutoff=None, reserve=False):
        nonlocal left, blocked
        if excess is not None and excess > 0 and not reserve:
            # An old index row whose file is missing or no longer matches is
            # not proof that another real segment needs to expire for size.
            # Reserve decisions use statvfs and never credit skipped paths.
            deferred = C.db().execute('''SELECT COALESCE(SUM(s.size),0)
                FROM recording_deferred d JOIN segments s ON s.id=d.id AND s.path=d.path
                WHERE d.retry_ms>? AND (? IS NULL OR s.cam=?)''', (C.now_ms(), cam, cam)).fetchone()[0]
            excess -= deferred
        if excess is not None and excess <= 0:
            return
        if not left or time.monotonic() - start >= 2:
            return
        if excess is not None and not reserve:
            # The newest row never enters the FIFO, so it never becomes a
            # deferred row. Do not let its stale size expire other cameras.
            for camera in stats['per_camera']:
                if camera['segments'] and (cam is None or camera['id'] == cam):
                    if time.monotonic() - start >= 2 or not _latest_present(camera['id']):
                        blocked = True
                        return
        batch = min(left, 16) if reserve or relative else left
        removed_before = result['removed']
        rows = protection.candidates(batch, cutoff, cam)
        for row in rows:
            if (C.setting('retention_revision', '0') != version or C.recording_root() != root
                    or time.monotonic() - start >= 2):
                return
            left -= 1
            freed = delete_segment(row, set(), version)
            if freed:
                result['freed'] += freed
                result['removed'] += 1
            if excess is not None:
                if freed:
                    excess -= freed
                elif not reserve and C.db().execute(
                        'SELECT 1 FROM recording_deferred WHERE id=? AND retry_ms>?',
                        (row['id'], C.now_ms())).fetchone():
                    excess -= row['size'] or 0
                if excess <= 0:
                    break
        if excess is not None and excess > 0 and (len(rows) < batch or result['removed'] == removed_before):
            blocked = True

    if mode in ('days', 'combined'):
        clean(cutoff=C.now_ms() - int(C.setting('retention_days')) * DAY)
    if result['removed']:
        stats = usage()
    for camera in stats['per_camera']:
        limit = camera['limit_bytes']
        if limit is not None:
            clean(camera['recordings'] - limit + min(limit // 20, _margin(camera['per_day'])), camera['id'])
    if result['removed']:
        stats = usage()
    cap = stats['limit_bytes']
    if cap is not None:
        clean(stats['recordings'] - cap + min(cap // 20, _margin(stats['per_day'])))
    if stats['reserve_bytes']:
        # If NAS snapshots keep blocks allocated, do not keep purging the
        # archive each pass. Retry after five minutes or a free-space increase.
        total, free, _ = C.disk_usage(root)
        target = stats['reserve_bytes'] + _margin(stats['per_day'])
        if target > free and total > stats['reserve_bytes']:
            if delayed:
                blocked = True
            elif not result['removed']:
                clean(target - free, reserve=True)
    if result['removed'] and (relative or stats['reserve_bytes']) and C.disk_usage(root)[1] <= initial_free:
        C.set_setting('storage_reclaim', json.dumps({'root': root, 'revision': version,
                                                    'until': C.now_ms() + 300000, 'free': initial_free}))
        blocked = True
    elif prior and not delayed:
        C.set_setting('storage_reclaim', '{}')
    if C.db().execute('SELECT 1 FROM recording_deferred LIMIT 1').fetchone():
        blocked = True
    if result['removed']:
        C.log('storage', 'Expired %d recordings' % result['removed'],
              '%.1f MiB · %s' % (result['freed'] / 2**20, mode))
    if time.monotonic() - start < 2:
        drop_orphan_events()
    return dict(result, status='blocked' if blocked else status)


def main():
    C.init_db()
    C.log('storage', 'Retention service started', C.setting('retention_mode'))
    from . import update_client
    update_client.ready()
    previous = ''
    while True:
        try:
            if C.recording_root() not in C.ALLOWED_ROOTS:
                state = 'offline'
            else:
                state = run_once()['status']
        except Exception as e:
            C.log('storage', 'Retention pass failed', str(e), 'error')
            state = 'stale'
        if previous != state:
            C.log('storage', 'Volume status', state, 'info' if state == 'ok' else 'warn')
            previous = state
        C.set_setting('storage_check', json.dumps({'root': C.recording_root(), 'status': state, 'ts': C.now_ms()}))
        request = C.setting('request_cleanup')
        for _ in range(INTERVAL):
            time.sleep(1)
            if request != C.setting('request_cleanup'):
                break
