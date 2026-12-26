"""Prepare offline first-install kits and the demonstration from the same app."""
from base64 import b64encode
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / 'web'
OUT = ROOT / 'outputs'
if __package__ in (None, ''):
    sys.path.insert(0, str(ROOT))
from nvr.release_feed import api_version, allowed_file, BOOTSTRAP
from tools.privacy_guard import check_assets

VERSION = api_version((ROOT / 'nvr/api.py').read_bytes())


def mac_build():
    major, minor, patch = map(int, VERSION.split('.'))
    if not (0 <= minor < 100 and 0 <= patch < 100):
        raise ValueError('Check Mac build number before publishing')
    return str(major * 10000 + minor * 100 + patch)


@contextmanager
def _checked_output(name):
    """Only promote the exact bytes that passed inspection."""
    OUT.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=OUT) as directory:
        path = Path(directory) / name
        yield path
        check_assets([path])
        path.replace(OUT / name)


def data_uri(path, mime):
    return 'data:' + mime + ';base64,' + b64encode(path.read_bytes()).decode('ascii')


def demo():
    OUT.mkdir(exist_ok=True)
    page = (WEB / 'index.html').read_text()
    styles = re.findall(r'<link rel="stylesheet" href="([\w.-]+\.css)', page)
    css = '\n'.join((WEB / name).read_text() for name in styles)
    css = css.replace('vendor/inter.woff2', data_uri(WEB/'vendor/inter.woff2','font/woff2'))
    favicon = data_uri(WEB/'icon.svg','image/svg+xml')
    logo = data_uri(WEB/'veoveo.svg','image/svg+xml')
    ink = data_uri(WEB/'veoveo-ink.svg','image/svg+xml')
    images = {path.stem:data_uri(path,'image/jpeg') for path in sorted((WEB/'demo').glob('*.jpg'))}
    page = re.sub('<link [^>]+>', '', page)
    page = page.replace('</head>', f'<link rel="icon" href="{favicon}"><style>{css}</style></head>')
    page = re.sub(r'<script src="vendor/hls\.light\.min\.js(?:\?v=[\w.-]+)?"></script>',
                  '<script>window.demoImages='+json.dumps(images)+';window.brandImage='+json.dumps(logo)+';window.inkBrandImage='+json.dumps(ink)+'</script>',page)
    page = re.sub(r'<script src="([^"]+)"></script>',lambda m:'<script>'+(WEB/m[1].split('?')[0]).read_text()+'</script>',page)
    licenses = '\n'.join((WEB/'vendor'/name).read_text() for name in ('lucide-LICENSE.txt','inter-LICENSE.txt'))
    page = page.replace('</html>', '<!--\n'+licenses.replace('--','—')+'\n-->\n</html>')
    with _checked_output('VeoVeo-Demo.html') as path:
        path.write_text(page)


def synology_template():
    """Single source of truth for Desktop and DSM. Supply IP and subnet in the offline wizard."""
    text = (ROOT/'compose.yaml').read_text()
    text = '# VeoVeo ' + VERSION + ' · Synology Container Manager\n' + text[text.index('x-runtime:'):]
    for key, value in (
        ('    TZ:', '    VEO_MIGRATE_COPY: "1"\n    VEO_SETUP_FOLDER_OWNER: "1"\n    TZ:'),
        ('${VEOVEO_BIND:-127.0.0.1}', '@HOST@'), ('${VEO_LAN_IP:-127.0.0.1}', '@HOST@'),
        ('${VEO_LAN_CIDR:-loopback}', '@LAN@'), ('${VEOVEO_PORT:-8099}', '@PORT@'),
        ('${VEOVEO_TZ:-Etc/UTC}', '@ZONE@'), ('- config:/config', '- ./config:/config'),
        ('\n  config:\n', '\n'), ('  discovery:\n', '  discovery:\n    network_mode: host\n'),
        ('      - ./config:/config', '      - /etc/localtime:/run/nas-localtime:ro\n      - ./config:/config'),
    ):
        if key not in text:
            raise ValueError('Check platform render for '+key)
        text = text.replace(key, value)
    return text


def wizard():
    page = (ROOT/'deploy/synology.html').read_text()
    return page.replace('/*COMPOSE*/""',json.dumps(synology_template())).replace('@@ICON@@', data_uri(WEB/'icon.svg','image/svg+xml'))


def runtime_files():
    for base in ('web','nvr'):
        for path in sorted((ROOT/base).rglob('*')):
            name = path.relative_to(ROOT).as_posix()
            if path.is_file() and (allowed_file(name) or name in BOOTSTRAP):
                yield name
    yield from ['.dockerignore', 'Dockerfile', 'deploy/mediamtx.yml', 'deploy/lan_proxy.py']


def installer(platform):
    common = list(runtime_files())
    if platform == 'Synology':
        files = common + ['docs/SYNOLOGY.md']
    elif platform in ('Mac','Windows'):
        files = common + ['compose.yaml', 'docs/DESKTOP.md']
        files += ['Start VeoVeo.command'] if platform == 'Mac' else ['Start VeoVeo.cmd']
    else:
        raise ValueError('Unknown platform')
    path = OUT/f'VeoVeo-{platform}-{VERSION}.zip'
    with _checked_output(path.name) as temp, ZipFile(temp, 'w') as archive:
        def add(name, data):
            entry = ZipInfo('VeoVeo/'+name)
            entry.create_system = 3
            entry.external_attr = (0o100755 if name.endswith('.command') else 0o100644) << 16
            archive.writestr(entry, data, compress_type=ZIP_DEFLATED)
        for name in sorted(files):
            source = ROOT/name
            if not source.is_file() or source.resolve() != source:
                raise ValueError('Expected regular project file '+name)
            data = source.read_bytes()
            if name.endswith('.command'):
                data = data.replace(b'\r\n',b'\n')
            if name.endswith(('.cmd','.ps1')):
                data = data.replace(b'\r\n',b'\n').replace(b'\n',b'\r\n')
            add('START-HERE.md' if name.startswith('docs/') else name, data)
        add('setup/README.txt', b'Keep this folder private. Read VeoVeo-Setup.txt once to create the administrator account.\n')
        if platform == 'Synology':
            add('MIGRATION.md', (ROOT/'docs/MIGRATION.md').read_bytes())
            add('Synology Setup.html', wizard().encode())
    return path


def package():
    OUT.mkdir(exist_ok=True)
    files = [installer(p) for p in ('Mac','Windows','Synology')]
    wizard_path = OUT/'VeoVeo-Synology-Setup.html'
    with _checked_output(wizard_path.name) as temp:
        temp.write_text(wizard())
    files += [wizard_path, OUT/'VeoVeo-Demo.html']
    for path in files:
        print(sha256(path.read_bytes()).hexdigest(), path.name)


if __name__ == '__main__':
    demo()
    package()
