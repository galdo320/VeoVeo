"""Offline DSM import with generated databases and private temporary folders."""
from contextlib import closing
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from nvr import common as C, protection, storage, upgrade_data as upgrade


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.base/'config'
        self.config.mkdir()
        self.media = self.base/'recordings'
        self.media.mkdir()
        self.db = self.config/'previous project.db'
        self.key = self.config/'secret.key'
        self.result = self.config/'veoveo.db'
        self.enterContext(patch.dict(os.environ, VEO_MIGRATE_COPY='1'))
        self.enterContext(patch.object(upgrade, '_RECORDINGS', self.media))
        self.enterContext(patch.multiple(C, DATA_DIR=str(self.config), DB_PATH=str(self.result),
                                         KEY_PATH=str(self.key), LIVE_DIR=str(self.base/'live'),
                                         CACHE_DIR=str(self.base/'cache'), _local=threading.local()))
        self.addCleanup(C.close_db)

    def fixture(self, wal=False):
        self.key.write_bytes(secrets.token_bytes(32))
        with patch.object(C, '_key', return_value=self.key.read_bytes()):
            self.secret = C.encrypt('{"main":"rtsp://camera.invalid/test"}')
        rel = Path('gate/2026-01-01/13/1767272400000-0123456789abcdef-00000001.mp4')
        self.clip = self.media/rel
        self.clip.parent.mkdir(parents=True)
        self.clip.write_bytes(b'test recording')
        self.clip.with_suffix('.part').write_bytes(b'unindexed')
        self.stored = str(Path('/recordings')/rel)
        source = self.base/'synthetic.db'
        with closing(sqlite3.connect(source)) as db:
            if wal:
                db.execute('PRAGMA journal_mode=WAL')
                db.execute('PRAGMA wal_autocheckpoint=0')
            db.executescript(C.SCHEMA + protection.SCHEMA + storage.SCHEMA)
            db.execute("INSERT INTO settings VALUES ('root', '/recordings')")
            db.execute("INSERT INTO users VALUES ('admin',?, ?,1)", (bytes(32), bytes(16)))
            db.commit()
            if wal:
                db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
            db.execute("INSERT INTO settings VALUES ('timezone','Etc/UTC')")
            db.execute("INSERT INTO cameras(id,name,secret) VALUES ('gate','Gate',?)", (self.secret,))
            db.execute("INSERT INTO sessions VALUES ('test','admin',2)")
            db.execute("INSERT INTO segments VALUES (1,'gate',?,1,5000,?)", (self.stored,self.clip.stat().st_size))
            db.execute('INSERT INTO recording_identity VALUES (?,1,1)', (self.stored,))
            db.execute("INSERT INTO event_protection VALUES (-1,'gate',0,5000,9000)")
            db.commit()
            for suffix in ('', '-wal', '-shm') if wal else ('',):
                shutil.copyfile(str(source)+suffix, str(self.db)+suffix)

    def snapshot(self):
        return {f.name: (f.read_bytes(), f.stat().st_mtime_ns) for f in self.config.iterdir()
                if f.is_file() and not f.name.startswith('veoveo.db')}

    def test_empty_disabled_and_existing_are_noops(self):
        self.assertFalse(upgrade.migrate_copy(self.config))
        self.assertFalse(any(self.config.iterdir()))
        self.fixture()
        with patch.dict(os.environ, VEO_MIGRATE_COPY='0'):
            self.assertFalse(upgrade.migrate_copy(self.config))
        self.assertFalse(self.result.exists())
        self.result.write_bytes(b'already installed')
        self.assertFalse(upgrade.migrate_copy(self.config))
        self.assertEqual(self.result.read_bytes(), b'already installed')

    def test_wal_only_commits_and_file_identities_survive_init(self):
        self.fixture(wal=True)
        before = self.snapshot()
        clip = self.clip.stat()
        db = C.init_db()
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(C.setting('timezone'), 'Etc/UTC')
        self.assertEqual(db.execute('SELECT secret FROM cameras').fetchone()[0], self.secret)
        self.assertEqual(db.execute('SELECT name FROM users').fetchone()[0], 'admin')
        self.assertFalse(db.execute('SELECT * FROM sessions').fetchall())
        self.assertEqual(db.execute('SELECT count FROM recording_totals').fetchone()[0], 1)
        self.assertEqual(db.execute('SELECT until_ms FROM event_protection').fetchone()[0], 9000)
        self.assertEqual(tuple(db.execute('SELECT * FROM recording_identity').fetchone()),
                         (self.stored, clip.st_ino, clip.st_mtime_ns))
        self.assertEqual(self.clip.stat().st_mtime_ns, clip.st_mtime_ns)
        self.assertEqual(self.result.stat().st_mode & 0o777, 0o600)
        db.execute("INSERT INTO sessions VALUES ('new','admin',3)")
        self.assertFalse(upgrade.migrate_copy(self.config))
        self.assertEqual(C.init_db().execute('SELECT token FROM sessions').fetchone()[0], 'new')

    def reject(self, pattern):
        before = self.snapshot()
        with self.assertRaisesRegex(RuntimeError, pattern):
            C.init_db()
        self.assertFalse(self.result.exists())
        self.assertEqual(self.snapshot(), before)

    def test_missing_or_ambiguous_input(self):
        self.key.write_bytes(bytes(32))
        self.reject('exactly one')
        self.fixture()
        other = self.config/'duplicate.db'
        shutil.copyfile(self.db, other)
        self.reject('exactly one')
        other.unlink()
        (self.config/'other.db-wal').touch()
        self.reject('sidecars')

    def test_missing_corrupt_or_wrong_key(self):
        self.fixture()
        self.key.unlink()
        self.reject('secret.key')
        self.key.write_bytes(b'short')
        self.reject('secret.key')
        self.key.write_bytes(secrets.token_bytes(32))
        self.reject('Camera verification')

    def test_malformed_and_incompatible_database(self):
        self.fixture()
        self.db.write_bytes(b'not a SQLite database')
        self.reject('Cannot read')
        self.db.unlink()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute('CREATE TABLE settings (k, v)')
        self.reject('compatible')

    def test_bad_root_or_sidecar(self):
        self.fixture()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("UPDATE settings SET v='/elsewhere' WHERE k='root'")
            db.commit()
        self.reject('recording folder')
        Path(str(self.db)+'-wal').write_bytes(b'incomplete')
        self.reject('Incomplete WAL')

    def test_wal_with_damaged_final_commit_cannot_import_an_older_snapshot(self):
        self.fixture(wal=True)
        wal = Path(str(self.db)+'-wal')
        data = bytearray(wal.read_bytes())
        data[-1] ^= 1
        wal.write_bytes(data)
        self.reject('WAL')

    def test_source_changed_while_copying(self):
        self.fixture()
        refresh = upgrade._refresh_files

        def change(db):
            refresh(db)
            self.key.write_bytes(secrets.token_bytes(32))

        with patch.object(upgrade, '_refresh_files', side_effect=change):
            with self.assertRaisesRegex(RuntimeError, 'config copy changed'):
                upgrade.migrate_copy(self.config)
        self.assertFalse(self.result.exists())

    def test_refuse_incomplete_copies_and_links(self):
        self.fixture()
        backup = self.base/'original'
        self.clip.rename(backup)
        self.reject('Missing')
        self.clip.symlink_to(backup)
        self.reject('linked recording')
        self.clip.unlink()
        self.clip.write_bytes(b'short')
        self.reject('Incomplete')
        self.db.rename(self.base/'copy.db')
        self.db.symlink_to(self.base/'copy.db')
        self.reject('independent copies')

    def test_interrupt_before_publish_and_retry(self):
        self.fixture()
        with patch.object(upgrade.os, 'link', side_effect=OSError('interrupted')):
            self.reject('permissions')
        self.assertTrue(upgrade.migrate_copy(self.config))
        with closing(sqlite3.connect(self.db)) as original:
            self.assertEqual(original.execute('SELECT token FROM sessions').fetchone()[0], 'test')
        self.assertEqual(self.result.stat().st_nlink, 1)

    def test_concurrent_services_publish_once(self):
        self.fixture(wal=True)
        before = self.snapshot()
        script = """
import sys
from pathlib import Path
from nvr import upgrade_data as migration
migration._RECORDINGS = Path(sys.argv[2])
print(migration.migrate_copy(sys.argv[1]))
"""
        args = [sys.executable, '-B', '-c', script, str(self.config), str(self.media)]
        jobs = [subprocess.Popen(args, cwd=Path(__file__).resolve().parents[1],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(4)]
        outputs = []
        for job in jobs:
            out, error = job.communicate(timeout=20)
            self.assertEqual(job.returncode, 0, error)
            outputs.append(out.strip())
        self.assertCountEqual(outputs, [b'True', b'False', b'False', b'False'])
        self.assertEqual(self.snapshot(), before)
        with closing(sqlite3.connect(self.result)) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone(), ('ok',))
            self.assertEqual(db.execute('SELECT name FROM cameras').fetchone(), ('Gate',))


if __name__ == '__main__':
    unittest.main()
