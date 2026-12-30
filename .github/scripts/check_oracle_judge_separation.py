#!/usr/bin/env python3
"""Refuse a PR that edits both the Go parity judge and the Go code it judges (SCA-10339).

The porting agent must not be able to weaken the comparator in the same change as the handler or
adapter being ported. The judge is the shared comparison code only: per-route replay tests and
recorded corpora are how a port adds coverage, so they stay free to travel with their handler.
"""

from __future__ import annotations

import argparse
from pathlib import Path

REPLAY = "backend-go/cmd/apidreplay/"
JUDGE_FILES = frozenset(
    {
        "backend-go/parity/port_goldens/snapshot.py",
        "backend-go/parity/port_goldens/test_harness.py",
        # apidreplay is test-only; these are its shared comparators and coverage gate.
        *(
            f"{REPLAY}{name}_test.go"
            for name in (
                "coverage",
                "memory_wire",
                "replay",
                "replay_helpers",
                "state",
                "state_values",
                "store_fault",
            )
        ),
    }
)
JUDGED_ROOTS = ("backend-go/internal/api/", "backend-go/internal/adapters/")


def is_judge(path: str) -> bool:
    # A non-test Go file in the replay package can only be harness code.
    return path in JUDGE_FILES or (path.startswith(REPLAY) and path.endswith(".go") and not path.endswith("_test.go"))


def is_judged(path: str) -> bool:
    return path.startswith(JUDGED_ROOTS) and path.endswith(".go") and not path.endswith("_test.go")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--changed-files", required=True, type=Path)
    args = parser.parse_args(argv)
    paths = args.changed_files.read_text(encoding="utf-8").split()
    judge = [path for path in paths if is_judge(path)]
    judged = [path for path in paths if is_judged(path)]
    if not (judge and judged):
        print("Oracle judge separation: OK.")
        return 0
    print("FAIL: this PR edits the Go parity judge and the Go code it judges.")
    for label, found in (("judge", judge), ("judged", judged)):
        for path in found:
            print(f"  {label}: {path}")
    print("Land the comparator change in its own PR first, then the handler or adapter change.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
