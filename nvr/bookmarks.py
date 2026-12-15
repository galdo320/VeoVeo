"""Manual holds for the indexed segment covering a point on the timeline."""
from . import common as C, protection


def change(cam, data):
    stamp = data.get('start_ms')
    if not C.SAFE_ID.fullmatch(cam) or type(stamp) is not int or not 0 < stamp <= C.now_ms():
        raise ValueError('Select an existing recording.')
    if type(data.get('protected')) is not bool:
        raise ValueError('Choose protect or release.')
    db = C.db()
    with db:
        db.execute('BEGIN IMMEDIATE')
        segment = db.execute('SELECT start_ms, dur_ms FROM segments WHERE cam=? AND start_ms<=? '
                             'AND start_ms+dur_ms>? ORDER BY start_ms DESC LIMIT 1', (cam,stamp,stamp)).fetchone()
        if not segment:
            raise ValueError('No saved video here.')
        a = segment[0]
        b = a + segment[1]
        # Auto-created SQLite event IDs are positive. Negative IDs share the same
        # protection predicate and transactional deletion guard without fake events.
        db.execute('DELETE FROM event_protection WHERE cam=? AND event_id<0 AND start_ms=?', (cam,a))
        until = 0
        if data['protected']:
            until = C.now_ms()+protection.HOLD_MS
            db.execute('INSERT INTO event_protection(event_id,cam,start_ms,end_ms,until_ms) '
                       'SELECT MIN(0,COALESCE(MIN(event_id),0))-1,?,?,?,? FROM event_protection',
                       (cam,a,b,until))
        db.execute('DELETE FROM event_protection WHERE event_id<0 AND until_ms<=?', (C.now_ms(),))
    return {'ok': True, 'start_ms': a, 'end_ms': b, 'protected_until_ms': until}
