#!/bin/bash
# Build only the encoder and the libraries it depends on. Keep the system
# installation and Codex's locked Cargo dependency graph untouched.
set -euo pipefail
umask 077
root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$BUILD_HOME"
src=libwebp-1.6.0
sha=e4ab7009bf0629fd11982d4c2aa83964cf244cffba7347ecd39019a9e38c4564
if [[ ! -f "$src.tar.gz" ]]; then
    /usr/bin/curl -q --proto '=https' --retry 4 --retry-all-errors --connect-timeout 15 \
        --max-time 300 -fsSL "https://storage.googleapis.com/downloads.webmproject.org/releases/webp/$src.tar.gz" \
        -o "$src.tar.gz.part"
    echo "$sha  $src.tar.gz.part" | shasum -a 256 -c -
    mv "$src.tar.gz.part" "$src.tar.gz"
fi
echo "$sha  $src.tar.gz" | shasum -a 256 -c -
if [[ ! -d "$src" ]]; then
    "$1" -c 'import sys,tarfile; tarfile.open(sys.argv[1],"r:gz").extractall(filter="data")' "$src.tar.gz"
fi
cmake -S "$src" -B webp-build -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
    -DWEBP_BUILD_ANIM_UTILS=OFF -DWEBP_BUILD_CWEBP=OFF -DWEBP_BUILD_DWEBP=OFF \
    -DWEBP_BUILD_GIF2WEBP=OFF -DWEBP_BUILD_IMG2WEBP=OFF -DWEBP_BUILD_VWEBP=OFF \
    -DWEBP_BUILD_WEBPINFO=OFF -DWEBP_BUILD_LIBWEBPMUX=OFF -DWEBP_BUILD_WEBPMUX=OFF \
    -DWEBP_BUILD_EXTRAS=OFF
cmake --build webp-build --target webp --parallel 3
mkdir -p native
/usr/bin/clang -std=c11 -Wall -Wextra -Werror -O2 -I"$src/src" \
    -c "$root/src/webp.c" -o native/encoder.o
/usr/bin/libtool -static -o native/libpixel_webp.a native/encoder.o \
    webp-build/libwebp.a webp-build/libsharpyuv.a
