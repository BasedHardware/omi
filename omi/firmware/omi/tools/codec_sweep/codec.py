"""Build and call the CV1 firmware's own Opus encoder on the host."""

import ctypes as C
import os
from pathlib import Path
import shlex
import subprocess
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
APP = HERE.parents[1]
CORE = APP / "src/lib/core"
OPUS = CORE / "lib/opus-1.2.1"
RATE, FRAME, MAX_BYTES, RECORD = 16000, 320, 160, 440
VOIP, LOWDELAY = 2048, 2051
# Private definitions of the firmware's opus CMakeLists.txt, minus the ARM assembly.
DEFINES = [
    "CONFIG_OMI_CODEC_OPUS=1",
    "CONFIG_OMI_CODEC_OPUS_BITRATE=32000",
    "CONFIG_OMI_NATIVE_SIM=1",
    "OPUS_BUILD",
    "USE_ALLOCA",
    "FIXED_POINT",
    "DISABLE_FLOAT_API",
    "HAVE_CONFIG_H",
    "HAVE_ALLOCA_H",
    "HAVE_LRINT",
    "HAVE_LRINTF",
]
SILK = ["CONFIG_OMI_CODEC_OPUS_SILK=1"]


class FirmwareOpus:
    """One firmware build: CELT only (as shipped) or SILK (the draft patch)."""

    def __init__(self, build_dir, silk):
        path = Path(build_dir) / f"cv1_{'silk' if silk else 'celt'}.so"
        sources = [HERE / "shim.c", CORE / "custody.c", *sorted(OPUS.glob("*.c"))]
        flags = ["-O2", "-fPIC", "-shared", "-w", "-I", str(OPUS)]
        if sys.platform != "darwin":
            flags.append("-Wl,-Bsymbolic")
        defines = [f"-D{d}" for d in DEFINES + (SILK if silk else [])]
        compiler = shlex.split(os.environ.get("CC", "cc"))
        subprocess.run([*compiler, *flags, *defines, *map(str, sources), "-lm", "-o", str(path)], check=True)
        self.lib = C.CDLL(str(path))

    def defaults(self):
        out = (C.c_int32 * 5)()
        self.lib.sweep_defaults(out)
        return dict(zip(("application", "bitrate", "complexity", "mode", "state_bytes"), out))

    def encode(self, pcm, app, bitrate, complexity, dtx):
        n = len(pcm) // FRAME
        pcm = np.ascontiguousarray(pcm[: n * FRAME], dtype=np.int16)
        out, sizes = np.zeros((n, MAX_BYTES), np.uint8), np.zeros(n, np.uint16)
        err = self.lib.sweep_encode(
            app, bitrate, complexity, int(dtx), pcm.ctypes.data_as(C.c_void_p), n, _ptr(out), _ptr(sizes)
        )
        if err:
            raise RuntimeError(f"opus_encode failed: {err}")
        return [out[i, : sizes[i]].tobytes() for i in range(n)]

    def pack(self, packets):
        n = len(packets)
        frames, sizes = np.zeros((n, MAX_BYTES), np.uint8), np.zeros(n, np.uint16)
        for i, p in enumerate(packets):
            frames[i, : len(p)] = np.frombuffer(p, np.uint8)
            sizes[i] = len(p)
        records = np.zeros((n + 1, RECORD), np.uint8)
        count = self.lib.sweep_pack(_ptr(frames), _ptr(sizes), n, _ptr(records))
        return [r.tobytes() for r in records[:count]]


class Decoder:
    """A stock libopus, called the way opuslib (backend) and opus_dart (app) call it."""

    def __init__(self, path=None):
        names = [path] if path else ["/opt/homebrew/lib/libopus.dylib", "/usr/local/lib/libopus.dylib", "libopus.so.0"]
        for name in names:
            try:
                self.lib = C.CDLL(name)
                break
            except OSError:
                continue
        else:
            raise RuntimeError("libopus not found; install opus or pass its path")
        self.lib.opus_decoder_create.restype = C.c_void_p
        self.lib.opus_get_version_string.restype = C.c_char_p
        self.version = self.lib.opus_get_version_string().decode()

    def decode(self, packets, capacity=1920):
        err = C.c_int()
        st = C.c_void_p(self.lib.opus_decoder_create(RATE, 1, C.byref(err)))
        buf, out = np.zeros(capacity, np.int16), []
        for p in packets:
            n = self.lib.opus_decode(st, p, len(p), _ptr(buf), capacity, 0)
            if n != FRAME:
                raise RuntimeError(f"decoded {n} samples from a {len(p)}-byte packet, expected {FRAME}")
            out.append(buf[:n].copy())
        self.lib.opus_decoder_destroy(st)
        return np.concatenate(out)


def parse_record(audio):
    """Port of RingProtocol.parseAudioPayload (app/lib/services/devices/ring_protocol.dart)."""
    frames, at = [], 0
    while at < len(audio) - 1:
        size = audio[at]
        if size == 0:
            at += 1
            continue
        if at + 1 + size >= len(audio):
            break
        frames.append(audio[at + 1 : at + 1 + size])
        at += size + 1
    return frames


def _ptr(a):
    return a.ctypes.data_as(C.c_void_p)
