# Run from backend/ with the backend Python environment:
# PYTHONPATH=. python ../backend-go/internal/pushd/testdata/window/generate.py > ../backend-go/internal/pushd/testdata/window/golden.json
"""Build synthetic boundary fixtures with Python's append_window_run."""

import hashlib
import json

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
        checkpoint, stored = append_window_run(
            durable=True,
            sequence=sequence,
            buffer=buffer,
            audio_data=bytes([event["value"], 0]) * event["samples"],
            start=event["start"],
            budget=budget,
            gap_before=event["gap_before"],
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
print(json.dumps(fixtures, indent=2))
