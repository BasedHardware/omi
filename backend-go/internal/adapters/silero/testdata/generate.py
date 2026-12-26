"""Generate Python Silero probabilities for the shared decoded PCM fixtures."""

import base64
import json
from pathlib import Path
import sys

import numpy as np

here = Path(__file__).resolve().parent
repo = here.parents[4]
sys.path.insert(0, str(repo / "backend"))
from utils.stt.local_vad import VAD_WINDOW_SAMPLES, make_fresh_state, run_vad_window


def main():
    opus_fixtures = here.parents[1] / "opusdec" / "testdata"
    expected = {}
    for name in (
        "silence_16k_20ms",
        "speech_16k_10ms",
        "speech_16k_fs320",
        "music_16k_mixed_durations",
        "speech_16k_packet_loss",
        "corrupt_then_valid_16k",
    ):
        frames = json.loads((opus_fixtures / f"{name}.json").read_text())["frames"]
        raw = b"".join(base64.b64decode(frame.get("out", "")) for frame in frames)
        samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768
        state, context = make_fresh_state()
        probabilities = []
        for start in range(0, len(samples) - VAD_WINDOW_SAMPLES + 1, VAD_WINDOW_SAMPLES):
            prob, state, context = run_vad_window(samples[start : start + VAD_WINDOW_SAMPLES], state, context)
            probabilities.append(prob)
        expected[name] = probabilities
    (here / "probabilities.json").write_text(json.dumps(expected, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
