"""Build the two recording-only FFmpeg helpers offline.

Use Python 3.12+, ziglang==0.14.1, patch, GNU make and the original FFmpeg
5.1.9 tarball distributed in the Synology sources. No media or local state
goes into the output directory. The caller reviews the hashes before release.
"""
import argparse
import gzip
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
from tempfile import TemporaryDirectory

SOURCE = 'ffmpeg_5.1.9.orig.tar.xz'
SHA256 = 'd9b593bb2ba93d4b50f74177e0cdcd41747e708596367deed0c30348a71dd176'
PATCH = Path(__file__).resolve().with_name('ffmpeg-5.1.9-rtsp.patch')
VERSION = '0.9.20'
OPTIONS = [
    '--target-os=linux', '--enable-cross-compile', '--arch={arch}', '--cc=veo-{arch}-cc',
    '--ar=veo-{arch}-ar', '--ranlib=veo-{arch}-ranlib', '--nm=/usr/bin/true', '--strip=/usr/bin/true',
    '--extra-ldflags=-static -s -Wl,-z,common-page-size=65536,-z,max-page-size=65536',
    '--enable-static', '--disable-shared', '--disable-asm', '--disable-inline-asm', '--disable-doc',
    '--disable-avdevice', '--disable-postproc', '--disable-swscale', '--disable-ffplay', '--disable-ffprobe',
    '--disable-everything', '--disable-autodetect', '--disable-debug', '--enable-ffmpeg',
    '--enable-protocol=file,udp,tcp,rtp,pipe', '--enable-demuxer=rtsp,rtp,sdp,h264,mpegts,aac',
    '--enable-parser=h264,aac,aac_latm,mpeg4video', '--enable-decoder=h264,aac,pcm_alaw,pcm_mulaw',
    '--enable-encoder=aac', '--enable-muxer=mp4,mov,mpegts,segment,hls,fifo,adts,rtp,null',
    '--enable-bsf=aac_adtstoasc,h264_mp4toannexb,extract_extradata,dump_extradata,setts',
    '--enable-filter=aresample,format,aformat,anull,null,abuffer,abuffersink,buffer,buffersink,split,asplit',
    '--extra-cflags=-Wno-incompatible-function-pointer-types -Wno-deprecated-declarations', '--enable-pthreads',
]


def build(archive, output, targets):
    import ziglang
    zig = Path(ziglang.__file__).resolve().parent
    if subprocess.check_output([zig / 'zig', 'version'], text=True).strip() != '0.14.1':
        raise ValueError('Use Zig 0.14.1')
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        tools = work / 'bin'
        tools.mkdir()
        env = dict(os.environ, PATH=os.pathsep.join([str(tools), str(zig), os.environ['PATH']]),
                   SOURCE_DATE_EPOCH='1720000000', ZIG_GLOBAL_CACHE_DIR=str(work / 'zig-cache'),
                   ZIG_LOCAL_CACHE_DIR=str(work / 'zig-local'), GIT_CEILING_DIRECTORIES=tmp, LC_ALL='C')
        with archive.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != SHA256:
                raise ValueError('Incorrect FFmpeg sources')
            stream.seek(0)
            with tarfile.open(fileobj=stream, mode='r:xz') as files:
                files.extractall(work, filter='data')
        source = work / 'ffmpeg-5.1.9'
        subprocess.run(['patch', '-p1', '-i', PATCH], check=True, cwd=source, env=env)
        for arch in targets:
            for tool in ('cc', 'ar', 'ranlib'):
                wrapper = tools / f'veo-{arch}-{tool}'
                args = f' -target {arch}-linux-musl -O2 -g0 -ffile-prefix-map="$VEO_WORK"=.' if tool == 'cc' else ''
                wrapper.write_text(f'#!/bin/sh\nexec zig {tool}{args} "$@"\n')
                wrapper.chmod(0o700)
            env['VEO_WORK'] = tmp
            root = work / arch
            root.mkdir()
            subprocess.run(['../ffmpeg-5.1.9/configure', *(a.format(arch=arch) for a in OPTIONS)],
                           cwd=root, env=env, check=True)
            if '#define FFMPEG_LICENSE "LGPL version 2.1 or later"' not in (root / 'config.h').read_text():
                raise ValueError('Check FFmpeg configuration')
            subprocess.run([shutil.which('gmake') or 'make', '-j5', 'ffmpeg_g'], check=True, cwd=root, env=env)
            binary = (root / 'ffmpeg_g').read_bytes()
            if not binary.startswith(b'\x7fELF') or tmp.encode() in binary:
                raise ValueError('Check writer build')
            kind = {'x86_64': 'amd64', 'aarch64': 'arm64'}[arch]
            path = output / f'VeoVeo-Writer-{VERSION}-linux-{kind}.gz'
            with path.open('wb') as raw, gzip.GzipFile(filename='', fileobj=raw, mode='wb', mtime=0) as gz:
                gz.write(binary)
            data = path.read_bytes()
            print('Built', kind, len(data), hashlib.sha256(data).hexdigest(), len(binary),
                  hashlib.sha256(binary).hexdigest(), flush=True)
        notes = ['VeoVeo recording helper for Linux, modified FFmpeg 5.1.9 (LGPL 2.1 or later).',
                 'https://ffmpeg.org/  ·  Source and build instructions included with the Synology sources.',
                 'This patch adds RTSP input draining, burst reads and bounded H.264 fragment reordering with reception counters.',
                 'It also recognizes confirmed sender clock changes and supports opt-in recorder-time matching of H.264 pictures.',
                 'Run python3 tools/build_writer.py ' + SOURCE + ' output. See tools/ffmpeg-5.1.9-rtsp.patch.',
                 (source / 'COPYING.LGPLv2.1').read_text(), 'Zig 0.14.1', (zig / 'LICENSE').read_text(),
                 'musl', (zig / 'lib/libc/musl/COPYRIGHT').read_text()]
        (output / 'VeoVeo-Writer-Notices.txt').write_text('\n\n'.join(notes) + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sources', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--arch', choices=['x86_64', 'aarch64'])
    args = parser.parse_args()
    build(args.sources, args.output, [args.arch] if args.arch else ['x86_64', 'aarch64'])
