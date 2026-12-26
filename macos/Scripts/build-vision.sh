#!/bin/bash
# This target needs only inference, JPEG and image processing. Exclude video I/O,
# GUI, OpenCL, external plugins, and bundled third-party media frameworks.
set -euo pipefail
src="$(cd "$1" && pwd)"
cd "$2"
out="$PWD"
export MACOSX_DEPLOYMENT_TARGET=12.0
export PYTHONDONTWRITEBYTECODE=1
p="$out/python/Python_Framework.pkg/Payload/Versions/3.13"
test -f "$p/Python"
if ! test -d opencv-4.13.0; then tar xf "$src/opencv-4.13.0.tar.gz"; fi
for cpu in arm64 x86_64; do
  if ! test -d "array-$cpu"; then
    platform=11_0
    if [[ "$cpu" == x86_64 ]]; then platform=10_13; fi
    python3 -IB -m zipfile -e "$src/numpy-2.2.6-cp313-cp313-macosx_${platform}_$cpu.whl" "array-$cpu"
  fi
  flags="-ffile-prefix-map=$out=. -g0 -O3 -DNDEBUG"
  cmake -S opencv-4.13.0 -B "vision-$cpu" -G Ninja -DCMAKE_BUILD_TYPE=Release \
     -DCMAKE_C_FLAGS_RELEASE="$flags" -DCMAKE_CXX_FLAGS_RELEASE="$flags" \
     -DCMAKE_OSX_DEPLOYMENT_TARGET=12.0 -DCMAKE_OSX_ARCHITECTURES="$cpu" -DCMAKE_SYSTEM_NAME=Darwin \
     -DCMAKE_SYSTEM_PROCESSOR="$cpu" -DCMAKE_IGNORE_PREFIX_PATH="/opt/homebrew;/usr/local" \
     -DBUILD_LIST=core,imgproc,imgcodecs,dnn,objdetect,python3 -DBUILD_SHARED_LIBS=OFF \
     -DBUILD_TESTS=OFF -DBUILD_PERF_TESTS=OFF -DBUILD_EXAMPLES=OFF -DBUILD_opencv_apps=OFF \
     -DBUILD_opencv_python3=ON -DBUILD_opencv_python2=OFF -DOPENCV_SKIP_PYTHON_LOADER=ON \
     -DOPENCV_PYTHON3_INSTALL_PATH=lib -DPYTHON3_EXECUTABLE="$(command -v python3)" -DPYTHON3INTERP_FOUND=ON -DPYTHON3LIBS_FOUND=ON \
     -DPYTHON3_INCLUDE_PATH="$p/include/python3.13" -DPYTHON3_LIBRARIES="$p/Python" \
     -DPYTHON3_INCLUDE_DIR="$p/include/python3.13" -DPYTHON3_LIBRARY="$p/Python" \
     -DPYTHON3_NUMPY_INCLUDE_DIRS="$out/array-$cpu/numpy/_core/include" -DPYTHON3_NUMPY_VERSION=2.2.6 \
     -DPYTHON3_CVPY_SUFFIX=.so -DPYTHON3_VERSION_MAJOR=3 -DPYTHON3_VERSION_MINOR=13 -DPYTHON3_VERSION_STRING=3.13.17 \
     -DWITH_IPP=OFF -DWITH_ITT=OFF -DWITH_LAPACK=OFF -DWITH_OPENCL=OFF -DWITH_QUIRC=OFF \
     -DWITH_KLEIDICV=OFF -DWITH_CAROTENE=OFF -DWITH_JASPER=OFF -DWITH_FLATBUFFERS=OFF \
     -DWITH_OPENEXR=OFF -DWITH_OPENJPEG=OFF -DWITH_TIFF=OFF -DWITH_WEBP=OFF -DWITH_PNG=OFF \
     -DWITH_AVIF=OFF -DWITH_FFMPEG=OFF -DWITH_AVFOUNDATION=OFF -DWITH_GSTREAMER=OFF \
     -DWITH_JPEG=ON -DBUILD_JPEG=ON -DWITH_PROTOBUF=ON -DBUILD_PROTOBUF=ON \
     -DOPENCV_GENERATE_PKGCONFIG=OFF -DOPENCV_DOWNLOAD_PATH="$out/cache" \
     -DOPENCV_DNN_OPENCL=OFF -DWITH_ADE=OFF -DCPU_DISPATCH= -DOPENCV_ENABLE_NONFREE=OFF
  python3 -IB - "vision-$cpu" <<'PY'
from pathlib import Path
import re
import sys
for name in ("version_string.inc", "opencv_data_config.hpp"):
    for header in Path(sys.argv[1]).rglob(name):
        value = header.read_text().replace(str(Path.cwd()), ".")
        value = re.sub(r'(?m)^" +(Timestamp|CMake build tool|Interpreter|Python \(for build\)):\s+.*$', '', value)
        if str(Path.home()) in value:
            raise ValueError("Build metadata includes a home directory")
        header.write_text(value)
PY
  cmake --build "vision-$cpu" --target opencv_python3 --parallel "${JOBS:-5}"
done
lipo -create "$(find vision-arm64 -name cv2.so -type f | head -1)" "$(find vision-x86_64 -name cv2.so -type f | head -1)" -output cv2.so
strip -S -x cv2.so
codesign -f -s - cv2.so
otool -L cv2.so
