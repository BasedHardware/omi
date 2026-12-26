#!/bin/bash
# Build the firmware's Opus for Cortex-M33 and count instructions in QEMU.
# Usage: run.sh <pcm s16le 16 kHz mono file, at most 60 s>. Needs Docker; touches no hardware.
set -euo pipefail
pcm="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
app="$(cd "$(dirname "$0")/../../.." && pwd)"
docker run --rm -v "$app:/app:ro" -v "$pcm:/in.pcm:ro" debian:trixie-slim bash -euo pipefail -c '
apt-get update -qq >/dev/null
apt-get install -y -qq --no-install-recommends gcc-arm-none-eabi libnewlib-arm-none-eabi qemu-system-arm >/dev/null 2>&1
opus=/app/src/lib/core/lib/opus-1.2.1
cd /tmp
printf ".section .pcm,\"a\"\n.incbin \"/in.pcm\"\n" >pcm.s
# Same definitions as the firmware opus CMakeLists.txt; -Os is the Zephyr default there.
common="-mcpu=cortex-m33 -mthumb -mfloat-abi=hard -mfpu=fpv5-sp-d16 -Os -ffunction-sections -fdata-sections
  -fsingle-precision-constant -w -I$opus -I$opus/arm -DARM_MATH_CM4 -DOPUS_ARM_ASM -DOPUS_ARM_INLINE_ASM
  -DOPUS_ARM_INLINE_EDSP -DOPUS_ARM_INLINE_MEDIA -DOPUS_ARM_MAY_HAVE_EDSP -DOPUS_ARM_PRESUME_EDSP -DOPUS_BUILD
  -DUSE_ALLOCA -DFIXED_POINT -DDISABLE_FLOAT_API -DHAVE_CONFIG_H -DHAVE_ALLOCA_H -DHAVE_LRINT -DHAVE_LRINTF
  -DCONFIG_OMI_CODEC_OPUS=1 -DCONFIG_OMI_CODEC_OPUS_BITRATE=32000 -DCONFIG_OMI_NATIVE_SIM=1"
silk="-DCONFIG_OMI_CODEC_OPUS_SILK=1"
for build in celt silk; do
  extra=""; [ $build = silk ] && extra="$silk"
  arm-none-eabi-gcc $common $extra /app/tools/codec_sweep/m33/main.c $opus/*.c $opus/arm/celt_pitch_xcorr_arm_gcc.s \
    pcm.s -T /app/tools/codec_sweep/m33/link.ld -nostartfiles --specs=nosys.specs -Wl,--gc-sections -lm -o $build.elf >ld.log 2>&1 || { cat ld.log; exit 1; }
  echo "BUILD $build $(arm-none-eabi-size $build.elf | tail -1)"
  timeout 1500 qemu-system-arm -M mps2-an505 -cpu cortex-m33 -nographic -monitor none -serial none \
    -semihosting-config enable=on,target=native -icount shift=0 -kernel $build.elf 2>&1
done'
