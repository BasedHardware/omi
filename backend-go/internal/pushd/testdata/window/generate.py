# Run from backend/ of origin/main with the backend Python environment. The secret is a
# throwaway the import requires; nothing is encrypted or stored:
# PYTHONPATH=. ENCRYPTION_SECRET=omi-test-secret-0123456789abcdefghijklmnop \
#   python ../backend-go/internal/pushd/testdata/window/generate.py > ../backend-go/internal/pushd/testdata/window/golden.json
"""Build synthetic fixtures with Python's append_window_run and commit_pcm_window.

buffer: window boundaries from append_window_run. seal: one window and its mutations, each
put through commit_pcm_window framed (the frame/payload check) and unframed (the production
path), with commit_capture replaced by a probe that counts storage calls.
"""

import copy
import hashlib
import json

import utils.other.audio_outbox as audio_outbox
from utils.other.audio_frame_table import monotonic_frame_start
from utils.pusher_audio_window import append_window_run
from utils.pusher_protocol import BUFFERED_AUDIO_MAX_BYTES, ByteBudget


def run(cid, start, samples, value, *, discontinuity=False, gap_before=False):
    return dict(
        kind="101",
        cid=cid,
        start=start,
        samples=samples,
        value=value,
        discontinuity=discontinuity,
        gap_before=gap_before,
    )


def fixture(sample_rate, timeline_v2, events):
    buffer = bytearray()
    frames = []
    windows = []
    budget = ByteBudget(BUFFERED_AUDIO_MAX_BYTES)
    cid = None
    sequence = 0

    def cut(after):
        if not buffer:
            return
        first = frames[0]
        windows.append(
            dict(
                after=after,
                cid=cid,
                start=first["start"],
                first_sequence=first["sequence"],
                pcm_sha256=hashlib.sha256(buffer).hexdigest(),
                frames=frames.copy(),
            )
        )
        budget.release(len(buffer))
        buffer.clear()
        frames.clear()

    for index, event in enumerate(events):
        if event["kind"] != "101":
            cut(index)
            continue
        if event["discontinuity"]:
            cut(index)
        cid = event["cid"]
        previous_end = frames[-1]["start"] + frames[-1]["samples"] / sample_rate if frames else None
        start = monotonic_frame_start(event["start"], previous_end)
        checkpoint, stored = append_window_run(
            durable=True,
            sequence=sequence,
            buffer=buffer,
            audio_data=bytes([event["value"], 0]) * event["samples"],
            start=start,
            budget=budget,
            gap_before=event["gap_before"] if previous_end is None else abs(start - previous_end) > .002,
        )
        assert stored
        frames.append(checkpoint)
        sequence += 1
        if len(buffer) >= sample_rate * 2 * 60:
            cut(index)
    assert not buffer
    return dict(sample_rate=sample_rate, timeline_v2=timeline_v2, events=events, windows=windows)


fixtures = {
    "projected": fixture(
        16000,
        True,
        [
            run(None, 7200.25, 24, 3),
            {"kind": "103"},
            run("c1", 7201.0, 959999, 7),
            run("c1", 7260.9999375, 2, 11),
            run("c1", 7261.0000625, 200, 13),
            run("c1", 7262.0, 960000, 17, discontinuity=True, gap_before=True),
            run("c1", 7322.0, 8, 19),
            {"kind": "104"},
            run("c1", 7322.0005, 100, 23),
            {"kind": "tail"},
        ],
    ),
    "arrival": fixture(
        8000,
        False,
        [
            run("c2", 3599.75, 100, 29),
            run("c2", 3600.5, 479900, 31),
            {"kind": "tail"},
        ],
    ),
}

SEAL_RATE = 16000
SEAL_FIRST_SEQUENCE = 7


def seal_base():
    buffer = bytearray()
    frames = []
    budget = ByteBudget(BUFFERED_AUDIO_MAX_BYTES)
    start = 100.0
    for i, samples in enumerate((3, 5, 2)):
        audio = bytes((37 * i + 11 * k + 1) % 256 for k in range(2 * samples))
        checkpoint, stored = append_window_run(
            durable=True,
            sequence=SEAL_FIRST_SEQUENCE + i,
            buffer=buffer,
            audio_data=audio,
            start=start,
            budget=budget,
        )
        assert stored
        frames.append(checkpoint)
        start += samples / SEAL_RATE
    return dict(first_sequence=SEAL_FIRST_SEQUENCE, pcm=bytes(buffer), frames=frames)


def mutate(change):
    window = copy.deepcopy(seal_base())
    window['pcm'] = bytearray(window['pcm'])
    change(window)
    window['pcm'] = bytes(window['pcm'])
    return window


def flip_pcm(window):
    window['pcm'][7] ^= 1


SEAL_CASES = {
    'valid': lambda w: None,
    'byte_offset': lambda w: w['frames'][1].update(byte_offset=w['frames'][1]['byte_offset'] + 2),
    'frame_hash': lambda w: w['frames'][2].update(sha256=hashlib.sha256(b'other').hexdigest()),
    'pcm_byte': flip_pcm,
    'frame_samples': lambda w: w['frames'][0].update(samples=w['frames'][0]['samples'] - 1),
    'frame_missing': lambda w: w['frames'].pop(),
    'no_frames': lambda w: w['frames'].clear(),
    'pcm_extra': lambda w: w['pcm'].extend(b'\x00\x00'),
    'pcm_short': lambda w: w['pcm'].__delitem__(slice(-2, None)),
    'sequence_repeat': lambda w: w['frames'][2].update(sequence=w['frames'][1]['sequence']),
    'sequence_hole': lambda w: w['frames'][2].update(sequence=w['frames'][2]['sequence'] + 1),
    'first_sequence': lambda w: w.update(first_sequence=w['first_sequence'] - 1),
    'frame_bytes_field': lambda w: w['frames'][0].update(bytes=w['frames'][0]['bytes'] + 2),
}


def python_commit(window, framed):
    """commit_pcm_window's verdict, and how many storage commits it reached."""
    calls = []
    real = audio_outbox.commit_capture
    audio_outbox.commit_capture = lambda *args, **kwargs: calls.append(args)
    try:
        audio_outbox.commit_pcm_window(
            'uid-synthetic',
            window['pcm'],
            'c-seal',
            window['frames'][0]['start'] if window['frames'] else 100.0,
            SEAL_RATE,
            '0123456789abcdef0123456789abcdef',
            window['first_sequence'],
            copy.deepcopy(window['frames']),
            data_protection_level='standard',
            framed=framed,
        )
        error = None
    except (ValueError, KeyError, IndexError) as exc:
        error = str(exc) or type(exc).__name__
    finally:
        audio_outbox.commit_capture = real
    return dict(error=error, storage_calls=len(calls))


seal = {}
for name, change in SEAL_CASES.items():
    window = mutate(change)
    seal[name] = dict(
        first_sequence=window['first_sequence'],
        pcm=window['pcm'].hex(),
        frames=window['frames'],
        python_framed=python_commit(window, True),
        python_unframed=python_commit(window, False),
    )

print(json.dumps(dict(sample_rate=SEAL_RATE, buffer=fixtures, seal=seal), indent=2))
