#!/usr/bin/env python3
"""Cap the number of unreferenced Listen + Pusher pipeline change notes.

A note under backend/docs/listen_pusher_pipeline/changes/ is *referenced* when its
filename appears in any tracked file outside that directory (alert rules, the flag
registry, contracts, tests). Unreferenced notes are narrative only: their history
stays in git and in the PR that added them, and their contracts live in the
topic docs under backend/docs/listen_pusher_pipeline/ (index: listen_pusher_pipeline.mdx).

The check is deterministic: it counts unreferenced notes against a fixed cap and
never compares a note's date with the calendar, so it cannot start failing on its
own. When the count exceeds the cap it fails and prints the exact `git rm` command
for the oldest unreferenced notes, enough to bring the count down to PRUNE_TO.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from collections.abc import Iterable
from pathlib import Path

CHANGES_DIR = "backend/docs/listen_pusher_pipeline/changes"
NOTE_NAME = re.compile(r"^\d{4}-\d{2}-\d{2}-[A-Za-z0-9._-]+\.md$")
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
    names = list(notes)
    if not names:
        return set()
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt") as patterns:
        patterns.write("\n".join(names) + "\n")
        patterns.flush()
        result = subprocess.run(
            [
                "git",
                "grep",
                "--no-color",
                "-h",
                "-o",
                "-F",
                "-f",
                patterns.name,
                "--",
                ".",
                f":(exclude){CHANGES_DIR}",
            ],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
    if result.returncode not in (0, 1):
        raise RuntimeError(f"git grep failed ({result.returncode}): {result.stderr.strip()}")
    found = {line.strip() for line in result.stdout.splitlines() if line.strip()}
    return found & set(names)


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
    del argv
    root = Path(
        subprocess.run(
            ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True
        ).stdout.strip()
    )
    if not (root / CHANGES_DIR).is_dir():
        print(f"pipeline change notes: skipped; {CHANGES_DIR} is not in this checkout")
        return 0
    notes = list_notes(root)
    unreferenced = unreferenced_notes(notes, referenced_names(root, notes))
    to_prune = notes_to_prune(unreferenced)
    if not to_prune:
        print(
            f"pipeline change notes: {len(unreferenced)} unreferenced of {len(notes)} "
            f"(cap {MAX_UNREFERENCED_NOTES})"
        )
        return 0
    print(
        f"pipeline change notes: {len(unreferenced)} unreferenced notes exceed the cap of "
        f"{MAX_UNREFERENCED_NOTES}. Delete the {len(to_prune)} oldest (down to {PRUNE_TO}); "
        "fold any contract they still carry into the owning topic doc under "
        "backend/docs/listen_pusher_pipeline/ first:",
        file=sys.stderr,
    )
    print(prune_command(to_prune), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
