"""Once-only import of a stopped 0.7 recording project copied into a new DSM project."""
from contextlib import closing
import fcntl
import hmac
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import tempfile


_RECORDINGS = Path('/recordings')
_TARGET = 'veoveo.db'
_SEGMENT = re.compile(r'/recordings/([a-z0-9][a-z0-9_-]{0,31})/\d{4}-\d{2}-\d{2}/\d{2}/'
                      r'(?:\d{4}|\d{13}-[a-f0-9]{16}-\d{8,})\.mp4')
_SIDECARS = ('-wal', '-shm', '-journal')


def _fail(reason):
    raise RuntimeError('VeoVeo migration stopped. ' + reason) from None


def _inputs(folder):
    files = {p.name: p for p in folder.iterdir()}
    if _TARGET in files:
        if files[_TARGET].is_symlink() or not files[_TARGET].is_file():
            _fail('Expected a regular veoveo.db file.')
        return None
    candidates = [name for name in files if name.lower().endswith('.db')]
    if not candidates and all(name in ('.DS_Store', '.gitkeep', '@eaDir', '#recycle') for name in files):
        return None
    if len(candidates) != 1:
        _fail('Copy exactly one stopped project database directly into config.')
    db = candidates[0]
    allowed = {db + suffix for suffix in _SIDECARS}
    if any(name.lower().endswith(tuple('.db'+s for s in _SIDECARS)) and name not in allowed
           for name in files):
        _fail('Unmatched database sidecars. Copy the complete stopped config folder again.')
    key = files.get('secret.key')
    if not key or key.is_symlink() or not key.is_file() or key.stat().st_size != 32:
        _fail('Copy the matching secret.key with the database.')
    signatures = {}
    for name in {db, 'secret.key', *allowed} & files.keys():
        info = files[name].lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            _fail('Use independent copies of regular files in config.')
        signatures[name] = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return db, signatures


def _snapshot(folder, inputs, scratch):
    # SQLite can rebuild the shared-memory index, checkpoint WAL frames or
    # recover a hot journal on open. Let it touch only a disposable snapshot.
    name, signatures = inputs
    for suffix in ('', '-wal', '-journal'):
        if name+suffix in signatures:
            shutil.copyfile(folder/(name+suffix), scratch/('source'+suffix))
    source = scratch/'source'
    if not source.stat().st_size:
        _fail('Empty database. Recopy the stopped project.')
    return source


def _check_wal(db, wal):
    # SQLite may silently ignore damaged trailing frames. Only stale frames
    # from a previous WAL generation may follow the last committed frame.
    if not wal.exists() or not wal.stat().st_size:
        return
    with wal.open('rb') as file:
        header = file.read(32)
        magic = int.from_bytes(header[:4], 'big')
        page = int.from_bytes(header[8:12], 'big')
        if (magic not in (0x377F0682, 0x377F0683) or len(header) != 32
                or not 512 <= page <= 65536 or page & (page-1) or (wal.stat().st_size-32) % (page+24)):
            _fail('Incomplete WAL. Recopy all files after stopping the original project.')
        busy, frames, written = db.execute('PRAGMA wal_checkpoint(PASSIVE)').fetchone()
        if busy or frames < 0 or written != frames:
            _fail('Could not recover committed WAL frames. Recopy the stopped project.')
        file.seek(32 + frames * (page+24))
        tail = file.read(16)
        if tail and (not frames or tail[8:16] == header[16:24]):
            _fail('Uncommitted or damaged WAL. Recopy the stopped project.')


def _validate(db, key):
    from . import common, protection, storage

    # Compare the tables and triggers of the source with the recorder schema,
    # before writing anything through them. Ignore SQLite's own statistics.
    def schema(connection):
        return {(kind, name): ''.join(sql.split()) for kind, name, sql in connection.execute(
            "SELECT type,name,sql FROM sqlite_master WHERE type IN ('table','view','trigger') "
            "AND name NOT GLOB 'sqlite_*'")}

    with closing(sqlite3.connect(':memory:')) as reference:
        reference.executescript(common.SCHEMA + protection.SCHEMA + storage.SCHEMA)
        if schema(db) != schema(reference):
            _fail('Expected a compatible 0.7.x recorder database.')
    if db.execute('PRAGMA integrity_check').fetchone() != ('ok',):
        _fail('Database integrity check failed. Restore a healthy backup.')
    if db.execute("SELECT v FROM settings WHERE k='root'").fetchone() != ('/recordings',):
        _fail('This import requires the original recording folder to be /recordings.')
    # Authenticate the existing encrypted payloads without reading their contents.
    for (blob,) in db.execute('SELECT secret FROM cameras WHERE secret IS NOT NULL'):
        if (not isinstance(blob, bytes) or len(blob) <= 32 or
                not hmac.compare_digest(blob[16:32], hmac.digest(key, b'T'+blob[:16]+blob[32:], 'sha256')[:16])):
            _fail('Camera verification failed. Copy the database and its matching secret.key together.')


def _refresh_files(db):
    # File Station copies change inode numbers. Refresh only the new index.
    # Any unindexed files, including in-progress fragments, are left alone.
    root = _RECORDINGS.resolve()
    previous = None
    db.execute('DELETE FROM recording_identity')
    for cam, path, size in db.execute('SELECT cam,path,size FROM segments ORDER BY path'):
        match = _SEGMENT.fullmatch(path) if isinstance(path, str) else None
        if not match or match[1] != cam:
            _fail('An indexed recording has an unexpected path.')
        file = root/path.removeprefix('/recordings/')
        if file.parent != previous:
            if _RECORDINGS.is_symlink() or file.parent.resolve() != file.parent:
                _fail('Use a separate recordings folder without linked directories.')
            previous = file.parent
        try:
            info = file.lstat()
        except OSError:
            _fail('Missing or unreadable recording. Finish copying the recordings folder.')
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not size or info.st_size != size:
            _fail('Incomplete or linked recording. Recopy the recordings folder.')
        db.execute('INSERT INTO recording_identity VALUES (?,?,?)', (path, info.st_ino, info.st_mtime_ns))


def _import(folder, inputs, scratch, directory_fd):
    source = _snapshot(folder, inputs, scratch)
    result = scratch/'ready'
    with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(result)) as dst:
        src.execute('PRAGMA trusted_schema=OFF')
        dst.execute('PRAGMA trusted_schema=OFF')
        _check_wal(src, scratch/'source-wal')
        _validate(src, (folder/'secret.key').read_bytes())
        src.backup(dst)
        # Publish a standalone main file. No state may be left in a temporary WAL.
        if dst.execute('PRAGMA journal_mode=DELETE').fetchone() != ('delete',):
            _fail('Could not finalize the copied database.')
        dst.execute('PRAGMA synchronous=FULL')
        with dst:
            dst.execute('DELETE FROM sessions')
            dst.execute('DELETE FROM segment_readers')
            dst.execute('DELETE FROM worker_state')
            _refresh_files(dst)
        if dst.execute('PRAGMA integrity_check').fetchone() != ('ok',):
            _fail('The new database failed validation.')
    result.chmod(0o600)
    with result.open('rb') as file:
        os.fsync(file.fileno())
    if _inputs(folder) != inputs:
        _fail('The config copy changed. Stop the original project and finish copying before starting.')
    # Atomic create-if-absent on this volume. An interrupted import either has
    # no destination or a complete standalone database, never a partial file.
    os.link(result, folder/_TARGET)
    os.fsync(directory_fd)


def migrate_copy(directory):
    """Return True only for the worker that publishes a new database."""
    if os.environ.get('VEO_MIGRATE_COPY') != '1':
        return False
    folder = Path(directory)
    if not folder.exists() and not folder.is_symlink():
        return False
    try:
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            # Lock the shared config directory itself across containers.
            fcntl.flock(fd, fcntl.LOCK_EX)
            inputs = _inputs(folder)
            if inputs is None:
                return False
            with tempfile.TemporaryDirectory(dir=folder, prefix='.veoveo-import-') as scratch:
                _import(folder, inputs, Path(scratch), fd)
            return True
        finally:
            os.close(fd)
    except sqlite3.Error:
        _fail('Cannot read or copy the database. Check free space and the complete stopped backup.')
    except (OSError, OverflowError):
        _fail('Check folder permissions, available space and the copied files.')
