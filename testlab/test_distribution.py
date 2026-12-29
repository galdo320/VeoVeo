"""Offline Compose and first-install kit checks. No Docker daemon is needed."""
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import yaml

from nvr.release_feed import RUNTIME
from tools import release

ROOT = Path(__file__).resolve().parents[1]
BASE = (ROOT / 'compose.yaml').read_text(encoding='utf-8')
DATA = {'web', 'recorder', 'motion', 'storage'}
MEDIA = {'realtime', 'localmedia'}


class ComposeDistribution(unittest.TestCase):
    def test_desktop_defaults(self):
        # Check both the actual interpolation keys and Docker's default mapping.
        source = yaml.safe_load(BASE)
        self.assertEqual(source['services']['web']['ports'], [
            '${VEOVEO_BIND:-127.0.0.1}:${VEOVEO_PORT:-8099}:8099/tcp',
            '${VEO_LAN_IP:-127.0.0.1}:8189:18189/udp'])
        desktop = yaml.safe_load(re.sub(r'\$\{[A-Z_]+:-([^}]+)\}', r'\1', BASE))
        self.check_project(desktop, '127.0.0.1', 'loopback', 8099, 'Etc/UTC', False)

    def test_synology_render(self):
        template = release.synology_template()
        self.assertEqual(set(re.findall('@([A-Z]+)@', template)), {'HOST', 'LAN', 'PORT', 'ZONE'})
        self.assertNotIn('${', template)
        self.assertIn(release.VERSION, template.splitlines()[0])
        params = {'HOST': '172.21.43.123', 'LAN': '172.21.40.0/21',
                  'PORT': '8201', 'ZONE': 'America/Puerto_Rico'}
        for key, value in params.items():
            template = template.replace('@'+key+'@', value)
        self.check_project(yaml.safe_load(template), params['HOST'], params['LAN'],
                           int(params['PORT']), params['ZONE'], True)

    def check_project(self, project, host, network, port, zone, dsm):
        services = project['services']
        self.assertEqual(set(services), DATA | MEDIA | {'discovery', 'updater'})
        # Check the expanded anchors in both the desktop and DSM projects.
        self.assertEqual([name for name, svc in services.items() if 'build' in svc], ['web'])
        self.assertEqual(services['web']['build'], '.')
        runtime = services['web']['image']
        self.assertEqual(runtime, f'veoveo-local:runtime-{RUNTIME}')
        for name in services.keys() - MEDIA:
            self.assertEqual(services[name]['image'], runtime, name)
            self.assertEqual(services[name]['pull_policy'], 'build' if name == 'web' else 'never', name)
        self.assertEqual('config' in project['volumes'], not dsm)
        self.assertEqual(project['volumes']['live']['driver_opts']['type'], 'tmpfs')
        for name, service in services.items():
            with self.subTest(service=name):
                self.assertFalse(service.get('privileged'))
                self.assertFalse(service.get('cap_add'))
                self.assertFalse(service.get('devices'))
                self.assertIn('no-new-privileges:true', service['security_opt'])
                self.assertEqual(service.get('network_mode') == 'host', dsm and name == 'discovery')
                self.assertEqual('ports' in service, name == 'web')
                mounts = service.get('volumes', [])
                env = service.get('environment', {})
                self.assertNotIn('NVR_PASSWORD', env)
                for mount in mounts:
                    self.assertNotIn('docker.sock', mount)
                    if name not in DATA:
                        self.assertNotIn(mount.split(':')[1], ('/config', '/recordings', '/setup'))
                if name in DATA:
                    self.assertEqual(env['TZ'], zone)
                    self.assertEqual(env.get('VEO_MIGRATE_COPY'), '1' if dsm else None)
                    self.assertIn(('./config' if dsm else 'config') + ':/config', mounts)
                    self.assertEqual('/etc/localtime:/run/nas-localtime:ro' in mounts, dsm)
                    self.assertIn('releases:/updates:ro', mounts)
                    self.assertIn('./recordings:/recordings'+(':ro' if name == 'web' else ''), mounts)
                else:
                    self.assertTrue(service['read_only'])
                    self.assertEqual(service['cap_drop'], ['ALL'])
                if name in MEDIA:
                    self.assertEqual(service['network_mode'], 'service:web')
                    self.assertEqual(service['user'], '65534:65534')
                    self.assertTrue(all(mount.endswith(':ro') for mount in mounts))
        web = services['web']
        self.assertEqual(web['ports'], [f'{host}:{port}:8099/tcp', f'{host}:8189:18189/udp'])
        self.assertIn('./setup:/setup', web['volumes'])
        self.assertEqual(web['environment']['VEO_SETUP_DIR'], '/setup')
        self.assertEqual(web['environment'].get('VEO_SETUP_FOLDER_OWNER'), '1' if dsm else None)
        self.assertEqual(web['environment']['VEO_WEBRTC'], '1')
        self.assertEqual(services['localmedia']['environment'], {'VEO_LAN_IP': host, 'VEO_LAN_CIDR': network})
        self.assertEqual(services['realtime']['environment']['MTX_WEBRTCADDITIONALHOSTS'], host)
        self.assertRegex(services['realtime']['image'], r'@sha256:[0-9a-f]{64}$')
        update = services['updater']
        self.assertEqual(update['networks'], ['updates'])
        self.assertEqual(set(update['volumes']), {'releases:/updates', 'update_bus:/control'})
        self.assertRegex(update['environment']['VEO_KEY_SHA256'], r'^[0-9a-f]{64}$')
        self.assertRegex(update['environment']['VEO_PUBLISHER'], r'^[\w.-]+/VeoVeo$')

    def test_internal_media_listeners(self):
        media = yaml.safe_load((ROOT / 'deploy/mediamtx.yml').read_text(encoding='utf-8'))
        mac = yaml.safe_load((ROOT / 'macos/Service/relay.yml').read_text(encoding='utf-8'))
        for relay in (media, mac):
            self.assertEqual(relay['writeQueueSize'], 1024)
        self.assertEqual(media['rtspAddress'], '127.0.0.1:18554')
        self.assertEqual(media['webrtcAddress'], '127.0.0.1:18889')
        self.assertEqual(media['webrtcLocalUDPAddress'], '127.0.0.1:8189')
        self.assertFalse(media['webrtcIPsFromInterfaces'])
        self.assertEqual(media['webrtcICEServers2'], [])
        for user in media['authInternalUsers']:
            self.assertEqual(user['ips'], ['127.0.0.1'])


class InstallerDistribution(unittest.TestCase):
    def test_complete_platform_kits(self):
        # Derive expected sources independently of tools.release.runtime_files.
        patterns = ('nvr/*.py', 'web/*.css', 'web/*.js', 'web/icon*.png', 'web/icon.svg', 'web/veoveo.svg', 'web/veoveo-ink.svg',
                    'web/index.html', 'web/manifest.webmanifest', 'web/demo/*.jpg',
                    'web/vendor/*.js', 'web/vendor/*-LICENSE.txt', 'web/vendor/*.woff2')
        runtime = {file.relative_to(ROOT).as_posix() for pattern in patterns for file in ROOT.glob(pattern)}
        runtime.update(('.dockerignore', 'Dockerfile', 'deploy/mediamtx.yml', 'deploy/lan_proxy.py'))
        self.assertIn('nvr/first_run.py', runtime)
        self.assertIn('web/first-run.js', runtime)
        common = runtime | {'START-HERE.md', 'setup/README.txt'}
        extra = {'Mac': {'compose.yaml', 'Start VeoVeo.command'},
                 'Windows': {'compose.yaml', 'Start VeoVeo.cmd'},
                 'Synology': {'MIGRATION.md', 'Synology Setup.html'}}
        with TemporaryDirectory() as tmp, patch.object(release, 'OUT', Path(tmp)):
            for platform, files in extra.items():
                with self.subTest(platform=platform):
                    path = release.installer(platform)
                    self.assertEqual(path.name, f'VeoVeo-{platform}-{release.VERSION}.zip')
                    with ZipFile(path) as kit:
                        self.assertIsNone(kit.testzip())
                        self.assertCountEqual(kit.namelist(), ['VeoVeo/'+name for name in common | files])
                        for entry in kit.infolist():
                            mode = entry.external_attr >> 16
                            self.assertTrue(stat.S_ISREG(mode), entry.filename)
                            self.assertEqual(bool(mode & 0o111), entry.filename.endswith('.command'))
                        for name in runtime:
                            self.assertEqual(kit.read('VeoVeo/'+name), (ROOT/name).read_bytes(), name)
                        guide = 'SYNOLOGY' if platform == 'Synology' else 'DESKTOP'
                        self.assertEqual(kit.read('VeoVeo/START-HERE.md'), (ROOT/f'docs/{guide}.md').read_bytes())
                        self.assertIn(b'VeoVeo-Setup.txt', kit.read('VeoVeo/setup/README.txt'))
                        if platform == 'Synology':
                            self.assertEqual(kit.read('VeoVeo/MIGRATION.md'), (ROOT/'docs/MIGRATION.md').read_bytes())
                            wizard = kit.read('VeoVeo/Synology Setup.html').decode('utf-8')
                            self.assertEqual(wizard, release.wizard())
                            self.assertNotIn('/*COMPOSE*/', wizard)
                            self.assertNotIn('@@ICON@@', wizard)
                        else:
                            self.assertEqual(kit.read('VeoVeo/compose.yaml'), (ROOT/'compose.yaml').read_bytes())
                            launcher = 'Start VeoVeo.' + ('command' if platform == 'Mac' else 'cmd')
                            source = (ROOT/launcher).read_bytes().replace(b'\r\n', b'\n')
                            if platform == 'Windows':
                                source = source.replace(b'\n', b'\r\n')
                            self.assertEqual(kit.read('VeoVeo/'+launcher), source)


if __name__ == '__main__':
    unittest.main()
