"""Build the three public assets for a signed VeoVeo application update."""
import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import zipfile


ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ''):
    sys.path.insert(0, str(ROOT))

from nvr import release_feed as feed
from tools.privacy_guard import check_assets


def _package(root, version):
    manifest = {'version': version, 'runtime': feed.RUNTIME, 'format': 1}
    files = {'manifest.json': json.dumps(manifest, sort_keys=True).encode()}
    for pattern in ('nvr/*.py', 'web/*', 'web/vendor/*', 'web/demo/*'):
        for path in sorted(root.glob(pattern)):
            name = path.relative_to(root).as_posix()
            if path.is_file() and feed.allowed_file(name):
                if path.resolve() != path:
                    raise ValueError('Refusing a symlink in ' + name)
                files[name] = path.read_bytes()
    missing = feed.REQUIRED_FILES - files.keys()
    if missing:
        raise ValueError('Missing application files — ' + ', '.join(sorted(missing)))
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        for name, data in files.items():
            # Fixed timestamps allow maintainers to compare two local builds.
            archive.writestr(zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED)
    return buffer.getvalue()


def build(key, output, *, root=ROOT, passphrase=None):
    """Package, sign and verify locally. Never publish or copy the private key."""
    root = Path(root).resolve()
    output = Path(output).resolve()
    key = Path(key).resolve(strict=True)
    if not key.is_file() or key.is_relative_to(root) or key.is_relative_to(output):
        raise ValueError('Keep the signing key outside the repository and the release folder.')
    version = feed.api_version((root / 'nvr/api.py').read_bytes())
    names = feed.asset_names(version)
    package = _package(root, version)
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as directory:
        workspace = Path(directory)
        feed.unpack(package, version, workspace / 'check')
        bundle = workspace / names[0]
        bundle.write_bytes(package)
        check_assets([bundle])
        # Optional input from the maintainer's local keychain stays off the command line.
        options = ['-passin', 'stdin'] if passphrase is not None else []
        kwargs = {'input': passphrase + b'\n'} if passphrase is not None else {}
        public = subprocess.check_output(['openssl', 'rsa', *options, '-in', str(key), '-pubout'],
                                         stderr=subprocess.PIPE, **kwargs)
        signature = subprocess.check_output(['openssl', 'dgst', '-sha256', *options, '-sign', str(key), str(bundle)],
                                            stderr=subprocess.PIPE, **kwargs)
        feed._verify(package, signature, public, workspace)
        (workspace / names[1]).write_bytes(signature)
        (workspace / names[2]).write_bytes(public)
        check_assets(workspace / name for name in names)
        for name in names:
            (workspace / name).replace(output / name)
    return version, hashlib.sha256(public).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--key', type=Path, required=True, help='External RSA private key in PEM format')
    parser.add_argument('--output', type=Path, default=ROOT / 'outputs', help='Release asset directory')
    args = parser.parse_args()
    try:
        version, fingerprint = build(args.key, args.output)
    except (feed.FeedError, ValueError, OSError, subprocess.CalledProcessError):
        parser.error('Build, privacy or signature check failed. No release produced.')
    print(f'GitHub release tag    v{version}')
    print(f'Key fingerprint       {fingerprint}')
    for name in feed.asset_names(version):
        print(name)


if __name__ == '__main__':
    main()
