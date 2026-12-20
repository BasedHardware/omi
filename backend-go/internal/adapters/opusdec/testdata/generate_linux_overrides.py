"""Generate Linux amd64 PCM offsets using the listend image's pinned libopus."""

import base64
import json
from pathlib import Path
import platform

import opuslib
from opuslib.api.info import get_version_string


def main():
    if platform.system() != "Linux" or platform.machine() != "x86_64" or get_version_string() != b"libopus 1.6.1":
        raise SystemExit("Run on Linux amd64 with the listend image's libopus 1.6.1")
    here = Path(__file__).resolve().parent
    manifest = json.loads((here / "manifest.json").read_text())
    overrides = {}
    for name in manifest["cases"]:
        case = json.loads((here / f"{name}.json").read_text())
        if case["decoder_codec"] != "opus":
            continue
        decoder = opuslib.Decoder(case["sample_rate"], 1)
        for i, frame in enumerate(case["frames"]):
            try:
                out = decoder.decode(base64.b64decode(frame["in"]), case["capacity"])
            except opuslib.OpusError as error:
                if error.code != frame["error"]:
                    raise
                continue
            if frame["error"]:
                raise RuntimeError(f"{name} frame {i}: expected failure {frame['error']}")
            if out != base64.b64decode(frame["out"]):
                overrides.setdefault(name, {})[i] = base64.b64encode(out).decode("ascii")
    (here / "linux_amd64.json").write_text(json.dumps(overrides, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
