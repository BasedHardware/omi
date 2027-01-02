"""Validate contiguous window receipts and assemble a raw copy without overwriting."""
import hashlib
import json
import sys
from pathlib import Path


def assemble(folder, output, start, end):
    cursor = start
    digest = hashlib.sha256()
    longest = 0
    if end <= start or list(folder.glob("*.partial")):
        raise ValueError("invalid range or partial window")
    windows = sorted(folder.glob("*.json"))
    with output.open("xb") as dest:
        for path in windows:
            record = json.loads(path.read_text())
            data = path.with_suffix(".bin").read_bytes()
            if (
                record.get("error")
                or int(path.stem) != cursor
                or int(record["start"]) != cursor
                or int(record["end"]) != end
                or int(record["before"]) != start
                or int(record["after"]) != start
                or not 0 < record["stopMs"] < 1500
                or not data
                or len(data) != record["count"] * 444
            ):
                raise ValueError(f"invalid window {path}")
            longest = max(longest, record["stopMs"])
            cursor += record["count"]
            dest.write(data)
            digest.update(data)
        if cursor != end:
            raise ValueError(f"incomplete range ending at {cursor}")
    print(f"{len(windows)} windows, max STOP {longest} ms, read fixed at {start}")
    print(f"{cursor-start} records, {output.stat().st_size} bytes, SHA-256 {digest.hexdigest()}")


if __name__ == "__main__":
    _, folder, output, start, end = sys.argv
    assemble(Path(folder), Path(output), int(start), int(end))
