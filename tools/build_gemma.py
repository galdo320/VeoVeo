"""Build VeoVeo's offline Linux x86-64 Gemma helper in a temporary directory.

Use Python 3.12+, ziglang==0.14.1, cmake==3.31.6 and ninja==1.11.1.4.
Place the release tarball from SOURCE in a private build directory and run
`python tools/build_gemma.py path/to/llama-b9430.tar.gz path/to/output`.
The tool never downloads, publishes or bundles any model or footage.
"""
import argparse
import gzip
import hashlib
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile


SOURCE = 'https://codeload.github.com/ggml-org/llama.cpp/tar.gz/refs/tags/b9430'
SOURCE_DIGEST = 'c75e157ca636a093d3675f6b0ddcdacfa519aa8fc0583f482877e62265fabf39'
RUNTIME = 'VeoVeo-GemmaRuntime-0.9.12-linux-amd64.gz'
NOTICES = 'VeoVeo-GemmaRuntime-Notices.txt'


def notices(source, zig):
    parts = [
        'VeoVeo optional local image captioning runtime, Linux x86-64 (SSE4.2)',
        'llama.cpp b9430, ggml and mtmd\n' + SOURCE,
        'YaRN (MIT)\nCopyright (c) 2023 Jeffrey Quesnelle and Bowen Peng.',
        (source / 'LICENSE').read_text(),
        'nlohmann/json', (source / 'licenses/LICENSE-jsonhpp').read_text(),
        'cpp-httplib', (source / 'vendor/cpp-httplib/LICENSE').read_text(),
        'stb_image', (source / 'vendor/stb/stb_image.h').read_text().split(
            'ALTERNATIVE A - MIT License')[-1].split('------')[0],
        'miniaudio', (source / 'vendor/miniaudio/miniaudio.h').read_text().split(
            'ALTERNATIVE 2 - MIT No Attribution')[-1].split('*/')[0],
        'sheredom/subprocess.h', (source / 'vendor/sheredom/subprocess.h').read_text().split('/*')[2].split('*/')[0],
        'Zig 0.14.1', (zig / 'LICENSE').read_text(),
        'musl', (zig / 'lib/libc/musl/COPYRIGHT').read_text(),
    ]
    for lib in ('libcxx', 'libcxxabi', 'libunwind'):
        parts.extend([lib, (zig / 'lib' / lib / 'LICENSE.TXT').read_text()])
    return '\n\n'.join(item.strip() for item in parts) + '\n'


def build(archive, output):
    import ziglang

    zig = Path(ziglang.__file__).resolve().parent
    if subprocess.check_output([zig / 'zig', 'version'], text=True).strip() != '0.14.1':
        raise SystemExit('Zig 0.14.1 required')
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        work = Path(tmp).resolve()
        with archive.open('rb') as f:
            if hashlib.file_digest(f, 'sha256').hexdigest() != SOURCE_DIGEST:
                raise SystemExit('Unexpected llama.cpp release archive')
            f.seek(0)
            with tarfile.open(fileobj=f, mode='r:gz') as source:
                source.extractall(work, filter='data')
        env = dict(os.environ, PATH=str(zig)+os.pathsep+os.environ['PATH'],
                   SOURCE_DATE_EPOCH='1720000000', ZIG_GLOBAL_CACHE_DIR=str(work / 'zig-cache'),
                   ZIG_LOCAL_CACHE_DIR=str(work / 'zig-local'), GIT_CEILING_DIRECTORIES=str(work))
        for name in ('ar', 'ranlib'):
            wrapper = work / name
            wrapper.write_text(f'#!/bin/sh\nexec zig {name} "$@"\n')
            wrapper.chmod(0o700)
        # Target the pre-AVX feature set explicitly, independent of build host.
        flags = '-O2 -g0 -DNDEBUG -ffile-prefix-map=' + str(work) + '=.'
        compiler = ';-target;x86_64-linux-musl;-mcpu=nehalem'
        disabled = ('GGML_AVX GGML_AVX2 GGML_FMA GGML_F16C GGML_BMI2 GGML_NATIVE '
                    'BUILD_SHARED_LIBS GGML_OPENMP GGML_BLAS GGML_RPC GGML_LLAMAFILE '
                    'GGML_CPU_REPACK GGML_CCACHE LLAMA_OPENSSL LLAMA_BUILD_TESTS '
                    'LLAMA_BUILD_EXAMPLES LLAMA_BUILD_SERVER LLAMA_BUILD_APP LLAMA_BUILD_UI')
        subprocess.run([
            'cmake', '-S', 'llama.cpp-b9430', '-B', 'build', '-G', 'Ninja',
            '-DCMAKE_SYSTEM_NAME=Linux', '-DCMAKE_SYSTEM_PROCESSOR=x86_64',
            '-DCMAKE_C_COMPILER=zig;cc' + compiler, '-DCMAKE_CXX_COMPILER=zig;c++' + compiler,
            '-DCMAKE_AR=' + str(work / 'ar'), '-DCMAKE_RANLIB=' + str(work / 'ranlib'),
            '-DCMAKE_C_FLAGS_RELEASE=' + flags, '-DCMAKE_CXX_FLAGS_RELEASE=' + flags,
            '-DCMAKE_EXE_LINKER_FLAGS=-s -static', '-DCMAKE_BUILD_TYPE=Release',
            '-DGGML_SSE42=ON', '-DGGML_STATIC=ON', '-DLLAMA_BUILD_NUMBER=9430',
            '-DLLAMA_BUILD_COMMIT=d48a56eff', *['-D' + key + '=OFF' for key in disabled.split()],
        ], cwd=work, env=env, check=True)
        subprocess.run(['cmake', '--build', 'build', '--target', 'llama-mtmd-cli', '--parallel', '5'],
                       cwd=work, env=env, check=True)
        data = (work / 'build/bin/llama-mtmd-cli').read_bytes()
        if not data.startswith(b'\x7fELF\x02\x01') or data[18:20] != b'\x3e\x00' or bytes(work) in data:
            raise SystemExit('Unexpected runtime format or local path')
        with (output / RUNTIME).open('wb') as f:
            with gzip.GzipFile(filename='', fileobj=f, mode='wb', mtime=0, compresslevel=9) as compressed:
                compressed.write(data)
        (output / NOTICES).write_text(notices(work / 'llama.cpp-b9430', zig), encoding='utf-8')
        for name in (RUNTIME, NOTICES):
            asset = (output / name).read_bytes()
            print(name, len(asset), hashlib.sha256(asset).hexdigest())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    build(args.archive, args.output)
