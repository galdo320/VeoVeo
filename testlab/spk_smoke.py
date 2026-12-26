"""Run the signed installer payload offline on a fresh GitHub-hosted Ubuntu VM.

The caller authenticates the SPK first. Never execute DSM lifecycle scripts on
the runner. Simulate postinst's output in temporary directories, isolate the
two host-network services, and probe the real app from inside its containers.
"""
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import synology_spk as spk

# SHA256 of the vetted runtime config with only the two COPY layer hashes
# normalized. This pins the Linux base, its layers, startup and build metadata.
BASE = '4214cea0e403cad0699f6d2cb551d7dca26cdd1ecf256998a0c148b3e2dc9d66'
ADDRESS, NET = '192.168.246.2', '192.168.246.0/24'
ROLES = {'web', 'recorder', 'motion', 'storage', 'updater', 'discovery',
         'realtime', 'localmedia', 'lanmedia'}


def verify_images(path):
    expected = {p for p in spk.release.runtime_files() if p.startswith(('web/', 'nvr/'))}
    writer = spk.writer_assets
    bundled = (writer.BUNDLED / writer.asset('amd64')).as_posix().lstrip('/')
    found_writer = False
    tags = []
    with tarfile.open(path, 'r:') as images:
        entries = ['manifest.json']
        manifest = json.load(images.extractfile('manifest.json'))
        assert len(manifest) == 2 and all(m.isfile() for m in images)
        for media, item in enumerate(manifest):
            assert set(item) == {'Config', 'Layers', 'RepoTags'}
            raw = images.extractfile(item['Config']).read()
            key = hashlib.sha256(raw).hexdigest()
            assert item['Config'] == key + '.json'
            tags.append(spk.tag(key, media))
            assert item['RepoTags'] == tags[-1:]
            config = json.loads(raw)
            assert (config['os'], config['architecture']) == ('linux', 'amd64')
            ids = config['rootfs']['diff_ids']
            assert len(ids) == len(item['Layers']) == (1 if media else 9)
            if media:
                assert key == spk.MEDIA_CONFIG
            else:
                for layer_id in ids[-2:]:
                    assert re.fullmatch(r'sha256:[a-f0-9]{64}', layer_id)
                    assert raw.count(layer_id.encode()) == 3
                    raw = raw.replace(layer_id.encode(), b'sha256:APP')
                assert hashlib.sha256(raw).hexdigest() == BASE
            entries.extend([item['Config'], *item['Layers']])
            for i, (name, digest) in enumerate(zip(item['Layers'], ids)):
                assert re.fullmatch(r'[a-f0-9]{64}/layer.tar|blobs/sha256/[a-f0-9]{64}', name)
                assert 'sha256:' + spk.hash_file(images.extractfile(name)) == digest
                if media or i < 7:
                    continue
                with tarfile.open(fileobj=images.extractfile(name), mode='r:') as layer:
                    for member in layer:
                        if member.isdir():
                            assert member.name in {'app','app/nvr','app/web','app/web/vendor','app/web/demo'}
                            continue
                        if i == 7 and member.name == bundled:
                            assert not found_writer and member.isfile()
                            assert member.size == writer.PINS['amd64'][0]
                            writer.expand(layer.extractfile(member).read(), 'amd64')
                            found_writer = True
                            continue
                        assert member.isfile() and member.name.startswith('app/nvr/' if i == 7 else 'app/web/')
                        rel = member.name[4:]
                        assert rel in expected
                        expected.remove(rel)
                        assert layer.extractfile(member).read() == (ROOT / rel).read_bytes(), rel
        assert found_writer and not expected and sorted(entries) == sorted(images.getnames())
    return tags


def unpack(package, folder):
    deploy = folder / 'deploy'
    deploy.mkdir(mode=0o755)
    deploy.chmod(0o755)
    files = {'project/deploy/' + f for f in ('dsm-link.py', 'dsm-web.py', 'mediamtx.yml', 'media_lan.py')}
    dirs = {'project', 'project/deploy', 'project/enrollment'}
    expected = dirs | files | {'project/compose.yaml', 'image.tar.gz'}
    image = folder / 'images.tar'
    with tarfile.open(package, 'r:') as outer:
        assert len(set(outer.getnames())) == len(outer.getnames())
        info = outer.extractfile('INFO').read().decode().splitlines()
        assert f'package="{spk.PACKAGE}"' in info and f'version="{spk.VERSION}-{spk.BUILD}"' in info
        assert 'arch="x86_64"' in info
        assert json.load(outer.extractfile('conf/resource')) == spk.RESOURCE
        assert json.load(outer.extractfile('WIZARD_UIFILES/install_uifile')) == spk.wizard()
        with tarfile.open(fileobj=outer.extractfile('package.tgz'), mode='r|gz') as payload:
            for m in payload:
                assert m.name in expected
                expected.remove(m.name)
                if m.name in dirs:
                    assert m.isdir()
                    continue
                assert m.isfile()
                data = payload.extractfile(m)
                if m.name == 'image.tar.gz':
                    with gzip.GzipFile(fileobj=data) as archive, image.open('xb') as dest:
                        shutil.copyfileobj(archive, dest, 1024 * 1024)
                elif m.name == 'project/compose.yaml':
                    project = yaml.safe_load(data)
                else:
                    source = ROOT / m.name.removeprefix('project/')
                    content = data.read()
                    assert content == source.read_bytes()
                    target = deploy / source.name
                    target.write_bytes(content)
                    target.chmod(0o644)
    assert not expected
    tags = verify_images(image)
    assert project == yaml.safe_load(spk.project(tags))
    print('PASS both Linux images, embedded application, relay, wizard and project match the checkout')
    return project, image


def configure(project, folder):
    # Match DSM file ownership with the unprivileged CI account. Never mount
    # system directories from the runner, even for the NAS time zone.
    for subdir in ('config','recordings','updates','control','discovery','private','enrollment'):
        (folder / subdir).mkdir(mode=0o700)
    shutil.copyfile('/usr/share/zoneinfo/Etc/UTC', folder / 'clock')
    user = f'{os.getuid()}:{os.getgid()}'
    secret = secrets.token_urlsafe(24)
    salt = secrets.token_bytes(16)
    proof = hashlib.pbkdf2_hmac('sha256', secret.encode(), salt, 600000, 32)
    account = folder / 'enrollment/admin'
    account.write_text(f'Owner\n{salt.hex()}\n{proof.hex()}\n')
    account.chmod(0o600)
    instance = secrets.token_hex(16)
    deploy = folder / 'deploy'
    settings = deploy / 'settings'
    settings.write_text(f'VV_DSM_HOST={ADDRESS}\nVV_DSM_NETWORK={NET}\n'
                        f'VV_DSM_SETUP_UID={os.getuid()}\nVV_DSM_INSTANCE={instance}\n')
    active = deploy / 'active.yml'
    active.write_text((deploy / 'mediamtx.yml').read_text() + f'\nwebrtcAdditionalHosts: ["{ADDRESS}"]\n')
    for path in (active, settings):
        path.chmod(0o644)

    project['networks'] = {'lab': {'internal': True, 'ipam': {'config': [{'subnet': NET}]}}}
    assert set(project['services']) == ROLES
    for role, service in project['services'].items():
        assert not service.get('ports') and 'build' not in service and service['pull_policy'] == 'never'
        service['restart'] = 'no'
        service.setdefault('user', user)
        service.pop('networks', None)
        if role == 'lanmedia':
            assert service.pop('network_mode') == 'host'
            service['networks'] = {'lab': {'ipv4_address': ADDRESS}}
        elif role in ('localmedia', 'realtime'):
            assert service['network_mode'] == 'service:web'
        else:
            service['network_mode'] = 'none'
        service['volumes'] = [v.replace(spk.DATA + '/', './').replace('/etc/localtime:', './clock:')
                              for v in service['volumes']]
    project['volumes']['live']['driver_opts']['o'] += f',uid={os.getuid()},gid={os.getgid()},mode=0700'
    (folder / 'compose.yaml').write_text(yaml.safe_dump(project))
    return secret


# The disposable password travels over stdin only. HTTP responses never leave
# the container. This also checks the exact per-instance DSM readiness URL.
EDGE = r"""
import json, os, socket, struct, sys, time
from http.client import HTTPConnection, HTTPException
from pathlib import Path
cfg = dict(row.split('=', 1) for row in Path('/veoveo/settings').read_text().splitlines())
host, instance = cfg['VV_DSM_HOST'], cfg['VV_DSM_INSTANCE']
def request(path, data=None, cookie=''):
    conn = HTTPConnection(host, 8099, timeout=3)
    try:
        conn.request('POST' if data else 'GET', path, data,
                     {'Content-Type': 'application/json', 'Cookie': cookie})
        response = conn.getresponse()
        return response.status, response.read(), response.getheader('Set-Cookie', '').split(';')[0]
    finally:
        conn.close()

def ready():
    code, body, _ = request('/.well-known/veoveo/' + instance)
    return code == 200 and body == b'ready-' + instance.encode()

deadline = time.monotonic() + 38
while time.monotonic() < deadline:
    try:
        if ready():
            break
    except (OSError, HTTPException):
        pass
    time.sleep(.5)
else:
    raise SystemExit('Instance readiness timed out')
status, page, _ = request('/')
assert status == 200 and b'<title>VeoVeo</title>' in page
data = json.dumps({'user':'Owner', 'password':sys.stdin.read()})
status, body, cookie = request('/api/login', data)
assert status == 200 and cookie and json.loads(body)['ok']
def get(path):
    status, body, _ = request(path, cookie=cookie)
    assert status == 200
    return json.loads(body)
state, updates = get('/api/state'), get('/api/updates')
assert state['webrtc'] and not state['cameras'] and state['storage']['available']
assert updates['ready'] and updates['current'] == state['version'] == sys.argv[1]
assert updates['channel'] == 'preview'
for i in range(3):
    time.sleep(1)
    assert ready()
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
    probe.sendto(struct.pack('!HHI12s', 1, 0, 0x2112A442, os.urandom(12)), (host, 8189))
"""

MEDIA = r"""
import socket, time
from http.client import HTTPConnection
from pathlib import Path
host = '127.0.0.1'
path = '/veo_' + '0' * 24
with socket.create_connection((host, 18554), timeout=3) as sock:
    sock.sendall(f'OPTIONS rtsp://{host}:18554{path} RTSP/1.0\r\nCSeq: 1\r\n\r\n'.encode())
    with sock.makefile('rb') as response:
        assert response.readline().startswith(b'RTSP/1.0 200 ')
conn = HTTPConnection(host, 18889, timeout=3)
conn.request('OPTIONS', path + '/whep', headers={'Origin':'http://127.0.0.1:8099',
                                               'Access-Control-Request-Method':'POST'})
assert conn.getresponse().status in (200, 204)
conn.close()
# A new loopback peer is created only when the packet traverses the edge,
# shared Unix socket, and internal media relay. This is not an ICE session.
media = f'0100007F:{8189:04X}'
for _ in range(20):
    rows = [line.split() for line in Path('/proc/net/udp').read_text().splitlines()[1:]]
    if any(row[1] == media for row in rows) and any(row[2] == media for row in rows):
        break
    time.sleep(.2)
else:
    raise SystemExit('MediaMTX listener or forwarded UDP peer missing.')
"""


def exercise(folder, image, secret):
    project = 'veosmoke' + secrets.token_hex(6)
    env = dict(PATH=os.environ['PATH'], HOME=str(folder), DOCKER_HOST='unix:///var/run/docker.sock')
    def docker(*args, data=b'', timeout=50):
        return subprocess.run(['docker', *args], input=data, cwd=folder, env=env,
                              stdout=subprocess.PIPE, timeout=timeout, check=True).stdout

    def compose(*args, **kwargs):
        return docker('compose', '-p', project, '-f', 'compose.yaml', *args, **kwargs)

    config = json.loads(compose('config', '--format', 'json'))
    assert config['name'] == project and set(config['services']) == ROLES
    assert set(config['networks']) == {'lab'} and config['networks']['lab']['internal']
    for svc in config['services'].values():
        assert not svc.get('ports') and svc.get('network_mode') != 'host'
        for mount in svc['volumes']:
            if mount['type'] == 'bind':
                assert Path(mount['source']).resolve().is_relative_to(folder)
    docker('image', 'load', '--input', str(image))
    recovery = folder / 'private/setup/VeoVeo-Recovery.txt'
    initial = None
    try:
        for step in ('fresh enrollment', 'restart'):
            compose('up', '-d', '--pull', 'never', '--no-build')
            compose('exec', '-T', 'lanmedia', 'python3', '-IB', '-c', EDGE, spk.VERSION, data=secret.encode())
            compose('exec', '-T', 'web', 'python3', '-IB', '-c', MEDIA)
            assert set(compose('ps', '--services', '--status', 'running').decode().split()) == ROLES
            assert not (folder / 'enrollment/admin').exists()
            assert not (recovery.parent / 'VeoVeo-Setup.txt').exists()
            assert recovery.stat().st_size == 44 and recovery.stat().st_mode & 0o777 == 0o600
            digest = hashlib.sha256(recovery.read_bytes()).digest()
            if initial is None:
                initial = digest
            assert digest == initial
            print(f'PASS {step}, nine services, instance readiness, login, updater, RTSP, WHEP, UDP and recovery')
            if step == 'restart':
                for role in ('motion', 'web'):
                    compose('exec', '-T', '-e', 'VEO_DISPOSABLE=preview', role, 'python3', '-B', '-', role,
                            data=(ROOT/'testlab/preview_bridge.py').read_bytes())
                print('PASS selected alert photo with read-only web and running motion service')
            if step == 'fresh enrollment':
                compose('down', '--timeout', '12')
    finally:
        compose('down', '--volumes', '--timeout', '12')


def main():
    temp = Path(os.environ.get('RUNNER_TEMP', ''))
    if not (__debug__ and os.environ.get('GITHUB_ACTIONS') == 'true' and
            os.environ.get('VEO_CI_RUNNER', os.environ.get('RUNNER_ENVIRONMENT')) == 'github-hosted' and
            os.environ.get('RUNNER_OS') == 'Linux' and os.environ.get('RUNNER_ARCH') == 'X64' and
            sys.platform == 'linux' and 'ID=ubuntu' in Path('/etc/os-release').read_text().splitlines() and
            os.getuid() != 0 and temp.is_absolute() and temp.is_dir()):
        raise SystemExit('Requires a disposable GitHub-hosted Ubuntu x64 runner.')
    if len(sys.argv) != 2:
        raise SystemExit('Specify exactly one verified SPK.')
    package = Path(sys.argv[1])
    if package.is_symlink() or not package.is_file() or package.suffix != '.spk':
        raise SystemExit('Expected a local SPK file.')
    os.umask(0o077)
    with tempfile.TemporaryDirectory(dir=temp.resolve(), prefix='veo-spk-') as work:
        folder = Path(work)
        project, image = unpack(package, folder)
        secret = configure(project, folder)
        exercise(folder, image, secret)


if __name__ == '__main__':
    main()
