"""VeoVeo — shared core: config, database, credential encryption, helpers.

Standard library only (plus numpy in the motion worker). Nothing here talks to
the network; everything writes inside the authorized recording root.
"""
import hashlib, hmac, json, os, re, secrets, sqlite3, subprocess, sys, threading, time
from urllib.parse import urlsplit
from . import clock

DATA_DIR = os.environ.get('NVR_DATA', '/config')
LIVE_DIR = os.environ.get('NVR_LIVE', '/dev/shm/veoveo')
CACHE_DIR = os.environ.get('NVR_CACHE', os.path.join(LIVE_DIR, 'cache'))
PORT = int(os.environ.get('NVR_PORT', '8099'))
# Folders the operator mounted for recordings. The UI can only pick from these.
ALLOWED_ROOTS = [p for p in os.environ.get('NVR_ROOTS', '/recordings').split(':') if p]
SEGMENT_SECONDS = int(os.environ.get('NVR_SEGMENT_SECONDS', '60'))
FFMPEG = os.environ.get('NVR_FFMPEG', 'ffmpeg')
FFPROBE = os.environ.get('NVR_FFPROBE', 'ffprobe')
DB_PATH = os.path.join(DATA_DIR, 'veoveo.db')
KEY_PATH = os.path.join(DATA_DIR, 'secret.key')
THUMB_DIRNAME = '.thumbs'

DEFAULTS = {
    'root': ALLOWED_ROOTS[0] if ALLOWED_ROOTS else '/recordings',
    'retention_mode': 'free',        # days | free | never
    'retention_days': '30',
    'retention_free_gb': '5',
    'timezone': clock.NAME,
}


def now_ms():
    return int(time.time() * 1000)


def ensure_dirs():
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(LIVE_DIR, exist_ok=True)
    os.makedirs(CACHE_DIR, exist_ok=True)


# ───────────────────────────── database ─────────────────────────────
SCHEMA = """
CREATE TABLE IF NOT EXISTS cameras (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, host TEXT, username TEXT, secret BLOB,
  url_main TEXT, url_sub TEXT, enabled INT DEFAULT 1, recording INT DEFAULT 1, audio INT DEFAULT 1,
  motion_enabled INT DEFAULT 1, sensitivity INT DEFAULT 50, min_duration INT DEFAULT 2,
  cooldown INT DEFAULT 30, zones TEXT DEFAULT '[]', added_ms INT,
  video_codec TEXT, width INT, height INT, audio_codec TEXT, sort INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS segments (
  id INTEGER PRIMARY KEY, cam TEXT, path TEXT UNIQUE, start_ms INT, dur_ms INT, size INT);
CREATE INDEX IF NOT EXISTS seg_cam_start ON segments(cam, start_ms);
CREATE TABLE IF NOT EXISTS segment_readers (
  cam TEXT, start_ms INT, end_ms INT, until_ms INT, token TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS gaps (
  id INTEGER PRIMARY KEY, cam TEXT, start_ms INT, end_ms INT);
CREATE INDEX IF NOT EXISTS gap_cam_start ON gaps(cam, start_ms);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, cam TEXT, start_ms INT, end_ms INT, peak REAL, thumb TEXT);
CREATE INDEX IF NOT EXISTS ev_cam_start ON events(cam, start_ms);
CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS users (name TEXT PRIMARY KEY, hash BLOB, salt BLOB, created_ms INT);
CREATE TABLE IF NOT EXISTS log (
  id INTEGER PRIMARY KEY, ts_ms INT, source TEXT, message TEXT, detail TEXT, level TEXT);
CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, user TEXT, expires_ms INT);
CREATE TABLE IF NOT EXISTS viewer_links (
  id TEXT PRIMARY KEY, token TEXT UNIQUE NOT NULL, origin TEXT NOT NULL,
  kind TEXT NOT NULL, created_ms INT NOT NULL, expires_ms INT NOT NULL, family TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS worker_state (
  cam TEXT, role TEXT, state TEXT, since_ms INT, detail TEXT, PRIMARY KEY (cam, role));
"""

_local = threading.local()


def db():
    conn = getattr(_local, 'conn', None)
    if conn is None:
        ensure_dirs()
        conn = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('PRAGMA busy_timeout=15000')
        conn.execute('PRAGMA synchronous=NORMAL')
        _local.conn = conn
    return conn


def close_db():
    conn = getattr(_local, 'conn', None)
    if conn is not None:
        conn.close()
        _local.conn = None


def init_db():
    from . import ai, protection, storage
    if os.getenv('VEO_MIGRATE_COPY') == '1':
        from . import upgrade_data
        upgrade_data.migrate_copy(DATA_DIR)
    c = db()
    c.executescript(SCHEMA)
    c.executescript(protection.SCHEMA)
    c.executescript(storage.SCHEMA)
    c.executescript(ai.SCHEMA)
    for k, v in DEFAULTS.items():
        c.execute('INSERT OR IGNORE INTO settings(k, v) VALUES (?, ?)', (k, v))
    return c


def setting(key, default=None):
    r = db().execute('SELECT v FROM settings WHERE k=?', (key,)).fetchone()
    return r['v'] if r else (default if default is not None else DEFAULTS.get(key))


def set_setting(key, value):
    db().execute('INSERT INTO settings(k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v',
                 (key, str(value)))


def redact_streams(text):
    """FFmpeg errors can include an entire input URL, including query tokens."""
    return re.sub(r'(?is)rtsps?://.*', '[camera stream]', text or '')


def log(source, message, detail='', level='info'):
    source, message, detail = map(redact_streams, (source, message, detail))
    try:
        db().execute('INSERT INTO log(ts_ms, source, message, detail, level) VALUES (?,?,?,?,?)',
                     (now_ms(), source, message, detail, level))
        db().execute('DELETE FROM log WHERE id < (SELECT MAX(id) - 2000 FROM log)')
    except Exception:
        pass
    sys.stderr.write('[%s] %s %s\n' % (source, message, detail))
    sys.stderr.flush()


def set_worker_state(cam, role, state, detail=''):
    db().execute('INSERT INTO worker_state(cam, role, state, since_ms, detail) VALUES (?,?,?,?,?) '
                 'ON CONFLICT(cam, role) DO UPDATE SET state=excluded.state, detail=excluded.detail, '
                 'since_ms=CASE WHEN worker_state.state=excluded.state THEN worker_state.since_ms ELSE excluded.since_ms END',
                 (cam, role, state, now_ms(), redact_streams(detail)))


# ───────────────────────── credential encryption ─────────────────────────
# Keystream + tag built from HMAC-SHA256 (encrypt-then-MAC). Key lives in a
# 0600 file outside the database, so a copy of the database alone is useless.
def _key():
    ensure_dirs()
    if not os.path.exists(KEY_PATH):
        fd = os.open(KEY_PATH, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'wb') as f:
            f.write(secrets.token_bytes(32))
    os.chmod(KEY_PATH, 0o600)
    with open(KEY_PATH, 'rb') as f:
        return f.read()


def _stream(key, nonce, n):
    out, ctr = b'', 0
    while len(out) < n:
        out += hmac.new(key, b'S' + nonce + ctr.to_bytes(4, 'big'), hashlib.sha256).digest()
        ctr += 1
    return out[:n]


def encrypt(text):
    if text is None:
        return None
    key, nonce = _key(), secrets.token_bytes(16)
    data = text.encode()
    ct = bytes(a ^ b for a, b in zip(data, _stream(key, nonce, len(data))))
    tag = hmac.new(key, b'T' + nonce + ct, hashlib.sha256).digest()[:16]
    return nonce + tag + ct


def decrypt(blob):
    if not blob:
        return ''
    key = _key()
    nonce, tag, ct = blob[:16], blob[16:32], blob[32:]
    if not hmac.compare_digest(tag, hmac.new(key, b'T' + nonce + ct, hashlib.sha256).digest()[:16]):
        raise ValueError('credential tampered or wrong key')
    return bytes(a ^ b for a, b in zip(ct, _stream(key, nonce, len(ct)))).decode()


def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    return hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32), salt


# Package Center passes a verifier, never its plaintext password. The tag
# exceeds the length of every existing 16-byte scrypt salt.
DSM_SALT_TAG = b'pbkdf2-sha256:600000:'


def check_password(password, stored_hash, salt):
    if not isinstance(salt, bytes) or not isinstance(stored_hash, bytes):
        return False
    if salt.startswith(DSM_SALT_TAG):
        raw = salt[len(DSM_SALT_TAG):]
        if len(raw) not in (8, 16):
            return False
        h = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), raw, 600000, dklen=32)
    elif len(salt) == 16:
        h, _ = hash_password(password, salt)
    else:
        return False
    return hmac.compare_digest(h, stored_hash)


# ───────────────────────── recording root safety ─────────────────────────
def recording_root():
    return setting('root')


def root_ok(path):
    """True when path is inside the authorized recording root (symlinks resolved)."""
    root = os.path.realpath(recording_root())
    p = os.path.realpath(path)
    return p == root or p.startswith(root + os.sep)


def allowed_root_choices():
    # Existing camera folders are not alternative recording volumes.
    return [p for p in ALLOWED_ROOTS if os.path.isdir(p)]


def cam_dir(cam_id):
    return os.path.join(recording_root(), cam_id)


def live_dir(cam_id, quality):
    return os.path.join(LIVE_DIR, 'live', cam_id, quality)


def disk_usage(path):
    try:
        st = os.statvfs(path)
        total = st.f_blocks * st.f_frsize
        free = st.f_bavail * st.f_frsize
        return total, free, total - free
    except OSError:
        return 0, 0, 0


# ───────────────────────────── ffprobe ─────────────────────────────
def probe(url, timeout=15, rtsp=True):
    cmd = [FFPROBE, '-v', 'error', '-print_format', 'json', '-show_streams', '-show_format']
    if rtsp and url.startswith('rtsp'):
        cmd += ['-rtsp_transport', 'tcp']
    cmd += ['-i', url]
    p = subprocess.run(cmd, capture_output=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode('utf-8', 'replace').strip().splitlines()[-1] if p.stderr else 'ffprobe failed')
    return json.loads(p.stdout.decode())


def stream_info(url, timeout=15):
    info = probe(url, timeout)
    v = next((s for s in info['streams'] if s.get('codec_type') == 'video'), None)
    a = next((s for s in info['streams'] if s.get('codec_type') == 'audio'), None)
    if not v:
        raise RuntimeError('no video stream')
    fps = 0.0
    try:
        num, den = v.get('avg_frame_rate', '0/1').split('/')
        fps = round(float(num) / float(den), 2) if float(den) else 0.0
    except Exception:
        pass
    try:
        rate = int(v.get('bit_rate') or info.get('format', {}).get('bit_rate') or 0)
    except (TypeError, ValueError):
        rate = 0
    if not fps:
        try:
            n, d = v['r_frame_rate'].split('/')
            fps = round(int(n)/int(d), 2)
        except (KeyError, ValueError, ZeroDivisionError):
            pass
    return {
        'bitrate_bps': max(0, rate),
        'video_codec': v.get('codec_name', ''), 'width': int(v.get('width') or 0),
        'height': int(v.get('height') or 0), 'fps': fps,
        'audio_codec': a.get('codec_name', '') if a else '',
    }


def input_args(url):
    args = ['-nostdin', '-fflags', '+genpts']
    if url.startswith('rtsp'):
        args += ['-analyzeduration', '600000', '-probesize', '512000',
                 '-rtsp_transport', 'tcp', '-timeout', '10000000', '-use_wallclock_as_timestamps', '0']
    args += ['-i', url]
    return args


def cam_urls(cam):
    """Decrypted (main, sub) RTSP URLs for a camera row."""
    if cam['secret']:
        d = json.loads(decrypt(cam['secret']))
        return d.get('main') or '', d.get('sub') or ''
    return cam['url_main'] or '', cam['url_sub'] or ''


def mask_url(url):
    """Only expose the endpoint. Some cameras include secrets even in the path."""
    if not url:
        return ''
    try:
        parts = urlsplit(url)
        if parts.scheme in ('rtsp', 'rtsps') and parts.hostname:
            return '%s://%s/…' % (parts.scheme, parts.netloc.rsplit('@', 1)[-1])
    except ValueError:
        pass
    return '[camera stream]'


def media_fd(fd):
    """Refer only to the open descriptor inherited by the media reader."""
    # A minimal Linux image can mount proc without creating /dev/fd.
    return ('/proc/self/fd/' if sys.platform.startswith('linux') else '/dev/fd/') + str(fd)


def spawn(cmd, **kw):
    """Never run Python callbacks in the forked child of a threaded worker."""
    if sys.platform.startswith('linux'):
        cmd = [sys.executable, '-B', '-m', 'nvr.child', str(os.getpid()), *cmd]
    return subprocess.Popen(cmd, **kw)


def kill_stale(marker, quality):
    """Only match a prior FFmpeg writer for this worker's exact HLS output."""
    if not os.path.isdir('/proc'):
        return 0
    target = r'main/index\.m3u8' if quality == 'main' else r'(?:sub/index\.m3u8|snapshot\.jpg)'
    output = re.compile(re.escape(os.path.join(marker, '')) + r'[a-z0-9][a-z0-9_-]{0,31}/' + target)
    killed = 0
    for pid in os.listdir('/proc'):
        if not pid.isdigit() or int(pid) == os.getpid():
            continue
        try:
            with open('/proc/%s/cmdline' % pid, 'rb') as f:
                cmd = f.read().decode('utf-8', 'replace').rstrip('\0').split('\0')
        except OSError:
            continue
        if os.path.basename(cmd[0]) == os.path.basename(FFMPEG) and output.fullmatch(cmd[-1]):
            try:
                os.kill(int(pid), 9)
                killed += 1
            except OSError:
                pass
    return killed


SAFE_ID = re.compile(r'^[a-z0-9][a-z0-9_-]{0,31}$')


def new_cam_id(name, existing):
    base = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')[:24] or 'cam'
    cid, n = base, 2
    while cid in existing or not SAFE_ID.match(cid):
        cid = '%s-%d' % (base, n)
        n += 1
    return cid
