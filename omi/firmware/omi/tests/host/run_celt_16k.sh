#!/usr/bin/env bash
# Build the vendored Opus (generic C) with celt_encoder.c included by the test.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
opus=$here/../../src/lib/core/lib/opus-1.2.1
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
mkdir -p "$out/haly" && : >"$out/haly/nrfy_gpio.h" # config.h only needs it to exist
sources=()
while read -r f; do sources+=("$opus/$f"); done < <(sed -n '/zephyr_library_sources/,/^)/p' "$opus/CMakeLists.txt" | grep -o '[A-Za-z0-9_]*\.c$' | grep -v '^celt_encoder\.c$')
${CC:-cc} -std=gnu11 -O2 -w -DOPUS_BUILD -DUSE_ALLOCA -DHAVE_ALLOCA_H -DFIXED_POINT -DDISABLE_FLOAT_API \
    -DHAVE_CONFIG_H -DHAVE_LRINT -DHAVE_LRINTF -DCONFIG_OMI_CODEC_OPUS=1 -I"$opus" -I"$out" \
    "$here/celt_16k_test.c" "${sources[@]}" -lm -o "$out/celt_16k_test"
"$out/celt_16k_test"
