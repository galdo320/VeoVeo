"""Offline tests for the single-file DSM installer, using tiny Docker save fixtures."""
from contextlib import redirect_stdout
from hashlib import sha256, pbkdf2_hmac
import io
import json
import os
import subprocess
import runpy
from pathlib import Path
import stat
import tarfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools import synology_spk as spk


HOST, LAN = '172.23.7.19', '172.23.4.0/22'
ROOT = Path(__file__).resolve().parents[1]


def archive(entries):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode='w') as out:
        for name, body in entries:
            info = tarfile.TarInfo(name)
            info.size = len(body)
            out.addfile(info, io.BytesIO(body))
    return buffer.getvalue()


def image(path, media=False, extra=(), arch='amd64', corrupt=False, env=()):
    runtime = {'Cmd': ['python3', '-B', '-m', 'nvr.supervisor', 'web'], 'Env': env}
    layer = archive([('mediamtx' if media else 'app/web/sample.js', b'fixture'), *extra])
    digest = sha256(layer).hexdigest()
    config = json.dumps({
        'os': 'linux', 'architecture': arch,
        'config': {'Entrypoint': ['/mediamtx']} if media else runtime,
        'rootfs': {'diff_ids': ['sha256:' + digest]},
    }).encode()
    identifier = sha256(config).hexdigest()
    name, member = identifier + '.json', digest + '/layer.tar'
    manifest = [{'Config': name, 'Layers': [member], 'RepoTags': ['fixture:latest']}]
    path.write_bytes(archive([
        ('manifest.json', json.dumps(manifest).encode()), (name, config),
        (member, layer + b'corrupt' if corrupt else layer), ('ignored', b'unrelated data'),
    ]))
    return identifier


class SynologyPackage(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / 'web').mkdir()
        (root / 'web/sample.js').write_bytes(b'fixture')
        (root / 'deploy').mkdir()
        for name in ('media_lan.py', 'mediamtx.yml', 'dsm-web.py', 'dsm-link.py', 'dsm-network.sh', 'dsm-status.sh'):
            (root / 'deploy' / name).write_bytes((ROOT / 'deploy' / name).read_bytes())
        self.root = root
        self.deploy = root / 'project/deploy'
        self.deploy.mkdir(parents=True)
        self.enrollment = root / 'project/enrollment'
        self.enrollment.mkdir(mode=0o700)
        self.account = self.enrollment / 'admin'
        self.settings = self.deploy / 'settings'
        self.active = self.deploy / 'active.yml'
        self.template = (root / 'deploy/mediamtx.yml').read_bytes()
        (self.deploy / 'mediamtx.yml').write_bytes(self.template)
        self.pkgvar = root / 'volume2/@appdata/VeoVeoNVR'
        self.pkgvar.mkdir(parents=True)
        self.data = self.pkgvar / 'recorder'
        self.var = root / spk.DATA.lstrip('/')
        self.var.parent.parent.mkdir(parents=True)
        self.var.parent.symlink_to(self.pkgvar)
        self.tables = root / 'proc/net'
        self.tables.mkdir(parents=True)
        for name in ('tcp', 'udp', 'tcp6', 'udp6'):
            (self.tables / name).write_text('sl local_address rem_address st\n')
        self.args = SimpleNamespace(runtime=root / 'app.tar', media=root / 'media.tar',
                                    output=root / 'test.spk')
        for mock in (patch.object(spk, 'ROOT', root),
                     patch.object(spk.release, 'runtime_files', return_value=['web/sample.js'])):
            mock.start()
            self.addCleanup(mock.stop)

    def stage(self, stage, host, bits=22, interface='bond0', owner='1037', assigned=None, status='INSTALL', extra='', **fields):
        # Fake DSM utilities, independent of the workstation's real network and users.
        script = (self.root / 'deploy/dsm-network.sh').read_text().replace('@STAGE@', stage)
        # Run from the fake root so paths with spaces need no shell interpolation.
        script = script.replace('storage=' + spk.DATA, 'storage="$PWD' + spk.DATA + '"').replace('/proc/net/', './proc/net/')
        setup = 'ip() { printf "%s\\n" "$TEST_INTERFACE"; }\nid() { printf "%s\\n" "$TEST_OWNER"; }\n'
        env = dict(PATH='/usr/bin:/bin', SYNOPKG_USERNAME='installer', SYNOPKG_PKGDEST=str(self.root),
                   SYNOPKG_PKGVAR=str(self.pkgvar),wizard_veoveo_address=host, TEST_OWNER=owner, SYNOPKG_PKG_STATUS=status,
                   TEST_INTERFACE=f'2: {interface} inet {assigned or host}/{bits} scope global'+extra)
        if status == 'INSTALL':
            env.update(wizard_veoveo_user='Lab.Owner-1',wizard_veoveo_password='sample pass 25!',wizard_veoveo_confirm='sample pass 25!')
        env.update(fields)
        return subprocess.run(['/bin/sh'], cwd=self.root, env=env, input=setup+script, text=True,
                              capture_output=True, timeout=5)

    def assert_settings(self, host, network):
        if self.account.exists():
            name,salt,key=self.account.read_text().splitlines()
            self.assertEqual(name, 'Lab.Owner-1')
            self.assertEqual(bytes.fromhex(key), pbkdf2_hmac('sha256',b'sample pass 25!',bytes.fromhex(salt),600000,32))
            self.assertEqual(stat.S_IMODE(self.account.stat().st_mode),0o600)
            self.account.unlink()  # Simulate consumption between independent installs.
        self.assertFalse((self.root / 'project/.env').exists())
        self.assertRegex(self.settings.read_text().splitlines()[-1], r'^VV_DSM_INSTANCE=[a-f0-9]{32}$')
        self.assertEqual(self.settings.read_text().splitlines()[:-1],
                         ['VV_DSM_HOST=' + host, 'VV_DSM_NETWORK=' + network, 'VV_DSM_SETUP_UID=1037'])
        expected = spk.yaml.safe_load(self.template)
        expected['webrtcAdditionalHosts'] = [host]
        self.assertEqual(spk.yaml.safe_load(self.active.read_bytes()), expected)
        for path in (self.settings, self.active):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o644)
        self.assertEqual((self.deploy / 'mediamtx.yml').read_bytes(), self.template)

    def test_address_form(self):
        self.assertEqual(self.stage('preinst', HOST).returncode, 0)
        self.assertFalse(self.settings.exists())
        self.assertFalse(self.active.exists())
        for host, bits, expected in [(HOST, 22, LAN), ('192.168.25.18', 30, '192.168.25.16/30'),
                                     ('10.85.41.222', 16, '10.85.0.0/16')]:
            with self.subTest(host=host):
                result = self.stage('postinst', host, bits)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assert_settings(host, expected)

    def test_automatic_fresh_install(self):
        for interface in ['eth0', 'ovs_eth1', 'bond0', 'ovs_bond1', 'eth1.23@eth1']:
            with self.subTest(interface=interface):
                result = self.stage('postinst', '', assigned=HOST, interface=interface,
                                    extra='\n3: docker0 inet 172.17.0.1/16 scope global'
                                          '\n4: tun0 inet 10.60.0.1/24 scope global'
                                          '\n5: wg0 inet 10.61.0.1/24 scope global'
                                          '\n6: tailscale0 inet 10.62.0.1/24 scope global')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assert_settings(HOST, LAN)

    def test_upgrade_retains_selected_lan_after_project_replacement(self):
        self.assertEqual(self.stage('postinst', HOST).returncode, 0)
        self.assert_settings(HOST, LAN)
        second = '\n6: eth1 inet 192.168.11.11/24 scope global'
        handoff = self.data / '.upgrade-lan'
        for stage in ('preupgrade', 'preinst', 'postinst'):
            result = self.stage(stage, '', status='UPGRADE', assigned=HOST, extra=second)
            self.assertEqual(result.returncode, 0, result.stderr)
            if stage == 'preupgrade':
                self.assertEqual(stat.S_IMODE(handoff.stat().st_mode), 0o600)
                self.settings.unlink()
                self.active.unlink()
        self.assertFalse(handoff.exists())
        self.assertFalse(self.account.exists())
        self.assert_settings(HOST, LAN)

    def test_upgrade_handles_a_changed_address_and_pins_the_validated_choice(self):
        self.assertEqual(self.stage('postinst', HOST).returncode, 0)
        self.assert_settings(HOST, LAN)
        new = '172.23.7.20'
        args = dict(status='UPGRADE', assigned=new)
        second = '\n6: eth1 inet 192.168.11.11/24 scope global'
        self.assertNotEqual(self.stage('preupgrade', '', extra=second, **args).returncode, 0)
        self.assertNotEqual(self.stage('preupgrade', '', assigned=HOST, bits=24,
                                       status='UPGRADE', extra=second).returncode, 0)
        self.assertFalse((self.data / '.upgrade-lan').exists())
        self.assertEqual(self.stage('preupgrade', '', **args).returncode, 0)
        self.assertNotEqual(self.stage('postinst', '', assigned=HOST, status='UPGRADE').returncode, 0)
        self.assertNotEqual(self.stage('postinst', '', bits=24, **args).returncode, 0)
        self.assert_settings(HOST, LAN)
        self.assertEqual(self.stage('postinst', '', **args).returncode, 0)
        self.assert_settings(new, LAN)

    def test_explicit_upgrade_address_overrides_previous_choice_and_retry(self):
        self.assertEqual(self.stage('postinst', HOST).returncode, 0)
        self.assert_settings(HOST, LAN)
        args = dict(status='UPGRADE', assigned=HOST, extra='\n6: eth1 inet 192.168.11.11/24 scope global')
        for address in ('192.168.11.11', '', '192.168.11.11'):
            self.assertEqual(self.stage('preupgrade', address, **args).returncode, 0)
            self.assertIn(address or HOST, (self.data / '.upgrade-lan').read_text())
        self.settings.unlink()
        self.assertEqual(self.stage('postinst', '', **args).returncode, 0)
        self.assert_settings('192.168.11.11', '192.168.11.0/24')

    def test_unexpected_network_handoff_is_preserved(self):
        self.assertEqual(self.stage('postinst', HOST).returncode, 0)
        self.assert_settings(HOST, LAN)
        path = self.data / '.upgrade-lan'
        path.symlink_to(self.settings)
        for stage in ('preupgrade', 'postinst'):
            self.assertNotEqual(self.stage(stage, '', assigned=HOST, status='UPGRADE').returncode, 0)
            self.assertTrue(path.is_symlink())
        path.unlink()
        for value in ('other data', f'VeoVeo-LAN 1038 {HOST} {LAN}', f'VeoVeo-LAN 1037 {HOST} {LAN}\nduplicate'):
            path.write_text(value)
            self.assertNotEqual(self.stage('preupgrade', '', assigned=HOST, status='UPGRADE').returncode, 0)
            self.assertEqual(path.read_text(), value)
        self.assert_settings(HOST, LAN)

    def test_automatic_selection_fails_closed(self):
        second = '\n6: eth1 inet 192.168.11.11/24 scope global'
        for options in [dict(status='UPGRADE'), dict(status=''), dict(interface='vpn1'),
                        dict(interface='br-123'), dict(extra=second), dict(bits=10)]:
            with self.subTest(options=options):
                self.assertNotEqual(self.stage('postinst', '', assigned=HOST, **options).returncode, 0)
                self.assertFalse(self.settings.exists())
                self.assertFalse(self.active.exists())
        manual = self.stage('postinst', HOST, extra=second, status='UPGRADE')
        self.assertEqual(manual.returncode, 0, manual.stderr)
        self.assert_settings(HOST, LAN)

    def test_private_unicast_only(self):
        for options in [dict(host='172.23.4.0'), dict(host='172.23.7.255'), dict(host='::1'),
                        dict(host='127.0.0.1'), dict(host='192.0.2.3'), dict(host='172.32.9.5'),
                        dict(host=HOST, bits=8), dict(host=HOST, bits=31), dict(host=HOST, owner='0'),
                        dict(host=HOST, interface='docker0'), dict(host=HOST, interface='wg0'),
                        dict(host=HOST, assigned='172.23.7.22'),
                        dict(host=HOST+'\n'), dict(host=''), dict(host='0172.23.7.19')]:
            with self.subTest(options=options):
                self.assertNotEqual(self.stage('postinst', **options).returncode, 0)
                self.assertFalse(self.settings.exists())
                self.assertFalse(self.active.exists())

    def test_dsm_verifier(self):
        value='Escaped-$&!% value with test-fixture'
        for invalid in [dict(wizard_veoveo_user="a"), dict(wizard_veoveo_user="a/b"),
                        dict(wizard_veoveo_confirm="other"), dict(wizard_veoveo_password="short",wizard_veoveo_confirm="short")]:
            result=self.stage('preinst',HOST,**invalid)
            self.assertNotEqual(result.returncode,0)
            self.assertNotIn('sample pass',result.stderr+result.stdout)
        self.assertFalse(self.account.exists())
        result=self.stage('postinst',HOST,wizard_veoveo_password=value,wizard_veoveo_confirm=value)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertNotIn(value,result.stderr+result.stdout+self.account.read_text()+self.settings.read_text())
        _,salt,key=self.account.read_text().splitlines()
        self.assertEqual(bytes.fromhex(key),pbkdf2_hmac('sha256',value.encode(),bytes.fromhex(salt),600000,32))
        self.assertEqual(self.account.stat().st_mode & 0o777,0o600)
        self.assertEqual(self.enrollment.stat().st_mode & 0o777,0o700)
        self.assertNotEqual(self.stage('postinst',HOST).returncode,0)
        self.assertEqual(self.stage('postinst',HOST,status='UPGRADE').returncode,0)
        self.assertEqual(self.account.read_text().splitlines()[-1],key)

    def test_preupgrade_requires_original_installer(self):
        self.assertNotEqual(self.stage('preupgrade', HOST, status='UPGRADE').returncode, 0)
        self.assertEqual(self.stage('postinst', HOST).returncode, 0)
        original = (self.settings.read_bytes(), self.active.read_bytes())
        for owner, allowed in [('1037', True), ('1038', False)]:
            with self.subTest(owner=owner):
                result = self.stage('preupgrade', HOST, owner=owner, status='UPGRADE')
                self.assertEqual(result.returncode == 0, allowed, result.stderr)
                self.assertEqual((self.settings.read_bytes(), self.active.read_bytes()), original)

    def test_status_checks_the_selected_instance(self):
        script = (self.root / 'deploy/dsm-status.sh').read_text()
        # Use a shell function so checking the status never opens a real connection.
        setup = """curl() {
            for url in "$@"; do :; done
            [ "$url" = "$TEST_TARGET" ] || return 1
            printf '%s\\n' "$TEST_RESPONSE"
        }
        sleep() { return 0; }
        """
        self.assertEqual(self.stage('postinst', HOST).returncode, 0)
        instance = dict(line.split('=', 1) for line in self.settings.read_text().splitlines())['VV_DSM_INSTANCE']
        for action, response, expected in [('status', '<title>VeoVeo</title>', 3),
                                           ('status', 'ready-other', 3), ('status', 'ready-' + instance, 0),
                                           ('start', 'ready-' + instance, 0), ('start', '', 1), ('stop', '', 0)]:
            with self.subTest(action=action, expected=expected):
                env = dict(PATH='/usr/bin:/bin', SYNOPKG_PKGDEST=str(self.root), TEST_RESPONSE=response,
                           TEST_TARGET=f'http://{HOST}:8099/.well-known/veoveo/{instance}')
                result = subprocess.run(['/bin/sh', '-s', '--', action], cwd=self.root, env=env,
                                        input=setup+script, text=True, capture_output=True, timeout=5)
                self.assertEqual(result.returncode, expected, result.stderr)

    def test_status_waits_for_workers_without_hiding_a_failure(self):
        self.assertEqual(self.stage('postinst', HOST).returncode, 0)
        script = (self.root / 'deploy/dsm-status.sh').read_text()
        setup = """curl() {
            if [ ! -e waited ]; then return 1; fi
            printf 'ready-%s' "$instance"
        }
        sleep() { touch waited; }
        """
        for action in ('start', 'status'):
            target = self.root / 'waited'
            target.unlink(missing_ok=True)
            result = subprocess.run(['/bin/sh', '-s', '--', action], cwd=self.root,
                                    env={'SYNOPKG_PKGDEST': str(self.root)},
                                    input=setup+script, text=True, capture_output=True, timeout=5)
            self.assertTrue(target.exists())
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_fresh_install_preserves_existing_data(self):
        self.data.mkdir()
        data = self.data / 'config'
        data.symlink_to(self.root / 'missing')
        self.assertNotEqual(self.stage('preinst', HOST).returncode, 0)
        self.assertTrue(data.is_symlink())
        data.unlink()
        data.mkdir()
        self.assertEqual(self.stage('preinst', HOST).returncode, 0)
        saved = data / 'test.dat'
        saved.write_bytes(b'existing recorder')
        self.assertNotEqual(self.stage('preinst', HOST).returncode, 0)
        self.assertEqual(self.stage('preinst', HOST, status='UPGRADE').returncode, 0)
        self.assertEqual(saved.read_bytes(), b'existing recorder')

    def test_dsm_private_mounts_ready_before_start(self):
        self.assertEqual(self.stage('preinst', HOST).returncode, 0)
        self.assertFalse(self.data.exists())
        result = self.stage('postinst', HOST)
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in ['config', 'recordings', 'private', 'updates', 'control', 'discovery']:
            directory = self.var / name
            self.assertTrue(directory.is_dir() and not directory.is_symlink())
            self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
            self.assertEqual(list(directory.iterdir()), [])
        marker = self.data / 'recordings' / 'segment.mp4'
        marker.write_bytes(b'existing')
        self.assertNotEqual(self.stage('preinst', HOST).returncode, 0)
        self.assertEqual(self.stage('postinst', HOST, status='UPGRADE').returncode, 0)
        self.assertEqual(marker.read_bytes(), b'existing')

    def test_upgrade_from_0010_keeps_owner_and_recordings(self):
        self.assertEqual(self.stage('postinst', HOST).returncode, 0)
        self.account.unlink()
        for folder in ('updates', 'control', 'discovery'):
            (self.data / folder).rmdir()  # These mounts did not exist in 0010.
        saved = ('config/veoveo.db', 'config/secret.key', 'private/recovery', 'recordings/test.mp4')
        for rel in saved:
            (self.data / rel).write_bytes(rel.encode())
        for stage in ('preupgrade', 'preinst', 'postinst'):
            result = self.stage(stage, HOST, status='UPGRADE')
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.account.exists())
        for rel in saved:
            self.assertEqual((self.data / rel).read_bytes(), rel.encode())
        for folder in ('updates', 'control', 'discovery'):
            self.assertEqual(stat.S_IMODE((self.data / folder).stat().st_mode), 0o700)
        state = self.data / 'updates/state.json'
        state.write_bytes(b'previous')
        self.assertEqual(self.stage('postinst', HOST, status='UPGRADE').returncode, 0)
        self.assertEqual(state.read_bytes(), b'previous')

    def test_private_worker_mounts(self):
        config = spk.yaml.safe_load(spk.project(('app', 'media')))
        self.assertFalse({'update_bus', 'discovery_bus', 'releases'} & set(config['volumes']))
        roles = config['services']
        for role in ('web', 'motion', 'recorder', 'storage'):
            self.assertIn('live:/live', roles[role]['volumes'])
        for folder, writer, readers in (
            ('updates', 'updater', {'web', 'recorder', 'motion', 'storage', 'discovery'}),
            ('control', 'updater', {'web'}), ('discovery', 'discovery', {'web'})
        ):
            source = f'{spk.DATA}/{folder}:/{folder}'
            mounts = [(k,m) for k,svc in roles.items() for m in svc['volumes'] if m.startswith(source)]
            self.assertCountEqual(mounts, [(writer,source)] + [(r,source+':ro') for r in readers])
            self.assertEqual(roles[writer]['cap_drop'], ['ALL'])
            self.assertTrue(roles[writer]['read_only'])
            self.assertFalse(roles[writer].get('cap_add'))

    def test_dsm_mount_rejects_a_redirect_before_creation(self):
        self.assertNotEqual(self.stage('postinst', HOST, SYNOPKG_PKGVAR=str(self.root)).returncode, 0)
        self.data.symlink_to(self.root)
        self.assertNotEqual(self.stage('postinst', HOST).returncode, 0)
        self.data.unlink()
        self.data.mkdir()
        (self.var / 'private').symlink_to(self.root)
        self.assertNotEqual(self.stage('postinst', HOST).returncode, 0)
        self.assertFalse((self.data / 'config').exists())
        self.assertFalse(self.account.exists())
        self.assertFalse(self.settings.exists())

    def test_failed_preview_does_not_seed_new_install(self):
        for name in ('config', 'recordings', 'private/setup'):
            (self.pkgvar / name).mkdir(parents=True)
        old = self.pkgvar / 'config/veoveo.db'
        old.write_bytes(b'previous preview')
        for action in ('preinst', 'postinst'):
            result = self.stage(action, HOST)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(old.read_bytes(), b'previous preview')
        for path in ('config', 'recordings', 'private'):
            self.assertEqual(list((self.var / path).iterdir()), [])
        self.assertEqual(self.data.stat().st_mode & 0o777, 0o700)

    def test_fresh_install_detects_ports(self):
        for table in ('tcp', 'tcp6', 'udp', 'udp6'):
            with self.subTest(table=table):
                path = self.tables / table
                addr = '0' * (32 if table.endswith('6') else 8)
                tcp = table.startswith('tcp')
                port, state = (8099, '0A') if tcp else (8189, '07')
                path.write_text(f'0: {addr}:{port:04X} {addr}:0000 {state}\n')
                result = self.stage('preinst', HOST)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(str(port), result.stderr)
                path.write_text(f'0: {addr}:{port:04X} {addr}:0000 06\n' if tcp else '')
                self.assertEqual(self.stage('preinst', HOST).returncode, 0)
        (self.tables / 'udp').unlink()
        self.assertNotEqual(self.stage('preinst', HOST).returncode, 0)

    def test_postinstall_does_not_follow_links(self):
        keep = self.root / 'untouched.txt'
        keep.write_text('fixture')
        for path in (self.settings, self.active):
            with self.subTest(path=path.name):
                path.symlink_to(keep)
                self.assertNotEqual(self.stage('postinst', HOST).returncode, 0)
                self.assertTrue(path.is_symlink())
                self.assertEqual(keep.read_text(), 'fixture')
                path.unlink()

    def test_unchanged_existing_setup(self):
        prepare = runpy.run_path(str(ROOT / 'deploy/dsm-web.py'))['prepare']
        private = self.root / 'private'
        private.mkdir()
        setup = private / 'setup'
        with patch.object(os, 'fchown', side_effect=PermissionError('Operation not permitted')) as owner:
            prepare(private)
            self.assertEqual(stat.S_IMODE(setup.stat().st_mode), 0o700)
            self.assertEqual(setup.stat().st_uid, os.geteuid())
            prepare(private)
            for uid, mode in [(os.geteuid()+1, 0o700), (os.geteuid(), 0o755)]:
                meta = SimpleNamespace(st_uid=uid, st_mode=stat.S_IFDIR | mode)
                with self.subTest(uid=uid, mode=mode), patch.object(Path, 'lstat', return_value=meta):
                    with self.assertRaises(PermissionError):
                        prepare(private)
            owner.assert_not_called()
        setup.rmdir()
        setup.symlink_to(self.root)
        with self.assertRaises(PermissionError):
            prepare(private)

    def test_incorrect_images_rejected(self):
        cases = [
            ({'arch': 'arm64'}, 'Expected Linux AMD64'),
            ({'env': ['EXTRA=fixture']}, 'Unexpected runtime environment'),
            ({'corrupt': True}, 'Incorrect or compressed Docker layer'),
            ({'extra': [('recordings/sample', b'fixture')]}, 'Unexpected installation data'),
            ({'extra': [('app/web/stray', b'fixture')]}, 'Unexpected application file'),
            ({'media': True}, 'Unexpected media image'),
        ]
        for options, error in cases:
            with self.subTest(options=options):
                image(self.args.runtime, **options)
                with tarfile.open(self.args.runtime) as source, self.assertRaisesRegex(ValueError, error):
                    spk.read_image(source, options.get('media', False))

    def test_isolated_project_identity(self):
        self.assertEqual(spk.PACKAGE, 'VeoVeoNVR')
        self.assertEqual(spk.PRIVILEGE['username'], spk.PACKAGE)
        self.assertEqual(spk.RESOURCE['docker-project']['projects'][0]['name'], 'veoveo-nvr')
        old = self.root / 'var/packages/VeoVeo/var/recorder/config'
        old.mkdir(parents=True)
        marker = old / 'veoveo.db'
        marker.write_bytes(b'previous trial')
        for phase in ('preinst', 'postinst'):
            result = self.stage(phase, '', assigned=HOST)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(marker.read_bytes(), b'previous trial')
        self.assertTrue(self.account.is_file())
        self.assertFalse((self.data/'config/veoveo.db').exists())

    def test_offline_package(self):
        args = self.args
        app = image(args.runtime)
        media = image(args.media, media=True)
        with patch.object(spk, 'MEDIA_CONFIG', media), \
                patch.object(spk, 'icon', return_value=(ROOT/'web/icon-512.png').read_bytes()), \
                patch.object(spk.os, 'umask'), redirect_stdout(io.StringIO()):
            spk.build(args)
            with self.assertRaisesRegex(ValueError, 'Choose a new output'):
                spk.build(args)
        checksum = sha256(args.output.read_bytes()).hexdigest()
        self.assertEqual(args.output.with_suffix('.spk.sha256').read_text(), checksum + '  test.spk\n')
        with tarfile.open(args.output) as outer:
            wizard = json.load(outer.extractfile('WIZARD_UIFILES/install_uifile'))
            self.assertEqual(len(wizard), 1)
            self.assertTrue(wizard[0]['invalid_next_disabled'])
            fields = [(x['type'], x['subitems'][0]) for x in wizard[0]['items'] if 'type' in x]
            self.assertEqual([(kind, field['key']) for kind,field in fields], [
                ('textfield','wizard_veoveo_user'), ('password','wizard_veoveo_password'),
                ('password','wizard_veoveo_confirm'), ('textfield','wizard_veoveo_address')])
            self.assertEqual([f['validator']['allowBlank'] for _,f in fields], [False, False, False, True])
            self.assertEqual(fields[-1][1]['emptyText'], 'Automatic')
            self.assertFalse(any('defaultValue' in f or 'value' in f for _,f in fields))
            self.assertNotIn('VeoVeo-Setup', json.dumps(wizard))
            upgrade = json.load(outer.extractfile('WIZARD_UIFILES/upgrade_uifile'))
            field = upgrade[0]['items'][1]['subitems'][0]
            self.assertTrue(field['validator']['allowBlank'])
            self.assertEqual(field['emptyText'], 'Automatic')
            self.assertIn('optional', field['desc'])
            for script in [item for item in outer if item.name.startswith('scripts/')]:
                self.assertEqual(script.mode, 0o755)
                subprocess.run(['/bin/sh', '-n'], input=outer.extractfile(script).read(), check=True)
            worker = json.load(outer.extractfile('conf/resource'))['docker-project']
            project, = worker['projects']
            self.assertFalse(project['build_params']['build'])
            self.assertFalse(project['build_params']['force_pull'])
            self.assertEqual(json.load(outer.extractfile('conf/privilege'))['defaults']['run-as'], 'package')
            self.assertTrue(outer.getmember('scripts/start-stop-status').mode & 0o111)
            with tarfile.open(fileobj=outer.extractfile('package.tgz'), mode='r:gz') as inner:
                self.assertEqual(inner.getmember('project/enrollment').mode,0o700)
                self.assertNotIn('project/enrollment/admin',inner.getnames())
                for folder in ('project', 'project/deploy'):
                    entry = inner.getmember(folder)
                    self.assertTrue(entry.isdir())
                    self.assertEqual(entry.mode, 0o755)
                for name in ('media_lan.py', 'mediamtx.yml', 'dsm-web.py', 'dsm-link.py'):
                    file = 'project/deploy/' + name
                    self.assertEqual(inner.getmember(file).mode, 0o644)
                    self.assertEqual(inner.extractfile(file).read(), (ROOT / 'deploy' / name).read_bytes())
                for filename in ('project/.env', 'project/deploy/settings', 'project/deploy/active.yml'):
                    self.assertNotIn(filename, inner.getnames())
                config = inner.extractfile(project['path'] + '/compose.yaml').read()
                services = spk.yaml.safe_load(config)['services']
                with tarfile.open(fileobj=inner.extractfile(worker['preload-image']), mode='r:gz') as saved:
                    items = json.load(saved.extractfile('manifest.json'))
                    self.assertNotIn('ignored', saved.getnames())
                    self.assertEqual(len(items), 2)
                    for item in items:
                        data = saved.extractfile(item['Config']).read()
                        self.assertEqual(item['Config'], sha256(data).hexdigest() + '.json')
                        layer, = item['Layers']
                        digest = sha256(saved.extractfile(layer).read()).hexdigest()
                        self.assertEqual(json.loads(data)['rootfs']['diff_ids'], ['sha256:' + digest])
        tags = {item['Config']: item['RepoTags'] for item in items}
        self.assertEqual(set(services), {'web', 'motion', 'storage', 'recorder', 'realtime', 'localmedia',
                                         'lanmedia', 'discovery', 'updater'})
        for role, service in services.items():
            self.assertNotIn('VEO_SETUP_FOLDER_OWNER', service.get('environment', {}))
            self.assertNotIn('build', service)
            self.assertNotIn('ports', service)
            self.assertEqual(service['pull_policy'], 'never')
            self.assertEqual([service['image']], tags[(media if role == 'realtime' else app) + '.json'])
            self.assertNotIn('docker.sock', str(service.get('volumes', [])))
        self.assertEqual(spk.DATA, '/var/packages/VeoVeoNVR/var/recorder')
        self.assertNotIn(b'/volume1/docker', config)
        for role in ['web', 'motion', 'storage', 'recorder']:
            self.assertIn(spk.DATA + '/config:/config', services[role]['volumes'])
            self.assertEqual(services[role]['environment']['VEO_MIGRATE_COPY'], '0')
        deploy = './deploy:/veoveo:ro'
        self.assertIn(deploy, services['web']['volumes'])
        self.assertEqual([k for k,v in services.items() if './enrollment:/enrollment' in v['volumes']],['web'])
        self.assertEqual(services['web']['environment']['VEO_DSM_ACCOUNT'],'/enrollment/admin')
        self.assertIn(spk.DATA + '/private:/private', services['web']['volumes'])
        self.assertEqual(services['web']['environment']['VEO_SETUP_DIR'], '/private/setup')
        self.assertEqual(services['web']['command'], ['python3', '-IB', '/veoveo/dsm-web.py'])
        self.assertEqual(set(role for role, svc in services.items() if svc.get('network_mode') == 'host'),
                         {'discovery', 'lanmedia'})
        self.assertNotIn('environment', services['realtime'])
        self.assertEqual(services['realtime']['command'], ['/veoveo/active.yml'])
        self.assertEqual(services['realtime']['volumes'], [deploy])
        self.assertEqual(services['realtime']['network_mode'], 'service:web')
        self.assertEqual(services['localmedia']['network_mode'], 'service:web')
        self.assertEqual(services['lanmedia']['network_mode'], 'host')
        for role, mode in [('localmedia', 'media'), ('lanmedia', 'edge')]:
            service = services[role]
            self.assertNotIn('environment', service)
            self.assertEqual(service['command'], ['python3', '-IBu', '/veoveo/dsm-link.py', mode])
            self.assertEqual(service['volumes'], [deploy, 'lan_link:/link'])
            self.assertTrue(service['read_only'])
            self.assertEqual(service['cap_drop'], ['ALL'])
            self.assertEqual(service['user'], '65534:65534')
        self.assertEqual(spk.yaml.safe_load(config)['volumes']['lan_link']['driver_opts'],
                         dict(type='tmpfs', device='tmpfs', o='size=1m,uid=65534,gid=65534,mode=0700'))
