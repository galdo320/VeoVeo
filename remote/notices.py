"""Collect redistribution notices for the exact modules in the built helper."""
import json
from pathlib import Path
import re
import subprocess
import sys


def go(*args):
    return subprocess.check_output(['go', *args], text=True).strip()


def notices(name, path, source):
    names = {'license', 'licence', 'notice', 'copying', 'copyright', 'patents'}
    files = sorted(f for f in path.iterdir() if f.is_file() and f.stem.lower() in names)
    if not files:
        raise SystemExit('Review missing redistribution notices for ' + name)
    yield from ['\n' + '=' * 76, name, source, '']
    for f in files:
        yield from [f.name, '', f.read_text(encoding='utf-8').rstrip() + '\n']


def generate(binary, expected):
    info = json.loads(go('version', '-m', '-json', binary))
    runtime = info['GoVersion']
    module = next(d for d in info['Deps'] if d['Path'] == 'tailscale.com')
    if not re.fullmatch(r'v[0-9]+[.][0-9]+[.][0-9]+', module['Version']):
        raise SystemExit('The remote component requires a stable Tailscale version.')
    if expected and module['Version'] != 'v' + expected:
        raise SystemExit('The linked Tailscale module differs from TSNET_VERSION.')
    yield 'VeoVeo | Optional Tailscale node | linux/amd64 | ' + module['Version']
    yield 'Third-party license notices for the distributed executable.'
    yield 'Component source: https://github.com/galdo320/VeoVeo/tree/v0.8.19/remote'
    yield 'This application uses the Tailscale Go library. Tailscale is a trademark of Tailscale Inc.'
    yield from notices('Go ' + runtime.removeprefix('go'), Path(go('env', 'GOROOT')),
                       'https://go.dev/dl/' + runtime + '.src.tar.gz')
    cache = Path(go('env', 'GOMODCACHE'))
    for dep in info['Deps']:
        if 'Replace' in dep or not dep.get('Sum'):
            raise SystemExit('Cannot verify linked dependency ' + dep['Path'])
        path, version = dep['Path'], dep['Version']
        # Go module caches and proxies escape uppercase characters as !lowercase.
        escaped = re.sub('[A-Z]', lambda m: '!' + m[0].lower(), path + '@' + version)
        name, tag = escaped.rsplit('@', 1)
        yield from notices(path + ' ' + version, cache / escaped,
                           f'https://proxy.golang.org/{name}/@v/{tag}.zip')


if __name__ == '__main__':
    output = '\n'.join(generate(sys.argv[1], sys.argv[3]))
    with Path(sys.argv[2]).open('x', encoding='utf-8') as dest:
        dest.write(output)
