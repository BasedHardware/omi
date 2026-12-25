"""Build the ring of a pendant that went 3.0.20 -> 3.0.21 -> 3.0.26.

The records are written by the firmware's own code: write_to_storage
(transport.c), process_write_data_req (sd_card.c) and, for 3.0.26, custody.c are
taken unchanged from the release tags, compiled on the host with host_writer.c
around them, and fed the encoder frames of ../cv1_ring_resync (real libopus,
synthetic audio, no recorded speech). Every boot is its own process, so the
firmware's static buffers start at zero as they do on the pendant.

  python3 make_fixture.py          # needs cc and the Omi_CV1_v* tags

Outputs, next to this script:
  records.bin  the ring, 444 bytes per record
  ring.json    the boots: firmware, records, and the frames fed (steps of
               [clock to set or null, first frame, frame count])
"""
import json
import os
import re
import struct
import subprocess
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
T0 = 1796000000
TRANSPORT = 'omi/firmware/omi/src/lib/core/transport.c'
SD_CARD = 'omi/firmware/omi/src/sd_card.c'
CUSTODY = 'omi/firmware/omi/src/lib/core/custody'

BOOTS = [
    # A block is cut by a 41 s Bluetooth connection: the old writer goes on with it.
    ('3.0.20', [[T0, 0, 200], [T0 + 45, 200, 180]]),
    ('3.0.20', [[T0 + 100, 380, 8]]),  # One block between two restarts.
    ('3.0.21', [[T0 + 120, 388, 424]]),
    # Until the phone sets the clock, 3.0.26 stamps uptime.
    ('3.0.26', [[0, 812, 30], [T0 + 400, 842, 330]]),
]


def show(tag, path):
    return subprocess.run(['git', 'show', f'Omi_CV1_v{tag}:{path}'], cwd=HERE, capture_output=True, text=True,
                          check=True).stdout


def function(source, name):
    found = re.findall(r'^(?:static )?\w+ ' + name + r'\([^;{]*\)\n\{\n.*?^\}\n', source, re.M | re.S)
    assert len(found) == 1, (name, len(found))
    return found[0]


def build(tag, work):
    custody = tag == '3.0.26'
    names = ['storage_pack_init', 'storage_submit_record', 'storage_pack_drain'] if custody else []
    transport = show(tag, TRANSPORT)
    parts = [function(show(tag, SD_CARD), 'process_write_data_req')]
    parts += [function(transport, name) for name in [*names, 'write_to_storage']]
    folder = os.path.join(work, tag)
    os.mkdir(folder)
    with open(os.path.join(folder, 'firmware_functions.inc'), 'w') as out:
        out.write('\n'.join(parts))
    sources = [os.path.join(HERE, 'host_writer.c')]
    if custody:
        for ext in 'ch':
            with open(os.path.join(folder, f'custody.{ext}'), 'w') as out:
                out.write(show(tag, f'{CUSTODY}.{ext}'))
        sources.append(os.path.join(folder, 'custody.c'))
    exe = os.path.join(folder, 'writer')
    subprocess.run(['cc', '-O1', '-Wall', '-Wno-unused', *(['-DCUSTODY'] if custody else []), '-I', folder, '-o', exe,
                    *sources], check=True)
    return exe


def encoder_frames():
    with open(os.path.join(HERE, '../cv1_ring_resync/records.bin'), 'rb') as f:
        ring = f.read()
    return [frame for at in range(0, len(ring), 444) for frame in parse(ring[at + 4:at + 444])]


def parse(audio):
    frames, off = [], 0
    while off < 439 and audio[off] and off + 1 + audio[off] < 440:
        frames.append(audio[off + 1:off + 1 + audio[off]])
        off += 1 + audio[off]
    return frames


def main():
    frames = encoder_frames()
    ring, boots = b'', []
    with tempfile.TemporaryDirectory() as work:
        writers = {tag: build(tag, work) for tag in sorted({tag for tag, _ in BOOTS})}
        for tag, steps in BOOTS:
            stdin, fed = b'', []
            for clock, first, count in steps:
                stdin += b'T' + struct.pack('<I', clock)
                for frame in frames[first:first + count]:
                    stdin += b'F' + bytes([len(frame)]) + frame
                    fed.append(frame)
            if tag == '3.0.26':
                stdin += b'D'
            out = subprocess.run([writers[tag]], input=stdin, capture_output=True, check=True).stdout
            stored = [f for at in range(0, len(out), 444) for f in parse(out[at + 4:at + 444])]
            # Only the block being filled at power-off is missing, and 3.0.26 drains that too.
            assert stored == fed[:len(stored)] and sum(len(f) + 1 for f in fed[len(stored):]) < 440, tag
            assert tag != '3.0.26' or len(stored) == len(fed)
            boots.append({'firmware': tag, 'records': len(out) // 444, 'steps': steps})
            ring += out
    with open(os.path.join(HERE, 'records.bin'), 'wb') as out:
        out.write(ring)
    with open(os.path.join(HERE, 'ring.json'), 'w') as out:
        json.dump({'boots': boots}, out, indent=1)
        out.write('\n')
    print(*[f"{b['firmware']}: {b['records']} records" for b in boots], sep='\n')


if __name__ == '__main__':
    main()
