"""Offline recovery of a DSM recorder left by an interrupted upgrade."""
from contextlib import closing, redirect_stdout
from hashlib import pbkdf2_hmac, sha256
import io
import json
import secrets
import sqlite3
import tarfile
import unittest
from unittest.mock import patch

from nvr import common, first_run
from testlab import test_synology_spk as lab
from tools import synology_spk as spk


class DSMResume(unittest.TestCase):
    def setUp(self):
        self.pkg = p = lab.SynologyPackage()
        self.addCleanup(p.doCleanups)
        p.setUp()
        self.script = p.root / 'deploy/dsm-network.sh'
        p.data.mkdir(mode=0o700)
        for name in ('config', 'recordings', 'updates', 'control', 'discovery', 'private', 'private/setup'):
            (p.data / name).mkdir(mode=0o700)
        self.db = p.data / 'config/veoveo.db'
        self.recovery = p.data / 'private/setup' / first_run.RECOVERY_FILE
        token = secrets.token_urlsafe(32).encode('ascii')
        self.recovery.write_bytes(token + b'\n')
        self.recovery.chmod(0o600)
        self.assertEqual(self.recovery.stat().st_size, 44)
        salt = secrets.token_bytes(16)
        proof = pbkdf2_hmac('sha256', secrets.token_bytes(24), salt, 600000)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.executescript(common.SCHEMA)
            db.execute('INSERT INTO users VALUES (?,?,?,?)',
                       ('Existing.Owner', proof, common.DSM_SALT_TAG + salt, 1))
            db.executemany('INSERT INTO settings VALUES (?,?)', [
                (first_run.OWNER, 'Existing.Owner'),
                (first_run.RECOVERY_KEY, sha256(token).hexdigest() + ':' + str(self.recovery.stat().st_ino)),
            ])
        self.db.chmod(0o600)
        (p.data / 'config/secret.key').write_bytes(secrets.token_bytes(32))
        (p.data / 'recordings/segment.mp4').write_bytes(b'existing recording')
        (p.data / 'updates/state.json').write_text('{"current":"0.8.4","phase":"idle"}')

    def stage(self, phase):
        # Override the fresh-install fixture's credentials with an empty form.
        return self.pkg.stage(phase, '', status='INSTALL', assigned=lab.HOST,
                              wizard_veoveo_user='', wizard_veoveo_password='', wizard_veoveo_confirm='')

    def snapshot(self):
        return {f.relative_to(self.pkg.data): (f.stat().st_ino, f.read_bytes())
                for f in self.pkg.data.rglob('*') if f.is_file() and f.name != '.upgrade-lan'}

    def test_recovery_package_has_no_account_form(self):
        args = self.pkg.args
        args.resume = True
        lab.image(args.runtime)
        media = lab.image(args.media, media=True)
        with patch.object(spk, 'MEDIA_CONFIG', media), \
                patch.object(spk, 'icon', return_value=(lab.ROOT/'web/icon-512.png').read_bytes()), \
                patch.object(spk.os, 'umask'), redirect_stdout(io.StringIO()):
            spk.build(args)
        with tarfile.open(args.output) as outer:
            wizard = json.load(outer.extractfile('WIZARD_UIFILES/install_uifile'))
            for field in ('wizard_veoveo_user', 'wizard_veoveo_password', 'wizard_veoveo_confirm'):
                self.assertNotIn(field, json.dumps(wizard))
            for phase in ('preinst', 'postinst'):
                expected = self.script.read_text().replace('@RESUME@', 'yes').replace('@STAGE@', phase)
                self.assertEqual(outer.extractfile('scripts/' + phase).read().decode(), expected)

    def check_resume(self):
        p = self.pkg
        self.script.write_text(self.script.read_text().replace('@RESUME@', 'yes'))
        original = self.snapshot()
        for phase in ('preinst', 'postinst'):
            result = self.stage(phase)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(list(p.enrollment.iterdir()), [])
            self.assertEqual(self.snapshot(), original)
        p.assert_settings(lab.HOST, lab.LAN)

    def test_existing_owner_and_recordings(self):
        self.check_resume()

    def test_interrupted_upgrade(self):
        handoff = self.pkg.data / '.upgrade-lan'
        handoff.write_text(f'VeoVeo-LAN 1037 {lab.HOST} {lab.LAN}\n')
        handoff.chmod(0o600)
        self.check_resume()

    def reject(self, path, link):
        self.script.write_text(self.script.read_text().replace('@RESUME@', 'yes'))
        saved = self.pkg.root / 'retained'
        path.rename(saved)
        try:
            if link:
                path.symlink_to(saved)
            for phase in ('preinst', 'postinst'):
                with self.subTest(phase=phase, path=path.name, link=link):
                    self.assertNotEqual(self.stage(phase).returncode, 0)
                    self.assertEqual(path.is_symlink(), link)
                    self.assertFalse(self.pkg.account.exists())
                    self.assertFalse(self.pkg.settings.exists())
                    self.assertFalse(self.pkg.active.exists())
        finally:
            if path.is_symlink():
                path.unlink()
            saved.rename(path)

    def test_missing_database_or_recovery_file(self):
        for path in (self.db, self.recovery):
            self.reject(path, False)

    def test_linked_database_or_recovery_path(self):
        for path in (self.db, self.db.parent, self.recovery, self.recovery.parent,
                     self.recovery.parent.parent, self.pkg.data):
            self.reject(path, True)


if __name__ == '__main__':
    unittest.main()
