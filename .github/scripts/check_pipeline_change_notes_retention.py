#!/usr/bin/env python3
"""Cap the number of unreferenced Listen + Pusher pipeline change notes.

A note under backend/docs/listen_pusher_pipeline/changes/ is *referenced* when its
filename appears in any tracked file outside that directory (alert rules, the flag
registry, contracts, tests). Unreferenced notes are narrative only: their history
stays in git and in the PR that added them, and their contracts live in the
topic docs under backend/docs/listen_pusher_pipeline/ (index: listen_pusher_pipeline.mdx).

The check is deterministic: it counts unreferenced notes against a fixed cap and
never compares a note's date with the calendar, so it cannot start failing on its
own. It is diff-scoped: only a change that adds an unreferenced note while the
count exceeds the cap fails, so a change that adds no note never fails because
its base is over the cap. In a merge group or on main it only warns: main can reach
the cap after a pull request passed, and one such entry fails every group behind it.
A failure prints the exact `git rm` command for the
oldest unreferenced notes, enough to bring the count down to PRUNE_TO.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

CHANGES_DIR = "backend/docs/listen_pusher_pipeline/changes"
NOTE_NAME = re.compile(r"^\d{4}-\d{2}-\d{2}-[A-Za-z0-9._-]+\.md$")
# One PCRE for every note-shaped name is ~8x faster than a fixed-string pattern per note.
NOTE_REFERENCE = r"[0-9]{4}-[0-9]{2}-[0-9]{2}-[A-Za-z0-9._-]+\.md"
# 2026-12-09 prune left 136 unreferenced notes; about 12 new notes land a day.
MAX_UNREFERENCED_NOTES = 200
# Pruning in batches keeps every new-note PR from having to delete one old note.
PRUNE_TO = 150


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
    return {line.strip() for line in result.stdout.splitlines()} & names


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


def notes_to_prune(unreferenced: list[str], cap: int = MAX_UNREFERENCED_NOTES, prune_to: int = PRUNE_TO) -> list[str]:
    """Return the oldest unreferenced notes to delete, or [] when within the cap."""
    ordered = sorted(unreferenced)
    if len(ordered) <= cap:
        return []
    return ordered[: len(ordered) - prune_to]


def prune_command(names: list[str]) -> str:
    paths = " \\\n  ".join(f"{CHANGES_DIR}/{name}" for name in names)
    return f"git rm \\\n  {paths}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", required=True, help="diff base; only notes added since it are judged")
    parser.add_argument("--head", default="HEAD")
    args = parser.parse_args(argv)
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
        print("pipeline change notes: skipped in a sparse checkout")
        return 0
    added = added_notes(root, args.base, args.head)
    if not added:
        print("pipeline change notes: this change adds no note; nothing to judge")
        return 0
    notes = list_notes(root)
    referenced = referenced_names(root, notes)
    unreferenced = unreferenced_notes(notes, referenced)
    to_prune = notes_to_prune(unreferenced)
    new_unreferenced = [name for name in added if name not in referenced]
    if not to_prune or not new_unreferenced:
        print(
            f"pipeline change notes: {len(unreferenced)} unreferenced of {len(notes)} "
            f"(cap {MAX_UNREFERENCED_NOTES})"
        )
        return 0
    print(
        f"pipeline change notes: this change adds {len(new_unreferenced)} unreferenced note(s) while "
        f"{len(unreferenced)} unreferenced notes exceed the cap of {MAX_UNREFERENCED_NOTES}. "
        f"Delete the {len(to_prune)} oldest (down to {PRUNE_TO}); "
        "fold any contract they still carry into the owning topic doc under "
        "backend/docs/listen_pusher_pipeline/ first:",
        file=sys.stderr,
    )
    print(prune_command(to_prune), file=sys.stderr)
    if os.environ.get("GITHUB_EVENT_NAME") in ("merge_group", "push"):
        print("::warning title=Pipeline change notes over the cap::Prune the oldest notes in the next pull request.")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
