"""Generate notices from the statically linked verifier and its Go module cache."""
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'remote'))
from notices import go, notices


def collect(binary):
    info = json.loads(go('version', '-m', '-json', binary))
    runtime = info['GoVersion']
    yield 'VeoVeo | Offline update verifier | linux/amd64'
    yield 'Third-party license notices for the distributed executable.'
    yield 'https://github.com/galdo320/VeoVeo/tree/v0.8.20/tsverify'
    yield from notices('Go ' + runtime.removeprefix('go'), Path(go('env', 'GOROOT')),
                       'https://go.dev/dl/' + runtime + '.src.tar.gz')
    cache = Path(go('env', 'GOMODCACHE'))
    for dep in info['Deps']:
        if 'Replace' in dep or not dep.get('Sum'):
            raise SystemExit('Cannot verify linked dependency ' + dep['Path'])
        path, version = dep['Path'], dep['Version']
        escaped = re.sub('[A-Z]', lambda m: '!' + m[0].lower(), path + '@' + version)
        name, tag = escaped.rsplit('@', 1)
        yield from notices(path + ' ' + version, cache / escaped,
                           f'https://proxy.golang.org/{name}/@v/{tag}.zip')


if __name__ == '__main__':
    output = '\n'.join(collect(sys.argv[1]))
    with Path(sys.argv[2]).open('x', encoding='utf-8') as dest:
        dest.write(output)
