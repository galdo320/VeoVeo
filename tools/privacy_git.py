"""Local VeoVeo Git gates. Read Git objects directly, never working copies."""
from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

OID = re.compile(rb'(?:[0-9a-f]{40}|[0-9a-f]{64})')
IDENTITY = re.compile(
    rb'([^<>\n]+) <(?:\d+\+)?([a-zA-Z0-9][a-zA-Z0-9-]{0,38})@users\.noreply\.github\.com> \d+ [+-]\d{4}'
)
ATTRIBUTION = re.compile(
    rb'(?im)^[ \t]*(?:co-authored-by|signed-off-by|reported-by|reviewed-by|tested-by|acked-by):[ \t]*(.+)$'
)
GIT = ['git', '--no-replace-objects']
GIT_ENV = dict(os.environ, GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0')
MAX_SOURCE = 16 * 1024 * 1024


class Blocked(ValueError):
    """Only fixed diagnostics can reach local or public job logs."""


def _git(*args):
    result = subprocess.run([*GIT, *args], cwd=ROOT, env=GIT_ENV, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if result.returncode:
        raise Blocked('Cannot verify Git data. Use a complete checkout and retry.')
    return result.stdout


def _identity(raw, field):
    if field == b'committer' and re.fullmatch(rb'GitHub <noreply@github\.com> \d+ [+-]\d{4}', raw):
        return
    match = IDENTITY.fullmatch(raw)
    if match:
        name, login = match.groups()
        if name.lower() == login.lower() or (name, login) == (b'VeoVeo', b'galdo320'):
            return
    raise Blocked('Use your public GitHub login and GitHub noreply address for Git metadata.')


def _inspect(label, data, *, path=None):
    from tools import privacy_guard as guard
    try:
        if path is not None:
            guard.inspect_text('Git filename', path)
            guard.inspect_source(path.decode('utf-8'), data)
        else:
            guard.inspect_text(label, data)
    except ValueError as error:
        # Finding contains only a fixed rule name. Other exceptions may
        # contain the offending text and must never reach a job log.
        if type(error) is getattr(guard, 'Finding', None):
            digest = sha256(data).hexdigest()[:12]
            raise Blocked(f'Privacy check failed for {label} ({error}, SHA-256 {digest}).') from None
        raise Blocked('Privacy check failed for ' + label + '.') from None


@contextmanager
def _objects():
    # Stream one bounded object at a time. Raw parent IDs include side branches,
    # even if Git would hide a parent due to a shallow checkout or grafts.
    with subprocess.Popen([*GIT, 'cat-file', '--batch'], cwd=ROOT, env=GIT_ENV,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as proc:
        def read(oid):
            if not OID.fullmatch(oid):
                raise Blocked('Invalid Git object ID.')
            proc.stdin.write(oid + b'\n')
            proc.stdin.flush()
            fields = proc.stdout.readline().split()
            if len(fields) != 3 or fields[0] != oid:
                raise Blocked('Missing Git object. Fetch the complete history.')
            size = int(fields[2])
            if not 0 <= size <= MAX_SOURCE:
                raise Blocked('Git object exceeds the source review limit.')
            body = proc.stdout.read(size)
            if len(body) != size or proc.stdout.read(1) != b'\n':
                raise Blocked('Incomplete Git object.')
            return fields[1], body
        try:
            yield read
        finally:
            proc.stdin.close()
        if proc.wait() != 0:
            raise Blocked('Cannot finish Git object review.')


def _files(records, read, seen):
    for row in records.rstrip(b'\0').split(b'\0') if records else ():
        info, path = row.split(b'\t', 1)
        mode, second, third = info.split()
        if mode not in (b'100644', b'100755') or not path:
            raise Blocked('Only regular source files may be published.')
        if second == b'blob':  # ls-tree
            oid = third
        elif third == b'0':  # ls-files --stage
            oid = second
        else:
            raise Blocked('Unresolved index or unsupported Git object.')
        # One blob may have two paths with very different privacy implications.
        if (path, oid) not in seen:
            kind, data = read(oid)
            if kind != b'blob':
                raise Blocked('Expected a source file.')
            _inspect('Git source or filename', data, path=path)
            seen.add((path, oid))


def staged():
    for field in (b'author', b'committer'):
        _identity(_git('var', 'GIT_' + field.decode().upper() + '_IDENT').rstrip(b'\n'), field)
    with _objects() as read:
        _files(_git('ls-files', '--stage', '-z'), read, set())


def _walk(tips):
    checked, files = set(), set()
    with _objects() as read:
        while tips:
            oid = tips.pop()
            if oid in checked:
                continue
            kind, body = read(oid)
            if kind not in (b'commit', b'tag'):
                raise Blocked('Only branches and tags resolving to commits are allowed.')
            headers, separator, message = body.partition(b'\n\n')
            if not separator:
                raise Blocked('Incomplete Git metadata.')
            fields = {}
            for header in headers.split(b'\n'):
                key, _, value = header.partition(b' ')
                fields.setdefault(key, []).append(value)
            for key in ((b'tagger',) if kind == b'tag' else (b'author', b'committer')):
                if len(fields.get(key, [])) != 1:
                    raise Blocked('Incomplete Git identity.')
                _identity(fields[key][0], key)
            _inspect('Git metadata', headers)
            _inspect('Git message', message)
            # A public noreply email does not protect a name in the trailer.
            for trailer in ATTRIBUTION.findall(message):
                _identity(trailer.strip() + b' 0 +0000', b'author')
            if kind == b'tag':
                if len(fields.get(b'object', [])) != 1:
                    raise Blocked('Missing annotated tag target.')
                tips.append(fields[b'object'][0])
            else:
                trees = fields.get(b'tree', [])
                if len(trees) != 1 or not OID.fullmatch(trees[0]):
                    raise Blocked('Invalid commit tree.')
                _files(_git('ls-tree', '-rz', '--full-tree', trees[0].decode()), read, files)
                tips.extend(fields.get(b'parent', []))
            checked.add(oid)


def check_history(ref='HEAD'):
    """Verify the entire reachable graph of the requested release ref."""
    _inspect('release ref', ref.encode())
    _walk([_git('rev-parse', '--verify', '--end-of-options', ref).strip()])


def history():
    # A detached CI checkout peels annotated tags to their target commits.
    # Check the original tag object as well as the exact checkout being built.
    tips = [_git('rev-parse', '--verify', 'HEAD').strip()]
    if os.environ.get('GITHUB_ACTIONS') == 'true' and os.environ.get('GITHUB_EVENT_NAME') == 'push':
        ref = os.environ['GITHUB_REF']
        _inspect('public ref name', ref.encode())
        if ref.startswith('refs/tags/'):
            tips.append(_git('rev-parse', '--verify', '--end-of-options', ref).strip())
    _walk(tips)


def push():
    tips = []
    for line in sys.stdin.buffer:
        fields = line.rstrip(b'\n').split(b' ')
        if len(fields) != 4 or not OID.fullmatch(fields[1]) or not OID.fullmatch(fields[3]):
            raise Blocked('Malformed push description.')
        local, oid, remote, _ = fields
        if local == b'(delete)' and not oid.strip(b'0'):
            continue
        if not remote.startswith((b'refs/heads/', b'refs/tags/')):
            raise Blocked('Only branches and tags may be pushed.')
        _inspect('public ref name', remote)
        tips.append(oid)
    if tips:
        _walk(tips)


def install():
    """Keep launchers active even after switching to an older checkout."""
    common = Path(os.fsdecode(_git('rev-parse', '--path-format=absolute', '--git-common-dir').strip()))
    hooks = Path(os.fsdecode(_git('rev-parse', '--path-format=absolute', '--git-path', 'hooks').strip()))
    if hooks != common / 'hooks' or hooks.is_symlink():
        raise Blocked('Custom hooks path detected. Integrate the two privacy hooks manually.')
    staged()
    plan = {}
    for name in ('pre-commit', 'pre-push'):
        target = hooks / name
        data = (ROOT / '.githooks' / name).read_bytes()
        if target.is_symlink() or (target.exists() and target.read_bytes() != data):
            raise Blocked('Existing Git hook would be overwritten. Integrate the two privacy hooks manually.')
        plan[target] = data
    hooks.mkdir(exist_ok=True)
    for target, data in plan.items():
        if not target.exists():
            with target.open('xb') as out:
                out.write(data)
        target.chmod(0o755)
        if target.read_bytes() != data or not os.access(target, os.X_OK):
            raise Blocked('Git hook installation failed.')
    _git('config', '--local', 'user.useConfigOnly', 'true')
    if _git('config', '--bool', '--get', 'user.useConfigOnly').strip() != b'true':
        raise Blocked('Could not enforce explicit Git identity.')
    print('VeoVeo privacy checks installed for commits and pushes.')


def main():
    try:
        if len(sys.argv) != 2 or sys.argv[1] not in ('staged', 'push', 'history', 'install'):
            raise Blocked('Usage: privacy_git.py staged|push|history|install')
        {'staged': staged, 'push': push, 'history': history, 'install': install}[sys.argv[1]]()
        return 0
    except Blocked as failure:
        print('VeoVeo stopped:', failure, file=sys.stderr)
    except Exception:
        print('VeoVeo stopped: privacy review incomplete.', file=sys.stderr)
    return 1


if __name__ == '__main__':
    sys.exit(main())
