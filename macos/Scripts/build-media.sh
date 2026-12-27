#!/bin/bash
# Build limited, LGPL FFmpeg command-line tools. Must run in a private build tree.
set -euo pipefail
scripts="$(cd "$(dirname "$0")" && pwd)"
sources="$(cd "$1" && pwd)"
mkdir -p "$2"
cd "$2"
base="$PWD"
export PATH="$base/host/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export MACOSX_DEPLOYMENT_TARGET=12.0
export LC_ALL=C
jobs="${JOBS:-6}"
for src in pkgconf-2.5.1 nasm-2.16.03 opus-1.6.1 ffmpeg-8.1.4; do
  ext=xz
  if [[ "$src" == opus-* ]]; then ext=gz; fi
  if ! test -d "$src"; then
    tar xf "$sources/$src.tar.$ext"
    if [[ "$src" = ffmpeg-* ]]; then
      (cd "$src" && patch -p1 < "$scripts/ffmpeg-8.1.4-rtsp.patch")
    fi
  fi
done
grep -q 'VEOVEO_RTSP_BURST' ffmpeg-8.1.4/libavformat/tcp.c
grep -q 'VeoVeo gap' ffmpeg-8.1.4/libavformat/rtpdec.c
grep -q 'drain_rtsp_enabled' ffmpeg-8.1.4/fftools/ffmpeg.c
for tool in pkgconf-2.5.1 nasm-2.16.03; do
  if test ! -x "$base/host/bin/${tool%%-*}"; then
    (cd "$tool" && ./configure --prefix="$base/host" --disable-shared && make -j"$jobs" && make install)
  fi
done
ln -sfn pkgconf host/bin/pkg-config
mkdir -p universal
for cpu in arm64 x86_64; do
  prefix="$base/$cpu"
  mkdir -p "$prefix/opus" "$prefix/ff"
  flags="-arch $cpu -mmacosx-version-min=12.0 -O2 -g0 -ffile-prefix-map=$base=."
  if test ! -f "$prefix/lib/libopus.a"; then
    (cd "$prefix/opus" && CC=clang CFLAGS="$flags" LDFLAGS="-arch $cpu" ../../opus-1.6.1/configure \
     --host="$cpu-apple-darwin" --disable-shared --enable-static --disable-doc --disable-extra-programs \
     --prefix="$prefix" && make -j"$jobs" && make install)
  fi
  export PKG_CONFIG_PATH="$prefix/lib/pkgconfig"
  export PKG_CONFIG_LIBDIR="$prefix/lib/pkgconfig"
  if [[ ${RELINK_ONLY:-0} != 1 ]]; then
  (cd "$prefix/ff" && CFLAGS="$flags" LDFLAGS="-arch $cpu" ../../ffmpeg-8.1.4/configure \
     --target-os=darwin --enable-cross-compile --cc=clang --arch="$cpu" --install-name-dir=@rpath \
     --pkg-config=pkg-config --pkg-config-flags=--static --prefix=/ \
     --disable-doc --disable-debug --disable-static --enable-shared --disable-autodetect \
     --disable-ffplay --disable-avdevice --disable-everything --disable-iconv --enable-zlib \
     --enable-videotoolbox --enable-audiotoolbox --enable-securetransport --enable-libopus \
     --enable-protocol=file,fd,pipe,unix,tcp,udp,rtp,http,https,tls,httpproxy,crypto,data \
     --enable-parser=h264,hevc,mjpeg,mpeg4video,mpegaudio,aac,aac_latm,opus,ac3 \
     --enable-decoder=h264,hevc,mpeg4,mjpeg,aac,aac_latm,mp2,mp3,pcm_alaw,pcm_mulaw,pcm_s16le,pcm_s16be,adpcm_g726,adpcm_g726le,opus,ac3,rawvideo,png \
     --enable-hwaccel=h264_videotoolbox,hevc_videotoolbox --enable-encoder=aac,libopus,mjpeg,rawvideo,pcm_s16le,h264_videotoolbox \
     --enable-muxer=mov,mp4,hls,mpegts,rtp,rtsp,segment,stream_segment,fifo,tee,mjpeg,image2,image2pipe,h264,hevc,rawvideo,adts,null,framehash,pcm_s16le,wav \
     --enable-demuxer=mov,mp4,hls,mpegts,concat,rtp,rtsp,sdp,mjpeg,image2,image2pipe,h264,hevc,aac,rawvideo,pcm_s16le,wav,lavfi \
     --enable-bsf=h264_mp4toannexb,hevc_mp4toannexb,dump_extradata,extract_extradata,aac_adtstoasc,setts,filter_units \
     --enable-filter=scale,fps,format,aformat,aresample,anull,null,split,asplit,setpts,asetpts,trim,atrim,select,showinfo,volume,scale_vt,transpose,hflip,vflip,crop,drawbox,setsar,pad,hwdownload \
     --enable-pthreads && make -j"$jobs" && make DESTDIR="$prefix/installed" install)
  fi
done
for file in arm64/installed/bin/{ffmpeg,ffprobe} arm64/installed/lib/*.dylib; do
  if test ! -L "$file"; then
    name=$(basename "$file")
    if [[ "$name" = *.dylib ]]; then
      name=$(otool -D "$file" | awk -F/ '/^@rpath/ {print $NF;exit}')
      test -n "$name"
    fi
    lipo -create "$file" "x86_64/${file#arm64/}" -output "universal/$name"
    if [[ "$name" != *.dylib ]]; then
      install_name_tool -add_rpath @loader_path "universal/$name"
    fi
    codesign -f -s - "universal/$name"
  fi
done
universal/ffmpeg -version |head -1
# Configure calls it dump_extradata, but the CLI filter is dump_extra.
for filter in h264_mp4toannexb dump_extra setts; do
  universal/ffmpeg -hide_banner -bsfs | grep -qx "$filter"
done
universal/ffmpeg -hide_banner -encoders | grep -q ' libopus '
