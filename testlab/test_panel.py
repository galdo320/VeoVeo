"""Update authorization, persistence, local snapshots and host time tests."""
from contextlib import closing
from pathlib import Path
import os
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from nvr import clock, common as C, release_feed, supervisor, updater, update_client
from testlab import test_api


class PanelContract(unittest.TestCase):
    setUp = test_api.APIContract.setUp
    post = test_api.APIContract.post

    def test_only_admin_and_same_origin_json(self):
        h = self.handler
        h.path = '/api/updates'
        guest = lambda: {'user':'viewer'}
        h.headers = {'Content-Type':'application/json'}
        with patch.object(update_client, 'rpc', return_value={'current':'0.8.0'}) as ipc:
            h.session = lambda: None
            self.assertEqual(h.do_GET()[0], 401)
            self.assertEqual(self.post(h.path, {'action':'check'})[0], 401)
            h.session = guest
            self.assertEqual(h.do_GET()[0], 403)
            self.assertEqual(self.post(h.path, {'action':'check'})[0], 403)
            h.session = lambda: {'user':'admin'}
            h.headers['Sec-Fetch-Site'] = 'cross-site'
            self.assertEqual(self.post(h.path, {'action':'check'})[0], 403)
            h.headers = {'Content-Type':'text/plain'}
            self.assertEqual(self.post(h.path, {'action':'check'})[0], 403)
            h.headers = {'Content-Type':'application/json; charset=utf-8'}
            self.assertEqual(self.post(h.path, {'action':'status'})[0], 400)
            self.assertEqual(self.post(h.path, {'action':'check', 'extra':'ignored'})[0], 400)
            ipc.assert_not_called()
            self.assertEqual(h.do_GET()[0], 200)
            self.assertEqual(self.post(h.path, {'action':'check'})[0], 200)
            self.assertEqual(ipc.call_count, 2)

    def test_snapshot_is_required_and_keeps_encryption_key(self):
        db = C.db()
        key = Path(C.KEY_PATH)
        db.execute("INSERT INTO cameras(id, name, secret) VALUES ('a','Example',?)", (C.encrypt('offline fixture'),))
        for days in (23, 24, 25, 26):
            C.set_setting('retention_days', days)
            update_client.snapshot()
        directory = Path(C.DATA_DIR) / 'update-backups'
        snapshots = sorted(directory.iterdir())
        self.assertEqual(len(snapshots), 3)
        for days, backup in zip((24,25,26), snapshots):
            self.assertEqual((backup/'secret.key').read_bytes(), key.read_bytes())
            with closing(sqlite3.connect(backup/'veoveo.db')) as copy:
                self.assertEqual(copy.execute("SELECT v FROM settings WHERE k='retention_days'").fetchone()[0], str(days))
        key.unlink()
        cmd = dict(action='install', version='0.8.1')
        with patch.object(update_client, 'rpc') as ipc, self.assertRaisesRegex(update_client.UpdateError,'backup_failed'):
            update_client.action(cmd)
        ipc.assert_called_once_with({**cmd, 'validate_only':True})
        self.assertEqual(sorted(directory.iterdir()), snapshots)


class CoordinatorContract(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.manager = updater.Coordinator(self.root, timeout=.05)
        self.source = dict(repo='example/project',fingerprint='a'*64)

    def test_restart_before_commit_discards_pending_version(self):
        self.manager._save(phase='restarting', target='0.8.1', **self.source)
        restarted = updater.Coordinator(self.root)
        self.assertEqual(restarted.state['error'], 'interrupted')
        self.assertEqual(restarted.state['target'], '')
        self.assertEqual(restarted.state['current'], supervisor.installed(self.root))
        self.assertEqual(restarted.state['current'], supervisor.BASE_VERSION)
        self.assertEqual(restarted.handle(dict(action='configure', **self.source))['rejected'], 'invalid_source')
        self.assertEqual(restarted.heartbeat(dict(action='install'))['rejected'], 'Invalid service.')

    def test_bad_pin_does_not_lock_configuration(self):
        with patch.object(release_feed, 'check', return_value={'version':'0.8.1'}), \
             patch.object(release_feed, 'check_key', side_effect=release_feed.FeedError('untrusted_key')):
            self.manager._run('configure', *self.source.values(), None)
        self.assertEqual(self.manager.state['error'], 'untrusted_key')
        self.assertFalse(self.manager.state['repo'])

    def test_no_downgrade_or_unconfirmed_target(self):
        major, minor, patch = updater.number(supervisor.BASE_VERSION)
        target = f'{major}.{minor}.{patch + 1}'
        self.manager._save(phase='available',latest=target, **self.source)
        for v in (f'{major}.{minor}.{patch + 2}', '0.4.2', supervisor.BASE_VERSION):
            self.assertEqual(self.manager.handle(dict(action='install',version=v))['rejected'],'version_changed')
        self.assertEqual(self.manager.handle(dict(action='install',version=target))['rejected'],'not_ready')
        for role in update_client.ROLES:
            self.manager.heartbeat(dict(role=role,version=supervisor.BASE_VERSION,ready=True))
        self.assertTrue(self.manager.handle(dict(action='status'))['ready'])
        self.manager._save(phase='downloading')
        self.assertEqual(self.manager.handle(dict(action='check'))['rejected'],'busy')
        self.assertGreater(updater.number('0.10.0'),updater.number('0.9.1'))


class HostTime(unittest.TestCase):
    def test_host_tzif_overrides_container_zone(self):
        for zone, expected in [('America/Puerto_Rico',-14400),('Asia/Tokyo',32400)]:
            path = next((Path(root)/zone for root in clock.TZPATH if (Path(root)/zone).exists()),None)
            if path is None:
                self.skipTest('Missing system tzdata')
            try:
                with patch.dict(os.environ, TZ='UTC'):
                    self.assertEqual(clock.configure(path), (zone, 'host'))
                    self.assertEqual(clock.settings()['utc_offset_seconds'],expected)
            finally:
                time.tzset()

    def test_default_puerto_rico_for_non_tzif_host(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ,TZ='America/Puerto_Rico'):
            path = Path(directory)/'localtime'
            path.write_bytes(b'unknown zone format')
            self.assertEqual(clock.configure(path), ('America/Puerto_Rico', 'environment'))
