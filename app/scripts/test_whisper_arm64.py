#!/usr/bin/env python3
"""Check the NDK compile_commands.json from :whisper_flutter_new:buildCMakeRelease[arm64-v8a]."""

import json
import shlex
import sys
from pathlib import Path


def check(commands):
    required = {"ggml.c", "whisper.cpp"}
    for entry in commands:
        source = Path(entry["file"]).name
        args = shlex.split(entry["command"])
        if not any(arg.startswith("--target=aarch64") for arg in args):
            raise SystemExit(f"{source}: expected the Android arm64-v8a compilation database")
        arch = [arg for arg in args if arg.startswith(("-march=", "-mcpu="))]
        # The bridge can use the NDK default. The kernels must override the plugin's Armv8.2 flags.
        if (arch or source in required) and arch != ["-march=armv8-a"]:
            raise SystemExit(f"{source}: expected Armv8-A, got {arch}")
        required.discard(source)
    if required:
        raise SystemExit(f"Missing Whisper sources: {sorted(required)}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(f"Usage: {sys.argv[0]} <arm64-v8a/compile_commands.json>")
    check(json.loads(Path(sys.argv[1]).read_text()))
