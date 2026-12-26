#!/bin/bash
# Build pinned CPU-only runtime for Monterey and newer. No network backend.
set -euo pipefail
archive="$1"
out="$2"
test "$(shasum -a 256 "$archive"|awk '{print $1}')" = c75e157ca636a093d3675f6b0ddcdacfa519aa8fc0583f482877e62265fabf39
mkdir -p "$out"
out="$(cd "$out" && pwd)"
if ! test -d "$out/llama.cpp-b9430"; then tar xf "$archive" -C "$out"; fi
cd "$out"
export MACOSX_DEPLOYMENT_TARGET=12.0
export GIT_CEILING_DIRECTORIES="$out"
for cpu in arm64 x86_64; do
  cmake -S llama.cpp-b9430 -B "$cpu" -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_SYSTEM_NAME=Darwin -DCMAKE_SYSTEM_PROCESSOR="$cpu" -DCMAKE_OSX_ARCHITECTURES="$cpu" \
    -DCMAKE_OSX_DEPLOYMENT_TARGET=12.0 -DCMAKE_C_FLAGS_RELEASE="-O3 -g0 -DNDEBUG -ffile-prefix-map=$out=." \
    -DCMAKE_CXX_FLAGS_RELEASE="-O3 -g0 -DNDEBUG -ffile-prefix-map=$out=." \
    -DGGML_NATIVE=OFF -DGGML_METAL=OFF -DGGML_OPENMP=OFF -DGGML_BLAS=OFF -DGGML_CPU_REPACK=OFF \
    -DGGML_ACCELERATE=ON -DLLAMA_OPENSSL=OFF -DBUILD_SHARED_LIBS=OFF -DGGML_CCACHE=OFF \
    -DGGML_SSE42=ON -DGGML_AVX=OFF -DGGML_AVX2=OFF -DGGML_FMA=OFF -DGGML_F16C=OFF -DGGML_BMI2=OFF \
    -DGGML_RPC=OFF -DLLAMA_BUILD_NUMBER=9430 -DLLAMA_BUILD_COMMIT=d48a56eff \
    -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_SERVER=OFF \
    -DLLAMA_BUILD_APP=OFF -DLLAMA_BUILD_UI=OFF
  cmake --build "$cpu" --target llama-mtmd-cli --parallel "${JOBS:-6}"
done
lipo -create arm64/bin/llama-mtmd-cli x86_64/bin/llama-mtmd-cli -output llama-mtmd-cli
strip -S -x llama-mtmd-cli
codesign -f -s - llama-mtmd-cli
lipo -archs llama-mtmd-cli
