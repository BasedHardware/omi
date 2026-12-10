#!/usr/bin/env python3
"""Limit the scope of UI evidence in a pull request's Git diff."""

import argparse
import os
import subprocess
import sys

EVIDENCE_ROOT = ".agent-artifacts/ui-evidence/"
MAX_CHANGED_FILES = 50


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, help="Base ref for the PR diff")
    args = parser.parse_args()
    if not args.base:
        parser.error("--base must identify the PR base")

    # --no-renames keeps records as status/path pairs. Rename records are three
    # fields, which this parser does not read. NUL delimiters preserve filenames
    # with newlines or other special characters.
    # Pure deletion-only diffs (changed_files == 0) may prune multiple archived
    # directories; any PR that adds, modifies, or moves evidence stays under the
    # single-directory cap across all touched slugs (including deletions).
    diff = subprocess.check_output(
        ["git", "diff", "--name-status", "-z", "--no-renames", "--end-of-options", f"{args.base}...HEAD", "--", EVIDENCE_ROOT]
    )
    fields = diff.split(b"\0")[:-1]
    slugs = set()
    changed_files = 0
    for status, path in zip(fields[::2], fields[1::2], strict=True):
        relative = os.fsdecode(path).removeprefix(EVIDENCE_ROOT)
        slug, separator, _ = relative.partition("/")
        if separator:
            slugs.add(slug)
        if status != b"D":
            changed_files += 1

    problems = []
    if changed_files > 0 and len(slugs) > 1:
        directories = ", ".join(repr(slug) for slug in sorted(slugs))
        problems.append(f"touches {len(slugs)} top-level evidence directories (limit 1): {directories}")
    if changed_files > MAX_CHANGED_FILES:
        problems.append(f"adds or modifies {changed_files} evidence files (limit {MAX_CHANGED_FILES})")
    if not problems:
        return 0

    for problem in problems:
        print(f"UI evidence: PR {problem}.", file=sys.stderr)
    print(
        f"Remove unrelated {EVIDENCE_ROOT} history from the PR branch. "
        "Keep only this PR's evidence in one directory and within the file limit.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
