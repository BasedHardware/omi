#!/usr/bin/env python3
"""Ratchet on loose Swift files directly under Desktop/Sources/.

Issue #8848: the desktop app had ~100+ `.swift` files sitting in the
`Sources/` root instead of feature directories. New code should land in a
feature folder (e.g. `Onboarding/`, `MainWindow/`) so module boundaries stay
obvious and future SPM carve-outs stay mechanical.

This gate FAILS when:
  - any `desktop/macos/Desktop/Sources/<name>.swift` (depth 1) is added relative
    to the merge base with `--base` (default origin/main), even if another root
    file was deleted in the same change; existing root files stay legal; or
  - the count of root files rises above the pinned baseline. The baseline may
    only shrink — after organizing files into directories, lower BASELINE in
    the same commit.

Wiring:
  - CI and pre-push: `.github/checks-manifest.yaml` id `desktop-sources-root-layout`.
  - Manually: python3 desktop/macos/scripts/check-sources-root-layout.py
  - Show offenders: ... --print
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

# Pinned baseline — loose root-level Swift files. MAY ONLY DECREASE.
BASELINE = 93

SOURCES_ROOT = "desktop/macos/Desktop/Sources"

FEATURE_DIR_GUIDANCE = (
    "Place new desktop Swift sources in a feature directory under "
    f"{SOURCES_ROOT}/ (Onboarding/, MainWindow/, Chat/, ...), never the root. "
    "Enforced by desktop/macos/scripts/check-sources-root-layout.py."
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--root",
        default=None,
        help="Repository root (default: inferred from this script's location).",
    )
    parser.add_argument(
        "--base",
        default="origin/main",
        help="Ref whose merge base with HEAD defines pre-existing root files (default: origin/main).",
    )
    parser.add_argument(
        "--print",
        dest="print_offenders",
        action="store_true",
        help="Print the current count and every offending path, then exit 0.",
    )
    return parser.parse_args()


def repo_root(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit).resolve()
    return Path(__file__).resolve().parents[3]


def scan(root: Path) -> list[str]:
    sources = root / SOURCES_ROOT
    return sorted(
        path.relative_to(root).as_posix()
        for path in sources.glob("*.swift")
        if path.is_file()
    )


def is_root_swift(path: str) -> bool:
    parent, _, name = path.rpartition("/")
    return parent == SOURCES_ROOT and name.endswith(".swift")


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True, encoding="utf-8"
    ).stdout


def added_root_files(root: Path, base: str) -> list[str] | None:
    """Root Swift files added since merge-base(base, HEAD), including uncommitted
    and untracked files. Renames count as additions. None when the base cannot be resolved."""
    try:
        merge_base = git(root, "merge-base", base, "HEAD").strip()
        added = git(
            root, "diff", "--name-only", "--no-renames", "--diff-filter=A", merge_base, "--", SOURCES_ROOT
        )
        untracked = git(root, "ls-files", "--others", "--exclude-standard", "--", SOURCES_ROOT)
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None
    return sorted({path for path in (added + untracked).splitlines() if is_root_swift(path)})


def main() -> int:
    args = parse_args()
    root = repo_root(args.root)
    offenders = scan(root)
    count = len(offenders)

    if args.print_offenders:
        for relative in offenders:
            print(relative)
        print(f"\nloose Sources-root Swift files: {count} (baseline {BASELINE})")
        return 0

    added = added_root_files(root, args.base)
    if added is None:
        print(
            f"NOTE: cannot resolve merge base with {args.base}; only the count ceiling was checked.",
            file=sys.stderr,
        )
    elif added:
        print("FAIL: new Swift files added directly under the Sources root:", file=sys.stderr)
        for relative in added:
            print(f"  {relative}", file=sys.stderr)
        print(FEATURE_DIR_GUIDANCE, file=sys.stderr)
        return 1

    if count > BASELINE:
        print(
            f"FAIL: loose Sources-root Swift files rose to {count} (baseline {BASELINE}).",
            file=sys.stderr,
        )
        print(FEATURE_DIR_GUIDANCE, file=sys.stderr)
        print(
            "Offenders: python3 desktop/macos/scripts/check-sources-root-layout.py --print",
            file=sys.stderr,
        )
        return 1

    if count < BASELINE:
        print(
            f"NOTE: loose Sources-root Swift files dropped to {count} "
            f"(baseline {BASELINE}). Lower BASELINE to {count} in "
            "check-sources-root-layout.py to ratchet the gain."
        )
        return 0

    print(f"OK: loose Sources-root Swift files at baseline ({count}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
