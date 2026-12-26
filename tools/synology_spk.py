"""Build an offline DSM installer from Linux/amd64 docker save archives.

Build on a workstation. Never put installation data or a launch password in
an installer. The NAS only imports the two bundled images.
"""
import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import tarfile
from tempfile import TemporaryDirectory

import yaml

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import release
from nvr import writer_assets
from tools.privacy_guard import check_assets

ROOT = release.ROOT
VERSION = release.VERSION
BUILD = '0036'
PACKAGE = 'VeoVeoNVR'
DATA = f'/var/packages/{PACKAGE}/var/recorder'
MEDIA_CONFIG = '342dc7a774f94783fd4414e8b04b665f2013e90ab9f8520896be707485465c51'
RESOURCE = {'docker-project': {
    'preload-image': 'image.tar.gz',
    'projects': [{'name': 'veoveo-nvr', 'path': 'project',
                  'build_params': {'build': False, 'force_pull': False, 'force_recreate': True}}]
}}
PRIVILEGE = {'defaults': {'run-as': 'package'}, 'username': PACKAGE}


def wizard(upgrade=False, resume=False):
    address = {'type': 'textfield', 'subitems': [
        {'key': 'wizard_veoveo_address', 'desc': 'NAS IPv4 address (optional)',
         'emptyText': 'Automatic', 'validator': {'allowBlank': True, 'maxLength': 15}}
    ]}
    if upgrade or resume:
        return [{
            'step_title': 'Reconnect your existing VeoVeo recorder' if resume else 'Connect VeoVeo',
            'items': [
                {'desc': ('Choose the original volume. This requires the existing account and recovery file.'
                          if resume else 'Leave this blank to keep your current NAS address.')},
                address,
                {'desc': 'If the original address changed and several LANs are active, '
                         'enter the private IPv4 address you use for DSM.'}
            ]
        }]
    # Only the new VeoVeo login is required on a single LAN. Keep the override
    # last for multi-homed recorders, where guessing a LAN would be ambiguous.
    return [{
        'step_title': 'Create your VeoVeo administrator',
        'invalid_next_disabled': True,
        'items': [
            {'desc': 'Choose a separate VeoVeo login. Use 3–32 characters for the username '
                     'and 12–128 for the password.'},
            {'type': 'textfield', 'subitems': [
                {'key': 'wizard_veoveo_user', 'desc': 'Username',
                 'validator': {'allowBlank': False, 'minLength': 3, 'maxLength': 32,
                               'regex': {'expr': '/^[a-zA-Z0-9][a-zA-Z0-9_.-]{2,31}$/',
                                         'errorText': 'Start with a letter or digit. Use letters, digits, dots, underscores or hyphens.'}}}]},
            *[{'type': 'password', 'subitems': [
                {'key': 'wizard_veoveo_' + field, 'desc': label,
                 'validator': {'allowBlank': False, 'minLength': 12, 'maxLength': 128}}]}
              for field, label in [('password', 'New password'), ('confirm', 'Confirm password')]],
            address,
            {'desc': 'Leave the address blank for automatic setup. Only enter the private address '
                     'you use for DSM if your NAS has multiple active LAN addresses.'},
        ]
    }]


HOST = '127.0.0.1'
LAN = '127.0.0.1/32'


def check(ok, message):
    if not ok:
        raise ValueError(message)


def hash_file(file):
    digest = hashlib.sha256()
    for block in iter(lambda: file.read(1024 * 1024), b''):
        digest.update(block)
    return digest.hexdigest()


def put(archive, name, content, mode=0o644):
    if isinstance(content, str):
        content = content.encode()
    info = tarfile.TarInfo(name)
    info.mode = mode
    if isinstance(content, Path):
        info.size = content.stat().st_size
        with content.open('rb') as src:
            archive.addfile(info, src)
    else:
        info.size = len(content)
        archive.addfile(info, io.BytesIO(content))


def read_image(archive, media):
    """Only carry the single tagged image's config and verified rootfs layers."""
    names = archive.getnames()
    check(len(names) == len(set(names)), 'Duplicate Docker entry')
    items = json.load(archive.extractfile('manifest.json'))
    check(len(items) == 1, 'Use a single image export, not a project backup')
    item = items[0]
    raw = archive.extractfile(item['Config']).read()
    key = hashlib.sha256(raw).hexdigest()
    check(item['Config'] in (key+'.json', 'blobs/sha256/'+key), 'Invalid image config digest')
    image = json.loads(raw)
    check((image['os'], image['architecture']) == ('linux','amd64'), 'Expected Linux AMD64')
    if media:
        check(key == MEDIA_CONFIG and image['config']['Entrypoint'] == ['/mediamtx'],
              'Unexpected media image')
    else:
        check(image['config']['Cmd'] == ['python3','-B','-m','nvr.supervisor','web'],
              'Wrong recorder image')
        check(not image['config'].get('Entrypoint'), 'Unexpected custom entrypoint')
        allow = {'PATH','LANG','GPG_KEY','PYTHON_VERSION','PYTHON_SHA256','TZ',
                 'PYTHONUNBUFFERED','PYTHONDONTWRITEBYTECODE','NVR_DATA','NVR_ROOTS',
                 'NVR_LIVE','NVR_WEB','NVR_PORT','NVR_SEGMENT_SECONDS'}
        check(all(x.partition('=')[0] in allow for x in image['config']['Env']),
              'Unexpected runtime environment')
    layers = item['Layers']
    diff_ids = image['rootfs']['diff_ids']
    check(len(layers) == len(diff_ids) > 0, 'Invalid layer count')
    expected = {p for p in release.runtime_files() if p.startswith(('web/', 'nvr/'))}
    found = set()
    writer = (writer_assets.BUNDLED / writer_assets.asset('amd64')).as_posix().lstrip('/')
    seen_writer = False
    for name, digest in zip(layers, diff_ids):
        member = archive.getmember(name)
        check(member.isfile() and re.fullmatch(r'[a-f0-9]{64}/layer.tar|blobs/sha256/[a-f0-9]{64}', name),
              'Expected a Docker save layer')
        check('sha256:'+hash_file(archive.extractfile(name)) == digest,
              'Incorrect or compressed Docker layer')
        if media:
            continue
        with tarfile.open(fileobj=archive.extractfile(name), mode='r:') as layer:
            for entry in layer:
                path = entry.name.removeprefix('./').lstrip('/')
                if path.startswith('usr/local/share/veoveo/') and not entry.isdir():
                    check(not seen_writer and path == writer and entry.isfile() and
                          entry.size == writer_assets.PINS['amd64'][0], 'Unexpected recording helper')
                    writer_assets.expand(layer.extractfile(entry).read(), 'amd64')
                    seen_writer = True
                check(path.split('/')[0] not in {'config','recordings','setup','control','updates','live'},
                      'Unexpected installation data in image')
                if path.startswith('app/') and not entry.isdir():
                    rel = path[4:]
                    check(entry.isfile() and rel in expected and rel not in found and
                          layer.extractfile(entry).read() == (ROOT/rel).read_bytes(),
                          'Unexpected application file '+rel)
                    found.add(rel)
    check(media or found == expected, 'Incomplete application source')
    return key, raw, layers


def tag(key, media):
    return 'veoveo-nvr:' + ('media-' if media else 'app-') + key[:16]


def preload(output, app, media):
    manifest = []
    copied = set()
    with output.open('wb') as sink, gzip.GzipFile(filename='', fileobj=sink, mode='wb',
            compresslevel=3, mtime=0) as packed, tarfile.open(mode='w|', fileobj=packed) as dest:
        for is_media, path in enumerate([app, media]):
            with tarfile.open(path) as source:
                key, raw, layers = read_image(source, is_media)
                put(dest, key+'.json', raw)
                for name in layers:
                    if name in copied:
                        continue
                    info = tarfile.TarInfo(name)
                    info.size = source.getmember(name).size
                    dest.addfile(info, source.extractfile(name))
                    copied.add(name)
                manifest.append({'Config': key+'.json','RepoTags': [tag(key,is_media)],'Layers':layers})
        put(dest, 'manifest.json', json.dumps(manifest))
    return [m['RepoTags'][0] for m in manifest]


def project(tags):
    # Keep the existing desktop template intact. DSM is responsible for the
    # actual clock via /run/nas-localtime. UTC is the fallback on read failure.
    src = release.synology_template()
    for key, value in [('HOST', HOST), ('LAN', LAN), ('PORT', '8099'), ('ZONE', 'Etc/UTC')]:
        src = src.replace('@' + key + '@', value)
    cfg = yaml.safe_load(src)
    for key in list(cfg):
        if key.startswith('x-'):
            del cfg[key]
    services = cfg['services']
    web = services['web']
    # Keep Compose static. DSM builds before postinst, even if it starts
    # the project later. Only the LAN relay may listen on the selected IP.
    mount = './deploy:/veoveo:ro'
    web.pop('ports', None)
    web['command'] = ['python3', '-IB', '/veoveo/dsm-web.py']
    web['volumes'].append(mount)
    web['volumes'].append('./enrollment:/enrollment')
    web['environment'].update(VEO_SETUP_DIR='/private/setup', VEO_DSM_ACCOUNT='/enrollment/admin')
    rtc = services['realtime']
    rtc.pop('environment', None)
    rtc['volumes'] = [mount]
    rtc['command'] = ['/veoveo/active.yml']
    local = services['localmedia']
    local.pop('environment', None)
    local['command'] = ['python3', '-IBu', '/veoveo/dsm-link.py', 'media']
    local['volumes'] = [mount, 'lan_link:/link']
    services['lanmedia'] = dict(local, network_mode='host', depends_on=['localmedia'],
                                command=['python3', '-IBu', '/veoveo/dsm-link.py', 'edge'])
    cfg['volumes']['lan_link'] = {
        'driver': 'local',
        'driver_opts': {'type': 'tmpfs', 'device': 'tmpfs',
                        'o': 'size=1m,uid=65534,gid=65534,mode=0700'},
    }
    # DSM starts the recorder processes as the package account. Empty Docker
    # volumes and the image root are not writable by that account. Prepare
    # these paths alongside config, with one writer per mount.
    private_mounts = {'releases': ('updates', 'updater'),
                      'update_bus': ('control', 'updater'),
                      'discovery_bus': ('discovery', 'discovery')}
    for volume in private_mounts:
        del cfg['volumes'][volume]
    # The storage worker initializes the same /live/cache as the recorder.
    services['storage']['volumes'].append('live:/live')
    for role, service in services.items():
        service.pop('build', None)
        service['image'] = tags[int(role == 'realtime')]
        service['pull_policy'] = 'never'
        environment = service.get('environment', {})
        environment.pop('VEO_SETUP_FOLDER_OWNER', None)
        if 'VEO_MIGRATE_COPY' in environment:
            environment['VEO_MIGRATE_COPY'] = '0'
        for i, mount in enumerate(service.get('volumes', [])):
            volume = mount.partition(':')[0]
            if volume in private_mounts:
                folder, writer = private_mounts[volume]
                check(mount.split(':')[1] == '/' + folder, 'Unexpected mount ' + mount)
                service['volumes'][i] = f'{DATA}/{folder}:/{folder}' + ('' if role == writer else ':ro')
            if mount.startswith(('./config:', './recordings:', './setup:')):
                service['volumes'][i] = (DATA + '/private:/private' if mount.startswith('./setup:')
                                         else DATA + mount[1:])
    return yaml.safe_dump(cfg, sort_keys=False, width=160)


def icon(size):
    from PIL import Image
    with Image.open(ROOT/'web/icon-512.png') as source:
        buffer = io.BytesIO()
        source.resize((size,size),Image.Resampling.LANCZOS).save(buffer, format='PNG')
        return buffer.getvalue()


def package(output, archive, resume=False):
    metadata = {
        'package':PACKAGE, 'displayname':'VeoVeo', 'version':VERSION+'-'+BUILD,
        'arch':'x86_64', 'os_min_ver':'7.2.1-69057', 'maintainer':'VeoVeo',
        'description':'Local camera recorder with integrated WebRTC. Automatic setup on a single private LAN.',
        'install_dep_packages':'ContainerManager>=20.10.23-1432',
        'adminprotocol':'http', 'adminport':'8099', 'checkport':'yes',
        'ctl_stop':'yes', 'precheckstartstop':'no', 'silent_install':'no',
        'extractsize':str((archive.stat().st_size+1023)//1024)
    }
    if resume:
        metadata.update(description='Restore an existing VeoVeo package registration on its original volume. Requires the original recorder database.')
    info = ''.join(f'{key}="{value}"\n' for key,value in metadata.items())
    network = (ROOT / 'deploy/dsm-network.sh').read_text().replace('@RESUME@', 'yes' if resume else 'no')
    status = (ROOT / 'deploy/dsm-status.sh').read_text()
    with tarfile.open(output,'w',format=tarfile.USTAR_FORMAT) as spk:
        put(spk,'INFO',info)
        put(spk,'PACKAGE_ICON.PNG',icon(64))
        put(spk,'PACKAGE_ICON_256.PNG',icon(256))
        put(spk,'conf/privilege',json.dumps(PRIVILEGE))
        put(spk,'conf/resource',json.dumps(RESOURCE))
        for action in ('install', 'upgrade'):
            put(spk, 'WIZARD_UIFILES/' + action + '_uifile', json.dumps(wizard(action == 'upgrade', resume)))
        for stage in ('preinst', 'postinst', 'preupgrade'):
            put(spk, 'scripts/' + stage, network.replace('@STAGE@', stage), 0o755)
        for script in ['preuninst','postuninst','postupgrade']:
            put(spk,'scripts/'+script,'#!/bin/sh\nexit 0\n',0o755)
        put(spk,'scripts/start-stop-status',status,0o755)
        put(spk,'package.tgz',archive)


def build(args):
    os.umask(0o077)
    output = args.output.resolve()
    output.parent.mkdir(parents=True,exist_ok=True)
    check(not output.exists(), 'Choose a new output file')
    with TemporaryDirectory(dir=output.parent) as temp:
        work = Path(temp)
        saved = work/'image.tar.gz'
        tags = preload(saved,args.runtime,args.media)
        compose = project(tags)
        inner = work/'package.tgz'
        # Images are already compressed. Avoid re-compressing the whole stream.
        with inner.open('wb') as sink, gzip.GzipFile(filename='',fileobj=sink,mode='wb',
                compresslevel=0,mtime=0) as packed, tarfile.open(mode='w|',fileobj=packed) as payload:
            for name in ('project', 'project/deploy', 'project/enrollment'):
                entry = tarfile.TarInfo(name)
                entry.type = tarfile.DIRTYPE
                entry.mode = 0o700 if name == 'project/enrollment' else 0o755
                payload.addfile(entry)
            put(payload,'project/compose.yaml',compose)
            for name in ['mediamtx.yml','media_lan.py','dsm-web.py','dsm-link.py']:
                put(payload,'project/deploy/'+name,ROOT/'deploy'/name)
            put(payload,'image.tar.gz',saved)
        check(output.suffix == '.spk', 'Choose an SPK filename')
        target = work/output.name
        package(target,inner,resume=getattr(args, 'resume', False))
        with target.open('rb') as built:
            checksum = hash_file(built)
        sums = target.with_suffix('.spk.sha256')
        sums.write_text(checksum+'  '+output.name+'\n')
        check_assets([target, sums])
        target.rename(output)
        sums.replace(output.with_suffix('.spk.sha256'))
        print('SPK verified', output.stat().st_size, checksum)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for field in ['runtime','media','output']:
        cli.add_argument('--'+field, type=Path, required=True)
    build(cli.parse_args())
