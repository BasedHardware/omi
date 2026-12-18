"""Build the CV1 3.0.21 legacy ring fixture used by legacy_ring_resync_test.dart.

Audio is synthetic (harmonic "voiced" stretches, noise, a low noise floor and
digital silence), so the fixture carries no recorded speech. It is encoded by
fw_encode.c, real libopus with the firmware's settings (Omi_CV1_v3.0.21
config.h: 16 kHz mono, 320-sample 20 ms frames, RESTRICTED_LOWDELAY, 32 kbps
VBR, complexity 3; codec.c ctl list). Packing is a port of transport.c
write_to_storage, including the stale bytes the firmware leaves in its reusable
440-byte buffer, and each block gets the 4-byte big-endian UTC timestamp that
sd_card.c process_write_data_req prefixes.

  cc -O2 -o /tmp/fw_encode fw_encode.c -I/opt/homebrew/include -L/opt/homebrew/lib -lopus
  FW_ENCODE=/tmp/fw_encode python3 make_fixture.py

Outputs, next to this script:
  records.bin  RECORDS * 444 bytes, exactly what sd_ring_read streams
  truth.json   frame count and sha256 of the stored frames, WAL-encoded
               (<u32 LE len><frame>...), for the clean-read check
"""
import hashlib
import json
import math
import os
import random
import struct
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_WRITE_SIZE = 440
RECORDS = 450
RATE = 16000
T0 = 1764800000  # 2025-12-03 UTC, a plausible RTC time


def synth(seconds: float) -> bytes:
    rng = random.Random(6838)
    out = bytearray()
    n = int(seconds * RATE)
    phase = 0.0
    i = 0
    while i < n:
        kind = rng.choice(['voiced', 'voiced', 'noise', 'floor', 'silence'])
        length = int(rng.uniform(0.3, 1.5) * RATE)
        f0 = rng.uniform(90, 260)
        for k in range(min(length, n - i)):
            t = k / RATE
            env = math.sin(math.pi * k / length)
            if kind == 'voiced':
                f = f0 * (1 + 0.05 * math.sin(2 * math.pi * 4 * t))
                phase += 2 * math.pi * f / RATE
                v = sum(math.sin(h * phase) / h for h in range(1, 12)) * 0.25 * env
                v += rng.gauss(0, 0.02)
            elif kind == 'noise':
                v = rng.gauss(0, 0.15) * env
            elif kind == 'floor':
                v = rng.gauss(0, 0.003)
            else:
                v = 0.0
            out += struct.pack('<h', max(-32768, min(32767, int(v * 32767))))
        i += length
    return bytes(out)


def encode(pcm: bytes) -> list:
    exe = os.environ.get('FW_ENCODE', os.path.join(HERE, 'fw_encode'))
    raw = subprocess.run([exe], input=pcm, capture_output=True, check=True).stdout
    frames, off = [], 0
    while off < len(raw):
        (n,) = struct.unpack_from('<I', raw, off)
        frames.append(raw[off + 4:off + 4 + n])
        off += 4 + n
    return frames


def pack(frames: list) -> list:
    """Port of write_to_storage(); returns the 440-byte blocks passed to write_to_file."""
    tmp = bytearray(MAX_WRITE_SIZE)  # static storage_temp_data (zero at boot, never cleared)
    off = 0
    blocks = []
    for f in frames:
        size = len(f)
        packet_size = size + 1
        if off + packet_size > MAX_WRITE_SIZE - 1:
            tmp[off] = size  # overflow marker: size byte without its frame
            blocks.append(bytes(tmp))
            off = packet_size
            tmp[0] = size
            tmp[1:1 + size] = f
        elif off + packet_size == MAX_WRITE_SIZE - 1:
            tmp[off] = size
            tmp[off + 1:off + 1 + size] = f
            off = 0
            blocks.append(bytes(tmp))
        else:
            tmp[off] = size
            tmp[off + 1:off + 1 + size] = f
            off += packet_size
    return blocks


def parse(audio: bytes) -> list:
    """RingProtocol.parseAudioPayload."""
    frames, off = [], 0
    while off < len(audio) - 1:
        size = audio[off]
        if size == 0:
            off += 1
            continue
        if off + 1 + size >= len(audio):
            break
        frames.append(audio[off + 1:off + 1 + size])
        off += size + 1
    return frames


def main():
    frames = encode(synth(60))
    blocks = pack(frames)[:RECORDS]
    assert len(blocks) == RECORDS, len(blocks)
    stored = [f for b in blocks for f in parse(b)]
    assert stored == frames[:len(stored)], 'clean parse must equal the encoder output'
    with open(os.path.join(HERE, 'records.bin'), 'wb') as out:
        for i, b in enumerate(blocks):
            out.write(struct.pack('>I', T0 + i // 10) + b)
    wal = b''.join(struct.pack('<I', len(f)) + f for f in stored)
    with open(os.path.join(HERE, 'truth.json'), 'w') as out:
        json.dump({'records': RECORDS, 'first_timestamp': T0, 'frames': len(stored),
                   'wal_sha256': hashlib.sha256(wal).hexdigest()}, out, indent=2)
        out.write('\n')
    sizes = [len(f) for f in stored]
    tocs = sorted({f[0] for f in stored})
    print(f'records={RECORDS} frames={len(stored)} bytes min/avg/max={min(sizes)}/{sum(sizes)/len(sizes):.1f}/{max(sizes)} '
          f'tocs={[hex(t) for t in tocs]}')


if __name__ == '__main__':
    main()
