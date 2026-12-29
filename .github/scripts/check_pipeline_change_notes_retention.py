#!/usr/bin/env python3
"""Cap the number of unreferenced Listen + Pusher pipeline change notes.

A note under backend/docs/listen_pusher_pipeline/changes/ is *referenced* when its
filename or stem appears in any tracked file outside that directory (alert rules, the flag
registry, contracts, tests). Unreferenced notes are narrative only: their history
stays in git and in the PR that added them, and their contracts live in the
topic docs under backend/docs/listen_pusher_pipeline/ (index: listen_pusher_pipeline.mdx).

The check is deterministic: it counts unreferenced notes against a fixed cap and
never compares a note's date with the calendar, so it cannot start failing on its
own. It is diff-scoped: only a change that adds an unreferenced note while the
count exceeds the cap fails, so a change that adds no note never fails because
its base is over the cap. In a merge group or on main it only warns: main can reach
the cap after a pull request passed, and one such entry fails every group behind it.
Weekly retirement is a separate operation anchored to the newest filename date.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Iterable
from datetime import date, timedelta
from pathlib import Path

CHANGES_DIR = "backend/docs/listen_pusher_pipeline/changes"
NOTE_NAME = re.compile(r"^\d{4}-\d{2}-\d{2}-[A-Za-z0-9._-]+\.md$")
# One PCRE for every note-shaped name is ~8x faster than a fixed-string pattern per note.
NOTE_REFERENCE = r"[0-9]{4}-[0-9]{2}-[0-9]{2}-[A-Za-z0-9._-]+"
OPERATOR = re.compile(
    r"^\s*(?:#{1,6}\s+(?:operator|runbook|query)\b|operator:|(?:```|~~~)\s*(?:promql|sql|logql|mql)\b)",
    re.IGNORECASE | re.MULTILINE,
)
WARN_UNREFERENCED_NOTES = 200
MAX_UNREFERENCED_NOTES = 500


def citations(tokens: Iterable[str], names: set[str]) -> set[str]:
    # A sentence-ending period is not part of the citation.
    matches = set()
    for token in tokens:
        name = token.rstrip(".")
        if name in names:
            matches.add(name)
        if f"{name}.md" in names:
            matches.add(f"{name}.md")
    return matches


def list_notes(root: Path) -> list[str]:
    directory = root / CHANGES_DIR
    if not directory.is_dir():
        # Cone-mode sparse checkouts without backend/ have no notes to judge.
        return []
    return sorted(path.name for path in directory.iterdir() if path.is_file() and NOTE_NAME.match(path.name))


def referenced_names(root: Path, notes: Iterable[str]) -> set[str]:
    """Return the note filenames that appear in tracked files outside CHANGES_DIR."""
    names = set(notes)
    if not names:
        return set()
    result = subprocess.run(
        ["git", "grep", "--no-color", "-I", "-h", "-o", "-P", NOTE_REFERENCE, "--", ".", f":(exclude){CHANGES_DIR}"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode not in (0, 1):
        raise RuntimeError(f"git grep failed ({result.returncode}): {result.stderr.strip()}")
    return citations(result.stdout.splitlines(), names)


def added_notes(root: Path, base: str, head: str) -> list[str]:
    """Note filenames the change adds under CHANGES_DIR (a rename counts as an add)."""
    output = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "--diff-filter=A", f"{base}...{head}", "--", CHANGES_DIR],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return sorted(name for name in (Path(line).name for line in output.splitlines()) if NOTE_NAME.match(name))


def unreferenced_notes(notes: Iterable[str], referenced: set[str]) -> list[str]:
    return sorted(name for name in notes if name not in referenced)


def expired_notes(root: Path, notes: list[str], referenced: set[str], days: int) -> list[str]:
    if not notes:
        return []
    dates = {name: date.fromisoformat(name[:10]) for name in notes}
    cutoff = max(dates.values()) - timedelta(days=days)
    names = set(notes)
    keep = set(referenced)
    links = {}
    for name in notes:
        body = (root / CHANGES_DIR / name).read_text(encoding="utf-8")
        if dates[name] >= cutoff or "operator" in name.lower() or OPERATOR.search(body):
            keep.add(name)
        links[name] = citations(re.findall(NOTE_REFERENCE, body), names)

    # Follow only surviving roots. An isolated cycle of expired notes can retire together.
    pending = list(keep)
    while pending:
        for target in links[pending.pop()] - keep:
            keep.add(target)
            pending.append(target)
    return sorted(names - keep)


def retire(root: Path, days: int, apply: bool, evidence_file: Path | None) -> None:
    notes = list_notes(root)
    retired = expired_notes(root, notes, referenced_names(root, notes), days)
    if apply:
        for name in retired:
            (root / CHANGES_DIR / name).unlink()
    if evidence_file:
        evidence_file.write_text(
            f"Retire {len(retired)} pipeline change notes more than {days} days older than "
            f"the newest note ({notes[-1][:10] if notes else 'none'}). "
            "Keep external references, operator notes and all citations reachable from surviving notes.\n\n"
            "## Product invariants affected: none\n\nUI-Evidence: none\nFailure-Class: none\n",
            encoding="utf-8",
        )
    print(json.dumps({"retired": retired}))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prune-expired", action="store_true")
    parser.add_argument("--days", type=int, default=14)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--evidence-file", type=Path)
    mode.add_argument("--base", help="diff base; only notes added since it are judged")
    parser.add_argument("--head", default="HEAD")
    args = parser.parse_args(argv)
    if args.days < 0 or (args.apply and not args.prune_expired):
        parser.error("use nonnegative --days and only --apply with --prune-expired")
    root = Path(
        subprocess.run(
            ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True
        ).stdout.strip()
    )
    sparse = subprocess.run(
        ["git", "config", "--bool", "core.sparseCheckout"], cwd=root, capture_output=True, text=True
    ).stdout.strip()
    if sparse == "true" or not (root / CHANGES_DIR).is_dir():
        # A sparse tree (Stage 1 of the PR funnel) cannot see references; the dense Hygiene run counts them.
        if args.prune_expired:
            parser.error("retirement requires a full checkout with pipeline change notes")
        print("pipeline change notes: skipped in a sparse checkout")
        return 0
    if args.prune_expired:
        retire(root, args.days, args.apply, args.evidence_file)
        return 0
    added = added_notes(root, args.base, args.head)
    if not added:
        print("pipeline change notes: this change adds no note; nothing to judge")
        return 0
    notes = list_notes(root)
    referenced = referenced_names(root, notes)
    unreferenced = unreferenced_notes(notes, referenced)
    count = len(unreferenced)
    print(f"pipeline change notes: {count} unreferenced of {len(notes)} (cap {MAX_UNREFERENCED_NOTES})")
    if count <= WARN_UNREFERENCED_NOTES or not set(added).intersection(unreferenced):
        return 0
    message = (
        f"This change adds unreferenced pipeline notes ({count} total, cap {MAX_UNREFERENCED_NOTES}). "
        "Review the weekly retirement PR or fold contracts into the owning topic docs."
    )
    if count <= MAX_UNREFERENCED_NOTES or os.environ.get("GITHUB_EVENT_NAME") in ("merge_group", "push"):
        print(f"::warning title=Pipeline change notes::{message}")
        return 0
    print(message, file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
