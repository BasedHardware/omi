#!/usr/bin/env python3
"""Count explicit deferred-work markers in repository text files."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

MARKERS = ("TO" "DO", "FIX" "ME", "HA" "CK")
# `(?<!\.)` keeps member accesses like Swift's `.todo` enum case (or `tags.todo`)
# from counting as deferred-work comment markers.
MARKER_RE = re.compile(r"(?<!\.)\b(" + "|".join(MARKERS) + r")\b", re.IGNORECASE)
TRACKING_ISSUE_RE = re.compile(r"(?:https://github\.com/[^/\s]+/[^/\s]+/(?:issues|pull)/\d+|(?<!\w)#\d+\b)")

EXCLUDED_DIR_NAMES = {
    ".build",
    ".dart_tool",
    ".git",
    ".next",
    ".pub-cache",
    "build",
    "DerivedData",
    "node_modules",
    "Pods",
    "target",
}

NORMALIZED_EXCLUDED_DIR_NAMES = {
    ".pio",
    "Generated",
    "generated",
    "vendor",
}

NORMALIZED_EXCLUDED_PREFIXES = (
    ".github/workflows/",
    "app/lib/l10n/",
    "omi/firmware/devkit/src/lib/opus-1.2.1/",
    "omi/firmware/omi/src/lib/core/lib/opus-1.2.1/",
)

NORMALIZED_EXCLUDED_SUFFIXES = (
    ".g.dart",
    ".gen.dart",
    "Package.resolved",
    "package-lock.json",
    "pubspec.lock",
)

NORMALIZED_EXCLUDED_FILES = {
    ".github/scripts/deferred-work-marker-count.py",
    "AGENTS.md",
    "CLAUDE.md",
    # Vendored BERT WordPiece vocabulary for the on-device tokenizer
    # (app/android/app/src/main/assets/vocab.txt). Line 20579 is the legitimate
    # token "hack", which comment_fragment() reads as a deferred-work marker
    # because a line whose first word matches MARKER_RE is treated as a comment.
    #
    # Excluded rather than fixed in the PR that vendors it, because the file
    # cannot be edited: its line index *is* the token id, so removing or
    # reordering a row silently renumbers every token after it and changes what
    # the tokenizer produces.
    "app/android/app/src/main/assets/vocab.txt",
    # Generated WordNet word table: "hack" is a dictionary word there, not a marker.
    "backend/utils/retrieval/search_thesaurus.txt",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="Repository root to scan.")
    parser.add_argument("--raw", action="store_true", help="Include generated, vendored, policy, and workflow files.")
    parser.add_argument("--changed-files", type=Path, help="File listing changed paths for the new-marker guard.")
    parser.add_argument("--base", help="Git base ref for the new-marker guard.")
    parser.add_argument("--check-new", action="store_true", help="Fail when an added marker lacks a tracking issue.")
    parser.add_argument(
        "--format",
        choices=("plain", "github-summary"),
        default="plain",
        help="Output format.",
    )
    return parser.parse_args()


def added_lines(base: str, path: str) -> list[tuple[int, str]]:
    exists_at_base = (
        subprocess.run(
            ["git", "cat-file", "-e", f"{base}:{path}"],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode
        == 0
    )
    tracked = (
        subprocess.run(
            ["git", "ls-files", "--error-unmatch", path],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode
        == 0
    )
    if not exists_at_base and not tracked:
        try:
            return list(enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1))
        except (OSError, UnicodeDecodeError):
            return []
    result = subprocess.run(
        ["git", "diff", "--unified=0", "--no-color", base, "--", path],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or f"git diff failed for {path}")
    return hunk_additions(result.stdout.splitlines())


# Paths git prints as they are in a diff header; it quotes the rest, and those are diffed one at a time.
PLAIN_PATH_RE = re.compile(r"[\w./@()\[\]+=,~-]+", re.ASCII)
PATHS_PER_DIFF = 500


def added_lines_by_path(base: str, paths: list[str]) -> dict[str, list[tuple[int, str]]]:
    """added_lines() for many files. One git process per file costs seconds each on a loaded machine."""
    tracked = set(
        subprocess.run(
            ["git", "ls-files", "-z"], check=True, stdout=subprocess.PIPE, encoding="utf-8", errors="surrogateescape"
        ).stdout.split("\0")
    )
    batch = [path for path in paths if path in tracked and PLAIN_PATH_RE.fullmatch(path)]
    additions = {path: added_lines(base, path) for path in set(paths) - set(batch)}
    for start in range(0, len(batch), PATHS_PER_DIFF):
        chunk = batch[start : start + PATHS_PER_DIFF]
        additions.update((path, []) for path in chunk)
        result = subprocess.run(
            ["git", "--literal-pathspecs", "diff", "--unified=0", "--no-color", "--no-renames"]
            + ["--no-ext-diff", "--src-prefix=a/", "--dst-prefix=b/", base, "--", *chunk],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
        )
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or "git diff failed for the changed files")
        for section in re.split(r"^diff --git ", result.stdout, flags=re.MULTILINE)[1:]:
            header, _, hunks = section.partition("\n@@")
            target = re.search(r"^\+\+\+ b/(.*)$", header, flags=re.MULTILINE)
            if target and hunks:
                additions[target.group(1)] = hunk_additions(("@@" + hunks).splitlines())
    return additions


def hunk_additions(lines: list[str]) -> list[tuple[int, str]]:
    additions: list[tuple[int, str]] = []
    head_line = 0
    for raw_line in lines:
        if raw_line.startswith("@@"):
            match = re.search(r"\+(\d+)(?:,(\d+))?", raw_line)
            head_line = int(match.group(1)) - 1 if match else 0
            continue
        if raw_line.startswith("+++"):
            continue
        if raw_line.startswith("+"):
            head_line += 1
            additions.append((head_line, raw_line[1:]))
        elif not raw_line.startswith("-") and head_line:
            head_line += 1
    return additions


def comment_fragment(line: str) -> str | None:
    """Return the comment portion of a line without treating strings as comments."""
    quote: str | None = None
    escaped = False
    index = 0
    while index < len(line):
        character = line[index]
        if quote:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == quote:
                quote = None
            index += 1
            continue
        if character in {"'", '"'}:
            quote = character
            index += 1
            continue
        for marker in ("<!--", "//", "#", "/*", "--"):
            if line.startswith(marker, index):
                return line[index + len(marker) :]
        index += 1

    stripped = line.lstrip()
    if MARKER_RE.match(stripped) or stripped.startswith("*"):
        return stripped
    return None


def marker_signature(line: str) -> str | None:
    """Return a whitespace-insensitive signature for an explicit deferred-work comment."""
    fragment = comment_fragment(line)
    if fragment is None or not MARKER_RE.search(fragment):
        return None
    return re.sub(r"\s+", " ", fragment.strip()).casefold()


def marker_counts_at_base(base: str, path: str) -> Counter[str]:
    result = subprocess.run(
        ["git", "show", f"{base}:{path}"],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        encoding="utf-8",
    )
    if result.returncode:
        return Counter()
    return Counter(signature for line in result.stdout.splitlines() if (signature := marker_signature(line)))


def new_marker_violations(additions: list[tuple[int, str]], existing_markers: Counter[str]) -> list[tuple[int, str]]:
    """Return added unowned markers after accounting for whitespace-only rewrites."""
    existing = Counter(existing_markers)
    violations: list[tuple[int, str]] = []
    for lineno, line in additions:
        signature = marker_signature(line)
        if signature is None or TRACKING_ISSUE_RE.search(line):
            continue
        if existing[signature]:
            existing[signature] -= 1
            continue
        violations.append((lineno, line))
    return violations


def check_new_markers(base: str, changed_files_path: Path) -> int:
    violations: list[str] = []
    paths = [
        path
        for path in changed_files_path.read_text(encoding="utf-8").splitlines()
        if path and not excluded_by_normalized_policy(path) and Path(path).is_file()
    ]
    try:
        additions_by_path = added_lines_by_path(base, paths)
    except (RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    for path in paths:
        additions = additions_by_path[path]
        if not any(marker_signature(line) is not None for _, line in additions):
            continue
        existing_markers = marker_counts_at_base(base, path)
        for lineno, line in new_marker_violations(additions, existing_markers):
            violations.append(f"{path}:{lineno}: {line.strip()}")
    if violations:
        print("FAIL: new deferred-work markers must reference a tracking issue (#123 or GitHub URL).")
        for violation in violations:
            print(f"  - {violation}")
        return 1
    print("OK: new deferred-work markers reference tracking issues.")
    return 0


def is_binary(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return b"\0" in handle.read(4096)
    except OSError:
        return True


def excluded_by_normalized_policy(relative_path: str) -> bool:
    if any(part in NORMALIZED_EXCLUDED_DIR_NAMES for part in Path(relative_path).parts):
        return True
    if relative_path in NORMALIZED_EXCLUDED_FILES:
        return True
    if relative_path.endswith(NORMALIZED_EXCLUDED_SUFFIXES):
        return True
    return relative_path.startswith(NORMALIZED_EXCLUDED_PREFIXES)


def iter_files(root: Path, raw: bool):
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        dirnames[:] = [name for name in dirnames if name not in EXCLUDED_DIR_NAMES]
        for filename in filenames:
            path = current / filename
            relative_path = path.relative_to(root).as_posix()
            if not raw and excluded_by_normalized_policy(relative_path):
                continue
            if is_binary(path):
                continue
            yield path, relative_path


def count_markers(root: Path, raw: bool) -> tuple[dict[str, int], dict[str, int]]:
    marker_counts = {marker: 0 for marker in MARKERS}
    file_counts: dict[str, int] = {}

    for path, relative_path in iter_files(root, raw):
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            try:
                text = path.read_text(encoding="latin-1")
            except OSError:
                continue
        except OSError:
            continue

        matches = MARKER_RE.findall(text)
        if not matches:
            continue

        file_counts[relative_path] = len(matches)
        for marker in matches:
            marker_counts[marker.upper()] += 1

    return marker_counts, file_counts


def print_plain(marker_counts: dict[str, int], file_counts: dict[str, int], raw: bool) -> None:
    label = "raw" if raw else "normalized"
    total = sum(marker_counts.values())
    print(f"{label} total: {total}")
    for marker in MARKERS:
        print(f"{marker}: {marker_counts[marker]}")
    print(f"files: {len(file_counts)}")


def print_github_summary(marker_counts: dict[str, int], file_counts: dict[str, int], raw: bool) -> None:
    label = "Raw" if raw else "Normalized"
    total = sum(marker_counts.values())
    print(f"### {label} deferred-work marker count")
    print()
    print("| Marker | Count |")
    print("| --- | ---: |")
    for marker in MARKERS:
        print(f"| `{marker}` | {marker_counts[marker]} |")
    print(f"| **Total** | **{total}** |")
    print()
    print(f"Files with markers: {len(file_counts)}")
    if not raw:
        print()
        print("Normalized count excludes generated, vendored, build, lock, policy, and workflow files.")


def main() -> int:
    args = parse_args()
    if args.check_new:
        if not args.changed_files or not args.base:
            print("FAIL: --check-new requires --changed-files and --base", file=sys.stderr)
            return 2
        return check_new_markers(args.base, args.changed_files)
    root = Path(args.root).resolve()
    marker_counts, file_counts = count_markers(root, args.raw)

    if args.format == "github-summary":
        print_github_summary(marker_counts, file_counts, args.raw)
    else:
        print_plain(marker_counts, file_counts, args.raw)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
