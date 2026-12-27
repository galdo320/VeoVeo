"""One-time desktop setup and administrator enrollment through Package Center."""
from contextlib import contextmanager
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat

from . import common as C, native

FILENAME = 'VeoVeo-Setup.txt'
KEY = 'first_run_verifier'
CODE = re.compile(r'[A-Za-z0-9_-]{32}')
OWNER = 'administrator_name'
RECOVERY_FILE = 'VeoVeo-Recovery.txt'
RECOVERY_KEY = 'dsm_recovery_verifier'
RECOVERY_SAVED = 'dsm_recovery_saved'
PASSKEYS = 'passkeys_v1'
USERNAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{2,31}')
TOKEN = re.compile(r'[A-Za-z0-9_-]{43}')
ENROLLMENT = re.compile(rb'([A-Za-z0-9][A-Za-z0-9_.-]{2,31})\n((?:[0-9a-fA-F]{16}){1,2})\n([0-9a-fA-F]{64})\n')


def administrator():
    return C.setting(OWNER, 'admin')


def recovery_available():
    return bool((native.BUNDLED or os.getenv('VEO_DSM_ACCOUNT')) and C.setting(RECOVERY_KEY) and not _empty())


def _path():
    root = os.getenv('VEO_SETUP_DIR')
    return Path(root) / FILENAME if root else None


def _empty():
    return C.db().execute('SELECT 1 FROM users LIMIT 1').fetchone() is None


def pending():
    return bool(not os.getenv('VEO_DSM_ACCOUNT') and _path() and _empty() and C.setting(KEY))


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
    if os.getenv('VEO_DSM_ACCOUNT'):
        return _bootstrap_dsm(web_dir)
    if native.BUNDLED and not _empty():
        with _private_folder(_path().parent, web_dir) as folder:
            with _account_change(folder) as (_, published):
                try:
                    if not _matches(folder, C.setting(RECOVERY_KEY)):
                        raise RuntimeError('Unexpected recovery file.')
                except FileNotFoundError:
                    published.append(_issue_recovery(folder))
        return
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
    def create():
        if not _empty() or verifier != C.setting(KEY):
            return 'closed'
        if not _owned(path, verifier):
            return 'file'
        _create(password)
    if native.BUNDLED:
        with _private_folder(path.parent, os.environ['NVR_WEB']) as folder:
            with _account_change(folder) as (_, published):
                if error := create():
                    return error
                C.set_setting(OWNER, 'admin')
                published.append(_issue_recovery(folder))
    else:
        with db:
            db.execute('BEGIN IMMEDIATE')
            if error := create():
                return error
    _retire(path, verifier)
    C.log('web', 'Created the first user', 'admin')
    return None


@contextmanager
def _private_folder(path, web_dir):
    """Pin the protected mount while inspecting and replacing its files."""
    if not path.is_absolute() or path.resolve().is_relative_to(Path(web_dir).resolve()):
        raise RuntimeError('Expected a private DSM folder outside the web directory.')
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if stat.S_IMODE(info.st_mode) != 0o700:
            raise RuntimeError('Expected private DSM folder permissions.')
        yield fd
    finally:
        os.close(fd)


def _read_private(folder, name):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=folder), 'rb') as file:
        info = os.fstat(file.fileno())
        if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_uid != os.fstat(folder).st_uid or info.st_nlink != 1 or info.st_size > 132):
            raise RuntimeError('Check private DSM file permissions and ownership.')
        data = file.read(133)
        if len(data) != info.st_size or not os.path.samestat(info, os.stat(name, dir_fd=folder, follow_symlinks=False)):
            raise RuntimeError('DSM file changed during setup.')
        return data, info


def _verified_file(folder, verifier):
    data, info = _read_private(folder, RECOVERY_FILE)
    if not re.fullmatch(rb'[A-Za-z0-9_-]{43}\n', data):
        return None
    expected = hashlib.sha256(data[:-1]).hexdigest() + ':' + str(info.st_ino)
    return data if hmac.compare_digest(expected, verifier or '') else None


def _matches(folder, verifier):
    return _verified_file(folder, verifier) is not None


def recovery_file(web_dir):
    """Return only the bytes verified in this read. Never create or replace a file here."""
    try:
        if recovery_available():
            with _private_folder(Path(os.getenv('VEO_SETUP_DIR', '')), web_dir) as folder:
                return _verified_file(folder, C.setting(RECOVERY_KEY))
    except (OSError, RuntimeError, sqlite3.Error, TypeError, ValueError):
        pass
    return None


def _issue_recovery(folder, previous=None):
    """Write and sync a complete replacement before retiring a validated file."""
    token = secrets.token_urlsafe(32)
    name = '.veoveo-' + secrets.token_hex(16)
    fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=folder)
    try:
        with os.fdopen(fd, 'wb') as stream:
            uid = os.fstat(folder).st_uid
            if os.fstat(fd).st_uid != uid:
                raise PermissionError('The recovery directory must belong to the web process.')
            os.fchmod(fd, 0o600)
            stream.write((token + '\n').encode('ascii'))
            stream.flush()
            os.fsync(fd)
            info = os.fstat(fd)
        verifier = _digest(token) + ':' + str(info.st_ino)
        C.set_setting(RECOVERY_KEY, verifier)
        C.set_setting(RECOVERY_SAVED, '0')
        if previous:
            if not _matches(folder, previous):
                raise RuntimeError('Recovery file changed.')
            os.replace(name, RECOVERY_FILE, src_dir_fd=folder, dst_dir_fd=folder)
        else:
            # Publish a new file only if its destination is still absent.
            os.link(name, RECOVERY_FILE, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
    finally:
        try:
            os.unlink(name, dir_fd=folder)
        except FileNotFoundError:
            pass
    return verifier


@contextmanager
def _account_change(folder):
    # In case the SQLite commit fails after publishing a replacement, leave
    # the account unchanged and let startup regenerate the missing file.
    db = C.db()
    published = []
    try:
        with db:
            db.execute('BEGIN IMMEDIATE')
            yield db, published
    except Exception:
        if published and _matches(folder, published[0]):
            os.unlink(RECOVERY_FILE, dir_fd=folder)
        raise


def _bootstrap_dsm(web_dir):
    enrollment = Path(os.environ['VEO_DSM_ACCOUNT'])
    setup = Path(os.getenv('VEO_SETUP_DIR', ''))
    with _private_folder(setup, web_dir) as folder:
        if not _empty():
            # A package upgrade never replaces a configured administrator.
            with _account_change(folder) as (db, published):
                if not db.execute('SELECT 1 FROM users WHERE name=?', (administrator(),)).fetchone():
                    raise RuntimeError('The configured DSM administrator could not be identified.')
                try:
                    if not _matches(folder, C.setting(RECOVERY_KEY)):
                        raise RuntimeError('The recovery file does not belong to this installation.')
                except FileNotFoundError:
                    published.append(_issue_recovery(folder))
            return
        with _private_folder(enrollment.parent, web_dir) as source:
            with _account_change(folder) as (db, published):
                if not _empty():
                    return
                raw, info = _read_private(source, enrollment.name)
                match = ENROLLMENT.fullmatch(raw)
                if not match:
                    raise RuntimeError('Expected a Package Center account.')
                name, salt, digest = (value.decode('ascii') for value in match.groups())
                db.execute('INSERT INTO users(name,hash,salt,created_ms) VALUES (?,?,?,?)',
                           (name, bytes.fromhex(digest), C.DSM_SALT_TAG + bytes.fromhex(salt), C.now_ms()))
                C.set_setting(OWNER, name)
                db.execute('DELETE FROM settings WHERE k=?', (KEY,))
                _clear_access(db)
                published.append(_issue_recovery(folder))
            # Only consume the original after the account has committed.
            try:
                if os.path.samestat(info, os.stat(enrollment.name, dir_fd=source, follow_symlinks=False)):
                    os.unlink(enrollment.name, dir_fd=source)
            except OSError:
                C.log('web', 'The consumed enrollment file could not be removed.', level='warning')
    C.log('web', 'Created local administrator')


def _validate_credentials(user, password, confirm, verifier):
    if not isinstance(user, str) or not USERNAME.fullmatch(user):
        return 'user'
    if (not isinstance(password, str) or len(password.strip()) < 12 or len(password) > 256
            or not password.isprintable() or password.strip() in (user, 'change-me-before-first-start')):
        return 'password'
    if (verifier and TOKEN.fullmatch(password.strip())
            and hmac.compare_digest(_digest(password.strip()), verifier.partition(':')[0])):
        return 'password'
    if password != confirm:
        return 'confirm'
    return None


def _clear_access(db):
    """Revoke owners and linked viewers in the same commit as their account."""
    if not db.in_transaction:
        raise RuntimeError('Account revocation requires a transaction')
    db.execute('DELETE FROM sessions')
    db.execute('DELETE FROM viewer_links')


def change_account(data, authenticated):
    """Update the verified administrator in place, preserving the recovery file."""
    owner = authenticated['name']
    user = data.get('user', owner)
    password = data.get('password', '')
    confirm = data.get('confirm', '')
    if not isinstance(user, str) or not USERNAME.fullmatch(user):
        return 'user'
    try:
        if password == '':
            if confirm != '':
                return 'confirm'
            if user == data['current'].strip():
                return 'user'
            digest, salt = authenticated['hash'], authenticated['salt']
        else:
            error = _validate_credentials(user, password, confirm, C.setting(RECOVERY_KEY))
            if error:
                return error
            digest, salt = C.hash_password(password)
        if user == owner and password in ('', data['current']):
            return 'unchanged'
        db = C.db()
        with db:
            db.execute('BEGIN IMMEDIATE')
            if owner != administrator() or authenticated != db.execute(
                    'SELECT * FROM users WHERE name=?', (owner,)).fetchone():
                return 'session'
            if user != owner and db.execute('SELECT 1 FROM users WHERE name=?', (user,)).fetchone():
                return 'user'
            db.execute('UPDATE users SET name=?, hash=?, salt=? WHERE name=?', (user, digest, salt, owner))
            C.set_setting(OWNER, user)
            db.execute('DELETE FROM settings WHERE k=?', (PASSKEYS,))
            _clear_access(db)
    except (sqlite3.Error, ValueError):
        return 'storage'
    return None


def recover(data, web_dir):
    """Change only the enrolled account. A successful recovery requires a fresh login."""
    token = data.get('recovery')
    if not isinstance(token, str) or not TOKEN.fullmatch(token.strip()) or not recovery_available():
        return 'recovery'
    verifier = C.setting(RECOVERY_KEY)
    if not verifier or not hmac.compare_digest(_digest(token.strip()), verifier.partition(':')[0]):
        return 'recovery'
    return _replace_account(data, web_dir, verifier)


def console_recovery(data, web_dir):
    # Only the private, peer-checked DSM console can call this entry point.
    if not recovery_available():
        return 'unavailable'
    return _replace_account(dict(data, user=administrator()), web_dir, C.setting(RECOVERY_KEY))


def _replace_account(data, web_dir, verifier):
    user, password = data.get('user'), data.get('password')
    error = _validate_credentials(user, password, data.get('confirm'), verifier)
    if error:
        return error
    try:
        with _private_folder(Path(os.getenv('VEO_SETUP_DIR', '')), web_dir) as folder:
            with _account_change(folder) as (db, published):
                if verifier != C.setting(RECOVERY_KEY) or not _matches(folder, verifier):
                    return 'recovery'
                owner = administrator()
                if user != owner and db.execute('SELECT 1 FROM users WHERE name=?', (user,)).fetchone():
                    return 'user'
                digest, salt = C.hash_password(password)
                changed = db.execute('UPDATE users SET name=?, hash=?, salt=? WHERE name=?',
                                     (user, digest, salt, owner))
                if changed.rowcount != 1:
                    raise RuntimeError('Missing local administrator.')
                C.set_setting(OWNER, user)
                db.execute('DELETE FROM settings WHERE k=?', (PASSKEYS,))
                _clear_access(db)
                published.append(_issue_recovery(folder, verifier))
    except (OSError, RuntimeError, sqlite3.Error, ValueError):
        return 'generic'
    return None
