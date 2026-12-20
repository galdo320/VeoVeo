"""Small, cross-service health samples. A fresh playlist is never proof of recording."""
import json

from . import common as C

# Buffered fragments usually arrive on keyframes. A stalled service cannot
# leave a permanent 'recording' badge in the database.
HEARTBEAT_MS = 8500
FRAME_MS = 10000
WRITE_MS = 18000


def empty():
    return dict(heartbeat_ms=0, last_write_ms=0, last_frame_ms=0, reconnects=0,
                last_error='', started_ms=0, last_reconnect_ms=0, last_recovery_ms=0,
                valid=False, active=False,
                last_validated_ms=0, fps=0, bitrate_bps=0, state='starting',
                pending_bytes=0)


def read(cam_id):
    result = empty()
    try:
        sample = json.loads(C.setting('recorder_health_' + cam_id, '{}'))
        now = C.now_ms()
        if not isinstance(sample, dict):
            return result
        sample['valid'] = bool(sample.get('valid') and sample.get('active')
                               and sample.get('state') == 'recording' and all(
                                   0 <= now - sample.get(key, 0) < limit
                                   for key, limit in [('heartbeat_ms', HEARTBEAT_MS),
                                                      ('last_frame_ms', FRAME_MS),
                                                      ('last_write_ms', WRITE_MS)]))
        result.update(sample)
        return result
    except (TypeError, ValueError):
        return result


def publish(cam_id, sample):
    sample['heartbeat_ms'] = C.now_ms()
    C.set_setting('recorder_health_' + cam_id, json.dumps(sample, separators=(',', ':')))


def reserving_input(cam_id):
    """Give the main writer priority over optional RTSP readers during recovery."""
    sample = read(cam_id)
    if not sample['active']:
        return False  # Streaming only, or a legacy writer without health reports.
    if not sample['valid']:
        return True
    # Let the new input settle before adding any camera sessions. Local
    # consumers of its socket and rolling playlist can join immediately.
    return bool(sample['last_reconnect_ms'] and 0 <= C.now_ms() - sample['started_ms'] < 15000)
