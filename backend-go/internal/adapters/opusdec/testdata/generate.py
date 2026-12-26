"""Regenerate the opusdec parity fixtures from Python's own listen decode path.

Run from the repository root with the backend virtualenv (libopus must be findable by
ctypes; on macOS with Homebrew set DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib):

    backend/.venv/bin/python backend-go/internal/adapters/opusdec/testdata/generate.py

Each expected output is produced by the exact expression `ListenReceiver` runs per frame
(backend/routers/listen/receiver.py): `opuslib.Decoder(rate, 1).decode(frame,
frame_size=opus_decode_capacity(rate))` on one decoder per session, and
`audioop.lin2lin(audioop.bias(data, 1, -128), 1, 2)` for pcm8. `opus_decode_capacity` and
`normalize_codec_frame` are taken from the backend source, never restated here. Inputs are
synthesized deterministically, so a rerun on the same libopus writes identical files.
"""

from __future__ import annotations

import ast
import audioop
import importlib.metadata
import base64
import json
import math
import platform
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
BACKEND = REPO / 'backend'
sys.path.insert(0, str(BACKEND))

import opuslib  # noqa: E402
import opuslib.api.info  # noqa: E402

from utils.transcribe_decisions import normalize_codec_frame  # noqa: E402


def _load_opus_decode_capacity():
    """Exec `opus_decode_capacity` and its constant out of receiver.py.

    Importing the receiver module would import the whole listen app (encryption keys,
    Firestore clients); the two definitions are copied out of its AST instead.
    """
    source = (BACKEND / 'routers' / 'listen' / 'receiver.py').read_text()
    wanted = []
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == 'OPUS_MAX_FRAME_MS' for t in node.targets
        ):
            wanted.append(node)
        if isinstance(node, ast.FunctionDef) and node.name == 'opus_decode_capacity':
            wanted.append(node)
    if len(wanted) != 2:
        raise SystemExit('receiver.py no longer defines OPUS_MAX_FRAME_MS and opus_decode_capacity')
    scope: dict = {}
    exec(compile(ast.Module(body=wanted, type_ignores=[]), 'receiver.py', 'exec'), scope)
    return scope['opus_decode_capacity']


opus_decode_capacity = _load_opus_decode_capacity()
LIBOPUS = opuslib.api.info.get_version_string().decode()


class Rand:
    """A 32-bit LCG so the inputs do not depend on Python's random module version."""

    def __init__(self, seed: int) -> None:
        self.state = seed & 0xFFFFFFFF

    def next(self) -> int:
        self.state = (self.state * 1664525 + 1013904223) & 0xFFFFFFFF
        return self.state

    def unit(self) -> float:
        return self.next() / 0xFFFFFFFF * 2 - 1

    def bytes(self, n: int) -> bytes:
        return bytes(self.next() >> 24 for _ in range(n))


def pcm16(samples) -> bytes:
    return b''.join(struct.pack('<h', max(-32768, min(32767, int(round(s))))) for s in samples)


def speech(rate: int, seconds: float, seed: int) -> bytes:
    """Voiced, syllable-shaped harmonics with a gliding pitch and a breath of noise."""
    rand = Rand(seed)
    out = []
    phase = 0.0
    for i in range(int(rate * seconds)):
        t = i / rate
        f0 = 140 + 50 * math.sin(2 * math.pi * 0.7 * t)
        phase += 2 * math.pi * f0 / rate
        envelope = max(0.0, math.sin(2 * math.pi * 2.5 * t)) ** 2
        voiced = sum(math.sin(k * phase) / k for k in range(1, 12) if k * f0 < rate / 2)
        out.append(9000 * envelope * voiced + 300 * rand.unit())
    return pcm16(out)


def music(rate: int, seconds: float) -> bytes:
    notes = (220.0, 277.18, 329.63, 440.0)
    return pcm16(
        3500 * sum(math.sin(2 * math.pi * f * i / rate) for f in notes) for i in range(int(rate * seconds))
    )


def encode(pcm: bytes, rate: int, durations_ms, application: str) -> list[bytes]:
    encoder = opuslib.Encoder(rate, 1, application)
    packets = []
    offset = 0
    index = 0
    while True:
        samples = int(rate * durations_ms[index % len(durations_ms)] / 1000)
        chunk = pcm[offset : offset + samples * 2]
        if len(chunk) < samples * 2:
            return packets
        packets.append(encoder.encode(chunk, samples))
        offset += samples * 2
        index += 1


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def opus_case(name: str, codec: str, rate: int, packets: list[bytes], note: str) -> dict:
    decision = normalize_codec_frame(codec)
    if decision.codec != 'opus':
        raise SystemExit(f'{codec} no longer normalizes to opus')
    decoder = opuslib.Decoder(rate, 1)
    frames = []
    for packet in packets:
        try:
            out = decoder.decode(bytes(packet), frame_size=opus_decode_capacity(rate))
            frames.append({'in': b64(packet), 'out': b64(out), 'error': 0})
        except opuslib.OpusError as error:
            frames.append({'in': b64(packet), 'out': '', 'error': int(error.code)})
    return {
        'name': name,
        'note': note,
        'codec': codec,
        'decoder_codec': decision.codec,
        'sample_rate': rate,
        'capacity': opus_decode_capacity(rate),
        'frames': frames,
    }


def pcm8_case() -> dict:
    rand = Rand(8)
    inputs = [bytes([0x00]), bytes([0x7F]), bytes([0x80]), bytes([0xFF]), bytes([0x00, 0x7F, 0x80, 0xFF])]
    inputs += [bytes(range(256)), rand.bytes(160), rand.bytes(3)]
    frames = [{'in': b64(data), 'out': b64(audioop.lin2lin(audioop.bias(data, 1, -128), 1, 2)), 'error': 0} for data in inputs]
    return {'name': 'pcm8_edges', 'note': 'unsigned 8-bit edges, every byte value, random frames', 'codec': 'pcm8',
            'decoder_codec': normalize_codec_frame('pcm8').codec, 'sample_rate': 8000, 'capacity': 0, 'frames': frames}


def corrupt_packets(rate: int) -> list[bytes]:
    good = encode(speech(rate, 1.2, 11), rate, [20], 'voip')
    rand = Rand(99)
    bad = [
        b'\xff\xff\xff',  # code 3, 63 frames of a 20 ms config: over 120 ms
        b'\x03\x00\x00',  # code 3 with a frame count of zero
        b'\x01' + b'\x00' * 7,  # code 1 with an odd payload
        good[3][:3],  # a valid header with its payload cut off
        rand.bytes(48),  # noise that may parse and decode, moving the decoder state
    ]
    return good[:20] + bad + good[20:]


def opus_cases() -> list[dict]:
    rate = 16000
    voice = speech(rate, 1.0, 1)
    lost = [p for i, p in enumerate(encode(voice, rate, [20], 'voip')) if i % 7 != 3]
    return [
        opus_case('silence_16k_20ms', 'opus', rate, encode(b'\x00' * rate, rate, [20], 'voip'), 'digital silence'),
        opus_case('speech_16k_10ms', 'opus', rate, encode(voice, rate, [10], 'voip'), 'firmware-sized frames'),
        opus_case('speech_16k_fs320', 'opus_fs320', rate, encode(voice, rate, [20], 'voip'), 'opus_fs320: 320-sample frames'),
        opus_case(
            'music_16k_mixed_durations', 'opus', rate, encode(music(rate, 1.5), rate, [2.5, 10, 20, 40, 60, 120], 'audio'),
            'every frame duration up to the 120 ms capacity',
        ),
        opus_case('speech_16k_packet_loss', 'opus', rate, lost, 'every seventh packet never arrives'),
        opus_case('corrupt_then_valid_16k', 'opus', rate, corrupt_packets(rate), 'rejected and garbage frames mid-stream'),
        opus_case('speech_8k_20ms', 'opus', 8000, encode(speech(8000, 1.0, 2), 8000, [20], 'voip'), '8 kHz'),
        opus_case('speech_48k_20ms', 'opus', 48000, encode(speech(48000, 0.5, 3), 48000, [20], 'voip'), '48 kHz'),
    ]


def rules() -> dict:
    codecs = ['opus', 'opus_fs320', 'pcm8', 'pcm16', 'aac', 'lc3', 'lc3_fs1030', '', 'OPUS', 'opus_fs160']
    rates = [8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000, 999]
    return {
        'codec_frames': [
            {
                'codec': c,
                'decoder_codec': (d := normalize_codec_frame(c)).codec,
                'lc3_chunk_size': d.lc3_chunk_size or 0,
                'lc3_frame_duration_us': d.lc3_frame_duration_us or 0,
            }
            for c in codecs
        ],
        'capacity': [{'sample_rate': r, 'samples': opus_decode_capacity(r)} for r in rates],
    }


def main() -> None:
    cases = [pcm8_case(), *opus_cases()]
    for case in cases:
        (HERE / f"{case['name']}.json").write_text(json.dumps(case, indent=1) + '\n')
    manifest = {
        'generator': 'backend-go/internal/adapters/opusdec/testdata/generate.py',
        'libopus': LIBOPUS,
        'machine': platform.machine(),
        'python': platform.python_version(),
        'opuslib': importlib.metadata.version('opuslib'),
        'cases': [case['name'] for case in cases],
        **rules(),
    }
    (HERE / 'manifest.json').write_text(json.dumps(manifest, indent=1) + '\n')


if __name__ == '__main__':
    main()
