"""One-time setup for a new recorder. Only a verifier goes into SQLite."""
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import stat

from . import common as C

FILENAME = 'VeoVeo-Setup.txt'
KEY = 'first_run_verifier'
CODE = re.compile(r'[A-Za-z0-9_-]{32}')


def _path():
    root = os.getenv('VEO_SETUP_DIR')
    return Path(root) / FILENAME if root else None


def _empty():
    return C.db().execute('SELECT 1 FROM users LIMIT 1').fetchone() is None


def pending():
    return bool(_path() and _empty() and C.setting(KEY))


def _digest(code):
    return hashlib.sha256(code.encode('ascii')).hexdigest()


def _owned(path, verifier):
    """Never follow a link, accept a user-created code or remove a replacement."""
    if not path or not verifier:
        return False
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != 33:
                return False
            data = file.read(34)
            if not data.endswith(b'\n'):
                return False
            expected = _digest(data[:-1].decode('ascii')) + ':' + str(info.st_ino)
            return hmac.compare_digest(expected, verifier) and os.path.samestat(info, path.lstat())
    except (OSError, UnicodeError):
        return False


def _retire(path, verifier):
    # Commit the account before removing its file. The verifier is already
    # invalid at this point, including if the volume became read-only.
    if _owned(path, verifier):
        try:
            path.unlink()
        except OSError:
            C.log('web', 'The used setup file could not be removed.', level='warning')


def _provision(path, web_dir):
    if not path.is_absolute() or path.resolve().is_relative_to(Path(web_dir).resolve()):
        raise RuntimeError('VEO_SETUP_DIR must be an absolute directory outside the web folder.')
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if _owned(path, C.setting(KEY)):
        return
    code = secrets.token_urlsafe(24)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        raise RuntimeError('The setup file does not belong to this installation. Move it aside and restart.') from None
    with os.fdopen(fd, 'wb') as file:
        # On a NAS the admin who extracted the private setup directory
        # must be able to read the one-time code created by the container.
        if os.geteuid() == 0 and os.environ.get('VEO_SETUP_FOLDER_OWNER') == '1':
            owner = path.parent.stat()
            if owner.st_uid:
                os.fchown(fd, owner.st_uid, -1)
        file.write((code+'\n').encode('ascii'))
        file.flush()
        os.fsync(fd)
        C.set_setting(KEY, _digest(code) + ':' + str(os.fstat(fd).st_ino))


def _create(password):
    digest, salt = C.hash_password(password)
    C.db().execute('INSERT INTO users(name,hash,salt,created_ms) VALUES (?,?,?,?)',
                   ('admin', digest, salt, C.now_ms()))
    C.db().execute('DELETE FROM settings WHERE k=?', (KEY,))


def bootstrap(web_dir):
    db = C.db()
    with db:
        db.execute('BEGIN IMMEDIATE')
        if not _empty():
            return
        password = os.getenv('NVR_PASSWORD', '')
        path = _path()
        if not password.strip() or password.strip() == 'change-me-before-first-start':
            if not path:
                raise RuntimeError('Set VEO_SETUP_DIR or NVR_PASSWORD before the first start.')
            _provision(path, web_dir)
            return
        verifier = C.setting(KEY)
        _create(password)
    _retire(path, verifier)
    C.log('web', 'Created the first user', 'admin')


def claim(data):
    """Recheck under a database write lock so two tabs cannot both claim."""
    if not pending():
        return 'closed'
    code = data.get('code')
    if not isinstance(code, str) or not CODE.fullmatch(code.strip()):
        return 'code'
    digest = _digest(code.strip())
    verifier = C.setting(KEY)
    if not verifier or not hmac.compare_digest(verifier.partition(':')[0], digest):
        return 'code'
    password = data.get('password')
    if (not isinstance(password, str) or len(password.strip()) < 12 or len(password) > 256
            or not password.isprintable() or password == 'change-me-before-first-start'
            or password.strip() == code.strip()):
        return 'password'
    if password != data.get('confirm'):
        return 'confirm'
    db = C.db()
    path = _path()
    with db:
        db.execute('BEGIN IMMEDIATE')
        if not _empty() or verifier != C.setting(KEY):
            return 'closed'
        if not _owned(path, verifier):
            return 'file'
        _create(password)
    _retire(path, verifier)
    C.log('web', 'Created the first user', 'admin')
    return None
