#!/usr/bin/env python3
"""Fail Hygiene when a PR title or body carries an unlifted prose hold marker."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

_FENCE_OPEN_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})")
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")

_HOLD_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("DO NOT MERGE", re.compile(r"\bDO\s+NOT\s+MERGE\b", re.IGNORECASE)),
    ("HOLD FOR DAVID", re.compile(r"\bHOLD\s+FOR\s+DAVID\b", re.IGNORECASE)),
    ("## Release hold", re.compile(r"(?im)^#{1,6}\s+Release\s+hold\b")),
)
_HOLD_LIFTED_RE = re.compile(r"(?im)^[ \t]*HOLD_LIFTED:[ \t]*\S+")


def _strip_fenced_blocks(text: str) -> str:
    kept: list[str] = []
    fence_char: str | None = None
    fence_len = 0
    for line in text.splitlines(keepends=True):
        if fence_char is None:
            match = _FENCE_OPEN_RE.match(line)
            if match:
                marker = match.group(1)
                fence_char = marker[0]
                fence_len = len(marker)
                continue
            kept.append(line)
        else:
            stripped = line.strip()
            if len(stripped) >= fence_len and set(stripped) == {fence_char}:
                fence_char = None
                fence_len = 0
    return "".join(kept)


def _strip_code(text: str) -> str:
    without_fences = _strip_fenced_blocks(text)
    return _INLINE_CODE_RE.sub("", without_fences)


def find_prose_holds(title: str, body: str) -> list[str]:
    """Return active prose-hold labels unless the body carries a HOLD_LIFTED: trailer."""
    body_prose = _strip_code(body)
    if _HOLD_LIFTED_RE.search(body_prose):
        return []
    title_prose = _strip_code(title)
    hits: list[str] = []
    for label, pattern in _HOLD_PATTERNS:
        if pattern.search(title_prose):
            hits.append(f"PR title contains {label!r}")
        elif pattern.search(body_prose):
            hits.append(f"PR body contains {label!r}")
    return hits


def _resolve_title(explicit_title: str | None) -> str:
    if explicit_title is not None:
        return explicit_title
    env_title = os.getenv("OMI_PR_TITLE")
    if env_title:
        return env_title
    event_path = os.getenv("GITHUB_EVENT_PATH")
    if event_path:
        try:
            payload = json.loads(Path(event_path).read_text(encoding="utf-8"))
            pr = payload.get("pull_request")
            if isinstance(pr, dict) and isinstance(pr.get("title"), str):
                return pr["title"]
        except (OSError, json.JSONDecodeError):
            pass
    return ""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pr-body-file", type=Path, required=True)
    parser.add_argument("--pr-title", default=None)
    args = parser.parse_args()

    body = args.pr_body_file.read_text(encoding="utf-8") if args.pr_body_file.is_file() else ""
    title = _resolve_title(args.pr_title)
    hits = find_prose_holds(title, body)
    if hits:
        print("FAIL: active prose hold detected on PR:", file=sys.stderr)
        for hit in hits:
            print(f"  - {hit}", file=sys.stderr)
        print(
            "Remove the hold marker or add a `HOLD_LIFTED: <reason/ref>` trailer line in the PR body.",
            file=sys.stderr,
        )
        return 1
    print("Prose-hold guard passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
