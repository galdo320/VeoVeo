"""Read release payloads as data only. Never unpack a path or follow an archive link."""
import base64
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
import stat
import struct
from tempfile import TemporaryFile
import tarfile
from urllib.parse import unquote_to_bytes
import zipfile
import zlib

MIB = 1024 * 1024
MAX_FILE = 128 * MIB
MAX_CONTAINER = 1536 * MIB
MAX_TOTAL = 4096 * MIB
MAX_ENTRIES = 25000
MAX_DEPTH = 8

# Audited external payloads in the 0.8.12–0.8.14 SPKs. These are raw layer
# SHA-256 values, not filenames supplied by Docker. No app layer is pinned.
# Re-audit changed upstream bytes before updating either set of pins.
_VENDOR_LAYERS = {
    '606229031e76a82c486df00d2565c45a89bb848a4df0fb315d9c4c47b3682530',
    '72848163ac6321aa287995de02fb1e92c4e0ebe0e614914a12032aee5cd7788c',
    '1883e6af60b2a609c53a242bb4a3f8e9ebe1712093e5f204824b6b7b2c506fba',
    '084d83421e337facb6bb8c3089fbf43b92b89646a7ce31a2ee98f3193c89b739',
    '45038dce198a4e9fe1c2e0bfe3c92966600ef38a4ecff585fbb29b3d9732a0ff',
    '62cb4d44ddd7866496aaf8899f55de22a31590f85aee82249a42984ff22666d7',
    '1c14dcd4e11d164cf80012b8f937f8e32f38d1df761997802578886cb6d9d843',
}
# Entire upstream subtree, sorted UTF-8 paths + NUL + 32-byte member hashes.
# Its top-level manifests and all outer metadata are still inspected.
_VENDOR_SOURCES = '15c0f77f6311571108b04d60697fc9c2689165d4b95fe450e7f2a4a703cf2577'
_LAYER = re.compile(r'(?:[a-f0-9]{64}/layer\.tar|blobs/sha256/[a-f0-9]{64})')
_DATA = re.compile(rb'data:([\w.+/-]*)(?:;[\w.-]+=[\w.-]+)*(;base64)?,', re.I)
_PAYLOAD = re.compile(rb"""[^"'()\s<>]*""")
_BASE64 = re.compile(rb"""[^"'()<>]*""")
_MEDIA = {b'image/png': 'png', b'image/jpeg': 'jpg', b'image/svg+xml': 'svg',
          b'font/woff2': 'woff2', b'text/html': 'html', b'text/plain': 'txt'}
_UNSUPPORTED = ('.xz', '.bz2', '.zst', '.7z', '.rar', '.dmg', '.iso', '.deb', '.rpm')
_MAGIC = (b'\xfd7zXZ\x00', b'BZh', b'(\xb5/\xfd', b'7z\xbc\xaf\x27\x1c', b'Rar!')


class _Blocked(ValueError):
    pass


class _PolicyError(Exception):
    """Distinguish errors raised by the caller from archive parse errors."""


def _require(ok):
    if not ok:
        raise _Blocked('Unsafe, unsupported or oversized release payload.')


def _digest(stream):
    digest = sha256()
    while chunk := stream.read(MIB):
        digest.update(chunk)
    return digest.digest()


def _member(raw, seen):
    name = raw.removeprefix('./').removesuffix('/')
    _require(name and name != '@metadata' and len(name) <= 1024 and not re.search(r'[!\\:\x00-\x1f]', name)
             and not {'', '.', '..'}.intersection(name.split('/')) and name not in seen)
    seen.add(name)
    return name


class _StrictTarInfo(tarfile.TarInfo):
    @classmethod
    def frombuf(cls, *args):
        # tarfile normally treats an invalid header following a valid member
        # as the end of the archive. A privacy check must not silently stop.
        try:
            info = super().frombuf(*args)
        except tarfile.EOFHeaderError:
            raise
        except tarfile.HeaderError:
            raise _Blocked('Incomplete TAR metadata.') from None
        _require(0 <= info.size <= MAX_CONTAINER)
        if not info.isfile() and not info.isdir():
            _require(info.type in (tarfile.XHDTYPE, tarfile.XGLTYPE) and info.size <= MIB)
        return info


class _Scanner:
    def __init__(self, inspect):
        self.callback = inspect
        self.remaining = MAX_TOTAL
        self.entries = MAX_ENTRIES

    def inspect(self, name, data):
        try:
            self.callback(name, data)
        except ValueError as error:
            raise _PolicyError(error) from None

    def metadata(self, name, *fields):
        raw = b'\n'.join(v if isinstance(v, bytes) else v.encode('utf-8') for v in fields)
        self.inspect(name + '!@metadata', raw)

    def visit(self, name, stream, size, depth=0):
        self.entries -= 1
        self.remaining -= size
        _require(self.entries >= 0 and self.remaining >= 0 and depth <= MAX_DEPTH
                 and 0 <= size <= MAX_CONTAINER)
        head = stream.read(512)
        stream.seek(0)
        lower = name.lower()
        if lower.endswith(('.spk', '.tar')) or head[257:262] == b'ustar':
            self.tar(name, stream, depth)
        elif lower.endswith(('.gz', '.tgz')) or head.startswith(b'\x1f\x8b'):
            self.gzip(name, stream, depth)
        elif lower.endswith(('.zip', '.whl')) or head.startswith((b'PK\x03\x04', b'PK\x05\x06')):
            _require(size <= MAX_FILE)  # zipfile reads the complete central directory into RAM.
            self.zip(name, stream, depth)
        else:
            _require(size <= MAX_FILE and not lower.endswith(_UNSUPPORTED) and not head.startswith(_MAGIC))
            data = stream.read(size)
            _require(len(data) == size)
            self.inspect(name, data)
            if lower.endswith(('.html', '.htm', '.svg', '.css', '.js', '.md')):
                for i, match in enumerate(_DATA.finditer(data), 1):
                    pattern = _BASE64 if match[2] else _PAYLOAD
                    payload = pattern.match(data, match.end())[0]
                    decoded = unquote_to_bytes(payload)
                    if match[2]:
                        decoded = base64.b64decode(b''.join(decoded.split()), validate=True)
                    suffix = _MEDIA.get(match[1].lower(), 'bin')
                    self.visit(f'{name}!embedded-{i}.{suffix}', BytesIO(decoded), len(decoded), depth+1)

    def tar(self, name, stream, depth):
        seen, upstream = set(), {}
        sources = re.fullmatch(r'VeoVeo-Synology-Sources-\d+\.\d+\.\d+\.tar', name)
        image = name.endswith('.spk!package.tgz!image.tar.gz')
        with tarfile.open(fileobj=stream, mode='r:', tarinfo=_StrictTarInfo) as archive:
            last_end = 0
            for item in archive:
                local = _member(item.name, seen)
                _require(len(seen) <= MAX_ENTRIES and (item.isreg() or item.isdir()) and not item.sparse)
                # Compute the next header from a verified member. Some tarfile
                # versions consume a bad header and silently end iteration.
                data_end = item.offset_data + item.size
                padding = -data_end % tarfile.BLOCKSIZE
                last_end = data_end + padding
                if padding:
                    stream.seek(data_end)
                    _require(stream.read(padding) == bytes(padding))
                self.metadata(name, local, item.uname, item.gname, item.linkname, str(item.pax_headers))
                if item.isdir():
                    _require(not item.size)
                    continue
                with archive.extractfile(item) as child:
                    if sources and local.startswith(('Sources/debsrc/', 'Sources/thirdparty/')):
                        upstream[local] = _digest(child)
                        continue
                    if image and _LAYER.fullmatch(local):
                        if _digest(child).hex() in _VENDOR_LAYERS:
                            continue
                        child.seek(0)
                    self.visit(name + '!' + local, child, item.size, depth+1)
            # Require both zero blocks at the exact boundary, then only zeros.
            stream.seek(last_end)
            _require(stream.read(1024) == bytes(1024))
            while tail := stream.read(MIB):
                _require(not tail.strip(b'\x00'))
        if sources:
            digest = sha256()
            for filename in sorted(upstream):
                digest.update(filename.encode() + b'\0' + upstream[filename])
            if digest.hexdigest() != _VENDOR_SOURCES:
                raise _Blocked('Upstream source bundle needs independent review.')

    def zip(self, name, stream, depth):
        seen = set()
        with zipfile.ZipFile(stream) as archive:
            _require(len(archive.filelist) <= MAX_ENTRIES)
            stream.seek(-22 - len(archive.comment), 2)
            _require(stream.read(4) == b'PK\x05\x06')
            self.metadata(name, archive.comment)
            end = 0
            for member in archive.infolist():
                local = _member(member.orig_filename, seen)
                mode = stat.S_IFMT(member.external_attr >> 16)
                # No encryption, data descriptors or uncommon codecs.
                _require(mode in (0, stat.S_IFDIR, stat.S_IFREG) and not member.flag_bits & (0x01 | 0x08)
                         and member.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                         and member.file_size <= min(MAX_FILE, self.remaining))
                # The local extra field may differ from the central directory.
                # VeoVeo emits ordinary ZIPs with contiguous, sized entries.
                _require(member.header_offset == end)
                stream.seek(end + 26)
                n, extra = struct.unpack('<HH', stream.read(4))
                stream.seek(n, 1)
                self.metadata(name, local, member.comment, member.extra, stream.read(extra))
                end = stream.tell() + member.compress_size
                if member.is_dir():
                    _require(not member.file_size and not member.compress_size)
                    continue
                payload = archive.read(member)
                _require(len(payload) == member.file_size)
                self.visit(name + '!' + local, BytesIO(payload), len(payload), depth+1)
            _require(end == archive.start_dir)

    def gzip(self, name, stream, depth):
        # Check gzip name, comment and extra fields before decompression.
        header = stream.read(65536)
        _require(header.startswith(b'\x1f\x8b\x08') and not header[3] & 0xe0)
        end = 10
        if header[3] & 4:
            end += 2 + int.from_bytes(header[10:12], 'little')
        for flag in (8, 16):
            if header[3] & flag:
                end = header.index(0, end) + 1
        _require(end <= len(header))
        self.metadata(name, header[10:end])
        stream.seek(0)
        inflater = zlib.decompressobj(31)
        # Bound RAM even for the ~700 MiB Docker stream. One gzip member
        # only, with a valid checksum and no uninspected trailer.
        with TemporaryFile() as unpacked:
            while chunk := stream.read(MIB):
                while chunk:
                    _require(not inflater.eof)
                    unpacked.write(inflater.decompress(chunk, MIB))
                    _require(unpacked.tell() <= min(MAX_CONTAINER, self.remaining))
                    chunk = inflater.unconsumed_tail
            _require(inflater.eof and not inflater.unused_data)
            size = unpacked.tell()
            unpacked.seek(0)
            if name.lower().endswith(('.tar.gz', '.tgz')):
                self.remaining -= size
                _require(depth < MAX_DEPTH)
                self.tar(name, unpacked, depth+1)
            else:
                self.visit(name + '!unpacked', unpacked, size, depth+1)


def _scan(name, stream, size, inspect):
    try:
        scanner = _Scanner(inspect)
        scanner.metadata(name, name)
        scanner.visit(name, stream, size)
    except _PolicyError as alert:
        raise alert.args[0] from None
    except _Blocked:
        raise
    except Exception:
        raise ValueError('Could not fully inspect the release payload.') from None


def scan_archive(name, data, inspect):
    """Inspect an in-memory release file without using its name as a local path."""
    _scan(name, BytesIO(data), len(data), inspect)


def scan_path(path, inspect):
    """Read an ordinary file or a large release archive directly from disk."""
    path = Path(path)
    try:
        _require(stat.S_ISREG(path.lstat().st_mode))
        with path.open('rb') as stream:
            _scan(path.name, stream, path.stat().st_size, inspect)
    except OSError:
        raise ValueError('Could not open the release payload.') from None
