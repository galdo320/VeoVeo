"""Create a relocatable, self-contained universal app. Run on the build Mac only."""
import argparse
import hashlib
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess as sp
import sys
import zipfile

MAC = Path(__file__).resolve().parents[1]
ROOT = MAC.parent
sys.path.insert(0, str(ROOT))
from tools import release

VERSION = release.VERSION
p = argparse.ArgumentParser()
p.add_argument('work', type=Path, help='Build workspace with downloads/ and build/')
p.add_argument('--reuse-libraries', action='store_true')
p.add_argument('--engine-only', action='store_true')
p.add_argument('--identity', default='-')
opt = p.parse_args()
work = opt.work.resolve()
build = work / 'build'
depot = work / 'downloads'
py = build / 'python/Python_Framework.pkg/Payload/Versions/3.13'
stdlib = py/'lib/python3.13'
app = build / 'product/VeoVeo.app'
contents = app / 'Contents'
bin_dir = contents / 'MacOS'
lib = contents / 'Frameworks'
res = contents / 'Resources'
service = res / 'Service'
licenses = res / 'Notices'
target = '12.0'
archs = ('arm64', 'x86_64')
modules = Path(os.environ.get('VEO_BUILD_MODULES') or build/'module-cache')
env = dict(os.environ, MACOSX_DEPLOYMENT_TARGET=target, CLANG_MODULE_CACHE_PATH=str(modules))
sdk = sp.check_output(['xcrun','--sdk','macosx','--show-sdk-path'],text=True).strip()


def run(*cmd):
    sp.run(cmd, env=env, check=True)


def sign(path):
    options = ['--timestamp=none'] if opt.identity == '-' else ['--timestamp', '--options', 'runtime']
    run('/usr/bin/codesign', '--force', '-s', opt.identity, *options, path)


def fat(dest, inputs):
    run('lipo', '-create', *inputs, '-output', dest)
    if set(sp.check_output(['lipo','-archs',dest], text=True).split()) != set(archs):
        raise ValueError('Missing architecture for ' + dest.name)
    dest.chmod(0o755)


def copy(source, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, dest)
    dest.chmod(0o644)


def deps(path):
    return set(re.findall(r'^\s+(\S+) \(compatibility version',
        sp.check_output(['otool','-arch','all','-L',path], text=True), re.M))


def vendor_prefix(data):
    # Only the signed, pinned PSF installer embeds this build path in
    # __FILE__ strings. Rebase the exact known prefix without moving data.
    # Unexpected paths must reach the privacy guard and fail validation.
    def rebase(m):
        if hashlib.sha256(m[0]).hexdigest() != '3c98d15d3cde46afea7336f0f6e2087dd30a24406c5032d11c3c79a75e855478':
            raise ValueError('Unrecognized Python build prefix')
        return b'./CPython-3.13.17'.ljust(len(m[0]), b'/')
    return re.sub(rb'/[U]sers/[^/]+/build_macos_installer-v3\.13\.17/', rebase, data)


def copy_python_module(src, dst):
    copy(src, dst)
    dst.write_bytes(vendor_prefix(dst.read_bytes()))


def relocate(path):
    # All shared objects are siblings. Do not fall back to a library on the user's Mac.
    path.chmod(0o755)
    flags = []
    if path.suffix == '.dylib':
        flags.extend(['-id', '@rpath/' + path.name])
    for link in sorted(deps(path)):
        name = Path(link).name
        if link.startswith(('/usr/lib/', '/System/Library/')) or name == path.name:
            continue
        if name == 'Python':
            name = 'libVeoPython.dylib'
        if not (lib/name).is_file():
            raise ValueError('Unbundled dependency ' + link)
        dest = '@rpath/' + name if path.parent == bin_dir else '@loader_path/' + name
        if dest != link:
            flags.extend(['-change', link, dest])
    if path.name in ('ffmpeg','ffprobe'):
        flags.extend(['-rpath','@loader_path','@executable_path/../Frameworks'])
    if path.name == 'libgcc_s.1.1.dylib':
        # Remove local debug records from the NumPy wheel before signing.
        run('strip','-S','-x',path)
    if flags:
        run('install_name_tool', *flags, path)
    sign(path)


def tree(source, dest, skip=()):
    for f in source.rglob('*'):
        rel = f.relative_to(source)
        if not f.is_file() or f.suffix != '.py' or any(part in skip for part in rel.parts):
            continue
        if f.name.startswith('test_') or f.is_symlink():
            continue
        copy(f, dest / rel)


def libraries():
    tree(stdlib, res/'Python', {'site-packages','idlelib','test','tests','turtledemo','venv','ensurepip',
                                 'tkinter','config-3.13-darwin','lib2to3','_pyrepl'})
    # Never ship the host's paths from the toolchain.
    cfg = res / 'Python/_sysconfigdata__darwin_darwin.py'
    cfg.write_text("build_time_vars = {'SOABI':'cpython-313-darwin','EXT_SUFFIX':'.cpython-313-darwin.so'}\n")
    copy_python_module(py/'Python', lib/'libVeoPython.dylib')
    for name in ('libcrypto.3.dylib','libssl.3.dylib'):
        copy(py/'lib'/name, lib/name)
    for item in sorted((stdlib/'lib-dynload').glob('*.so')):
        if item.stem.startswith(('_curses','_tkinter','_test','xx','_xx','_ctypes_test')):
            continue
        copy_python_module(item, lib/item.name)
    np = build / 'array-arm64/numpy'
    tree(np, res/'Python/numpy', {'tests','f2py','_pyinstaller','_core/include'})
    # The wheel's build machine directories are not runtime locations.
    config = res/'Python/numpy/__config__.py'
    config.write_text(re.sub(r'"/private/var/[f]olders/[^"]+"', '"<build>"', config.read_text()))
    for pattern in ('*.so', '*.dylib'):
        for item in sorted(np.rglob(pattern)):
            if '_tests.' in item.name:
                continue
            rel = item.relative_to(np)
            name = item.name if item.suffix == '.dylib' else (
                'ext.numpy.' + '.'.join((*rel.parts[:-1], item.name.split('.')[0])) + '.so')
            fat(lib/name, [build/('array-'+cpu)/'numpy'/rel for cpu in archs])
    copy(build/'cv2.so', lib/'cv2.so')
    media = build/'media/universal'
    for item in media.glob('*.dylib'):
        if re.fullmatch(r'lib[a-z]+\.\d+\.dylib',item.name):
            copy(item, lib/item.name)
    for name in ('ffmpeg','ffprobe'):
        copy(media/name, bin_dir/name)
    fat(bin_dir/'mediamtx', [build/('mtx-'+name)/'mediamtx' for name in ('arm64','amd64')])
    copy(build/'gemma/llama-mtmd-cli', bin_dir/'llama-mtmd-cli')
    for item in list(lib.iterdir()) + list(bin_dir.iterdir()):
        relocate(item)
    with zipfile.ZipFile(depot/'certifi-2026.11.20-py3-none-any.whl') as z:
        (res/'cacert.pem').write_bytes(z.read('certifi/cacert.pem'))
        (licenses/'certifi.txt').write_bytes(z.read(next(n for n in z.namelist() if n.endswith('/LICENSE'))))
    for filename, src in {
        'Python':stdlib/'LICENSE.txt', 'MediaMTX':build/'mtx-arm64/LICENSE',
        'OpenCV':build/'opencv-4.13.0/LICENSE', 'NumPy-OpenBLAS':np.parent/'numpy-2.2.6.dist-info/LICENSE.txt',
        'libjpeg':build/'opencv-4.13.0/3rdparty/libjpeg-turbo/README.ijg',
        'libjpeg-turbo':build/'opencv-4.13.0/3rdparty/libjpeg-turbo/LICENSE.md',
        'zlib':build/'opencv-4.13.0/3rdparty/zlib/LICENSE',
        'protobuf':build/'opencv-4.13.0/3rdparty/protobuf/LICENSE',
        'FFmpeg-LGPL':build/'media/ffmpeg-8.1.4/COPYING.LGPLv2.1', 'Opus':build/'media/opus-1.6.1/COPYING',
        'llama.cpp':build/'gemma/llama.cpp-b9430/LICENSE',
        'nlohmann-json':build/'gemma/llama.cpp-b9430/licenses/LICENSE-jsonhpp',
        'OpenSSL-3.5.9':depot/'openssl-3.5.9-license.txt'
    }.items():
        copy(src, licenses/(filename+'.txt'))


def engine():
    helper = bin_dir/'VeoVeoCore'
    run('xcrun', 'clang', '-arch', 'arm64','-arch','x86_64','-mmacosx-version-min='+target, '-O2',
        '-isysroot',sdk,'-I'+str(py/'include/python3.13'), MAC/'Sources/Core.c', '-L'+str(lib), '-lVeoPython',
        '-Wl,-rpath,@executable_path/../Frameworks','-o',helper)
    sign(helper)
    if service.exists():
        shutil.rmtree(service)
    tree(MAC/'Service', service)
    tree(ROOT/'nvr', service/'nvr')
    copy(MAC/'Service/relay.yml', service/'relay.yml')
    for i in range(4):
        copy(build/'fixtures'/f'{i}.mp4', res/'Trial'/f'{i}.mp4')
    for asset in (ROOT/'web').rglob('*'):
        if asset.is_file() and not asset.is_symlink() and asset.suffix in (
                '.js','.html','.css','.woff2','.png','.jpg','.svg','.webmanifest','.txt'):
            copy(asset, service/asset.relative_to(ROOT))
    for cpu in archs:
        run('/usr/bin/arch','-'+cpu, helper, '--check')


def frontend():
    info = dict(CFBundleDevelopmentRegion='en', CFBundleExecutable='VeoVeo', CFBundleName='VeoVeo',
        CFBundleIdentifier='com.veoveo.recorder.mac', CFBundleLocalizations=['en','es'],
        CFBundleIconFile='VeoVeo.icns', CFBundleInfoDictionaryVersion='6.0', CFBundlePackageType='APPL',
        CFBundleShortVersionString=VERSION, CFBundleVersion=release.mac_build(), LSMinimumSystemVersion=target,
        NSAppTransportSecurity={'NSAllowsLocalNetworking':True}, NSHighResolutionCapable=True,
        NSLocalNetworkUsageDescription='VeoVeo connects to cameras and recorders on your local network.',
        NSBonjourServices=['_veoveo._tcp'],
        NSPrincipalClass='NSApplication', LSApplicationCategoryType='public.app-category.utilities')
    (contents/'Info.plist').write_bytes(plistlib.dumps(info))
    for item in (MAC/'Resources').rglob('*'):
        if item.is_file() and not item.name.startswith('.'):
            copy(item, res/item.relative_to(MAC/'Resources'))
    release.OUT = res
    release.demo()
    for item in ('Wordmark','Photopatio'):
        copy(ROOT/'web'/('veoveo.svg' if item=='Wordmark' else 'demo/patio.jpg'),
             res/(item+('.svg' if item=='Wordmark' else '.jpg')))
    binaries = []
    for cpu in archs:
        exe = build/('client-'+cpu)
        run('xcrun','swiftc','-O','-whole-module-optimization','-parse-as-library','-module-name','VeoVeo',
            '-sdk',sdk,'-target',cpu+'-apple-macos'+target,'-module-cache-path',modules,
            '-file-prefix-map',str(ROOT)+'=.',*sorted((MAC/'Sources').glob('*.swift')),'-o',exe)
        binaries.append(exe)
    fat(bin_dir/'VeoVeo', binaries)
    sign(app)
    run('codesign','--verify','--strict','--deep',app)


if not opt.reuse_libraries and app.exists():
    if app.is_symlink() or app.resolve().parent != build/'product':
        sys.exit('Unexpected output directory')
    shutil.rmtree(app)
for folder in (bin_dir, lib, res, licenses):
    folder.mkdir(parents=True, exist_ok=True)
if not opt.reuse_libraries:
    libraries()
engine()
if not opt.engine_only:
    frontend()
print('Ready',app)
