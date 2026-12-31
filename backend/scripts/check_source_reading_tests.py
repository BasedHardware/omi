#!/usr/bin/env python3
"""Cap how many backend unit test files read source text instead of running it.

A test that greps or parses production source passes when the text matches, not
when the behavior is right, and it fails on harmless edits. The existing ones
stay. This cap only stops the count from growing: it may be lowered, never
raised. The match is by spelling, so a test that reads its own temporary output
with ``Path.read_text`` counts too; parse that output or use ``open`` instead.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
UNIT_TESTS = Path("backend/tests/unit")
PATTERN = re.compile(rb"read_text\(|ast\.parse\(|inspect\.getsource\(")
CAP = 814
CAP_LINE = re.compile(r"^CAP = (\d+)$", re.MULTILINE)


def source_reading_tests(root: Path) -> list[str]:
    return sorted(
        path.relative_to(root).as_posix()
        for path in (root / UNIT_TESTS).rglob("*.py")
        if PATTERN.search(path.read_bytes())
    )


def cap_at(root: Path, ref: str) -> int | None:
    """The cap committed at *ref*, or None before this check existed there."""
    path = Path(__file__).resolve().relative_to(REPOSITORY_ROOT).as_posix()
    shown = subprocess.run(["git", "show", f"{ref}:{path}"], cwd=root, capture_output=True, text=True, encoding="utf-8")
    match = CAP_LINE.search(shown.stdout) if shown.returncode == 0 else None
    return int(match.group(1)) if match else None


def problems(count: int, cap: int, base_cap: int | None) -> list[str]:
    found = []
    if count > cap:
        found.append(
            f"{count} backend unit test files read source text; the cap is {cap}. "
            "Call the production code and assert on what it does, or convert an existing source-reading test."
        )
    if base_cap is not None and cap > base_cap:
        found.append(f"CAP rose from {base_cap} to {cap}; it may only go down.")
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, help="Revision whose cap must not be exceeded")
    args = parser.parse_args()
    count = len(source_reading_tests(REPOSITORY_ROOT))
    found = problems(count, CAP, cap_at(REPOSITORY_ROOT, args.base))
    for problem in found:
        print(f"FAIL: {problem}", file=sys.stderr)
    if found:
        return 1
    print(f"OK: {count} source-reading backend unit test files (cap {CAP}).")
    if count < CAP:
        print(f"Lower CAP in {Path(__file__).name} to {count} to keep this gain.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
