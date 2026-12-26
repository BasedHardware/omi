#!/usr/bin/env python3
"""Budget the Listen + Pusher pipeline docs and keep every anchor into them resolving.

backend/docs/listen_pusher_pipeline.mdx grew from 40 KB to 773 KB in three months
because it was the only place to write and nothing limited it. On 2026-12-09 it
was split into a small index plus topic docs under
backend/docs/listen_pusher_pipeline/. This check keeps that shape:

1. Index budget: the index stays within INDEX_BUDGET.
2. Topic budgets: every topic doc has a TOPIC_BUDGETS row and stays within it; a
   row without a file fails too. Budgets ratchet down, never up.
   A budget is enforced in two bands (`--mode`, default from GITHUB_EVENT_NAME):
   - `pr` (local pre-push and pull_request): 95 % of each budget. Two PRs that each
     fit can overflow a doc once the merge queue composes them; the 5 % they leave
     makes that rarer. It is headroom, not a guarantee: large additions to one doc
     can still sum past the budget and fail the merge group.
   - `hard-cap` (merge_group, push, and scheduled or manual runs on main): exactly 100 %.
3. Index completeness: the index links every topic doc, and every relative link
   in the index resolves.
4. Anchors resolve: every `listen_pusher_pipeline.mdx#x` or
   `listen_pusher_pipeline/<topic>.md#x` in a tracked file names a heading in that
   doc, and so does every markdown link from the index, a topic doc or a change
   note into the index or a topic doc.
5. Relative links in topic docs resolve to tracked paths.

The check reads only the working tree and the git index: deterministic, no calendar.
"""

from __future__ import annotations

import argparse
import os
import posixpath
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

INDEX = "backend/docs/listen_pusher_pipeline.mdx"
TOPIC_DIR = "backend/docs/listen_pusher_pipeline"
CHANGES_DIR = f"{TOPIC_DIR}/changes"

# (max_lines, max_bytes). Ratchet down; never up.
INDEX_BUDGET = (900, 60_000)
# Set at the 2026-12-09 split: size plus 5 %, rounded up to 50 lines / 5,000 bytes.
TOPIC_BUDGETS: dict[str, tuple[int, int]] = {
    "audio-custody-and-playback.md": (450, 30_000),
    "audio-timeline-v2.md": (1050, 80_000),
    "batch-pipeline.md": (1100, 75_000),
    "conversation-lifecycle.md": (1500, 100_000),
    "conversations-v3.md": (400, 35_000),
    "deleted-copies.md": (100, 10_000),
    "entitlement-and-caps.md": (400, 30_000),
    "live-listen.md": (1100, 85_000),
    "observability.md": (450, 35_000),
    "record-admission.md": (1300, 95_000),
    "record-seal-and-scheduling.md": (650, 45_000),
    "refactor-integration-history.md": (350, 25_000),
    "speakers.md": (1300, 95_000),
    "sync-and-recovery.md": (1500, 105_000),
}

# PRs and local pre-push stop here; the rest is the merge queue's composition buffer.
PR_HEADROOM_PERCENT = 95
PR_EVENTS = {"", "pull_request"}  # "" is a laptop: no GITHUB_EVENT_NAME

# Files that quote broken anchors on purpose (this checker and its fixtures).
SELF = {".github/scripts/check_pipeline_docs.py", ".github/scripts/test_check_pipeline_docs.py"}

BUDGET_HINT = (
    "Move rollout narrative to a dated note under backend/docs/listen_pusher_pipeline/changes/, "
    "or split the topic into a new topic doc with its own budget row. Never raise a budget."
)
BUFFER_HINT = (
    f"PRs and local pre-push stop at {PR_HEADROOM_PERCENT} % of a budget: the last {100 - PR_HEADROOM_PERCENT} % is the "
    "merge-queue composition buffer, room for other queued PRs that grow the same doc. "
    "Trim this doc before pushing: collapse duplicated prose, or move rollout narrative to a linked runbook or a dated note "
    "under backend/docs/listen_pusher_pipeline/changes/. Never raise a budget."
)

FENCE = re.compile(r"^\s*(```|~~~)")
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
MD_LINK = re.compile(r"\]\(([^)\s]+)\)")
TEXT_ANCHOR = re.compile(r"listen_pusher_pipeline(?:\.mdx|/([a-z0-9][a-z0-9-]*)\.md)#([A-Za-z0-9_-]+)")
GREP_PATTERN = r"listen_pusher_pipeline(\.mdx|/[a-z0-9-]+\.md)#"


def slugify(text: str) -> str:
    """GitHub-style heading slug: link text kept, punctuation dropped, spaces to hyphens."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = text.replace("`", "").strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def heading_slugs(text: str) -> set[str]:
    slugs: set[str] = set()
    seen: Counter[str] = Counter()
    in_fence = False
    for line in text.splitlines():
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = HEADING.match(line)
        if not match:
            continue
        base = slugify(match.group(2))
        slugs.add(base if seen[base] == 0 else f"{base}-{seen[base]}")
        seen[base] += 1
    return slugs


def links(text: str) -> list[tuple[int, str]]:
    """Markdown link targets outside code fences, with 1-based line numbers."""
    found = []
    in_fence = False
    for number, line in enumerate(text.splitlines(), 1):
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence:
            found.extend((number, target) for target in MD_LINK.findall(line))
    return found


def measure(data: bytes) -> tuple[int, int]:
    return data.count(b"\n") + (0 if data.endswith(b"\n") or not data else 1), len(data)


def ceiling(cap: int, percent: int) -> int:
    return cap * percent // 100


def budget_errors(path: str, data: bytes, budget: tuple[int, int], percent: int = 100) -> list[str]:
    errors = []
    for used, cap, unit in zip(measure(data), budget, ("lines", "bytes")):
        limit = ceiling(cap, percent)
        if used > cap:
            errors.append(f"{path}: {used} {unit} exceeds budget of {cap} by {used - cap}. {BUDGET_HINT}")
        elif used > limit:
            errors.append(
                f"{path}: {used} {unit} exceeds the {percent} % PR ceiling of {limit} by {used - limit} "
                f"(budget {cap}). {BUFFER_HINT}"
            )
    return errors


def tracked_paths(root: Path) -> set[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=root, capture_output=True, text=True, check=True
    ).stdout
    files = {entry for entry in out.split("\0") if entry}
    dirs = {posixpath.dirname(f) for f in files}
    while True:
        parents = {posixpath.dirname(d) for d in dirs} - dirs
        if not parents:
            break
        dirs |= parents
    return files | dirs


def grep_anchor_lines(root: Path) -> list[tuple[str, int, str]]:
    result = subprocess.run(
        ["git", "grep", "-n", "-I", "--no-color", "-E", GREP_PATTERN],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode not in (0, 1):
        raise RuntimeError(f"git grep failed ({result.returncode}): {result.stderr.strip()}")
    hits = []
    for line in result.stdout.splitlines():
        path, number, text = line.split(":", 2)
        hits.append((path, int(number), text))
    return hits


class Docs:
    def __init__(self, root: Path) -> None:
        self.root = root
        self._slugs: dict[str, set[str] | None] = {}

    def slugs(self, rel: str) -> set[str] | None:
        if rel not in self._slugs:
            path = self.root / rel
            self._slugs[rel] = heading_slugs(path.read_text(encoding="utf-8")) if path.is_file() else None
        return self._slugs[rel]


def is_pipeline_doc(rel: str) -> bool:
    return rel == INDEX or (posixpath.dirname(rel) == TOPIC_DIR and rel.endswith(".md"))


def check_link(source: str, number: int, target: str, docs: Docs, tracked: set[str]) -> list[str]:
    if re.match(r"^[a-z][a-z0-9+.-]*:", target) or target.startswith("/"):
        return []
    path, _, fragment = target.partition("#")
    resolved = source if not path else posixpath.normpath(posixpath.join(posixpath.dirname(source), path))
    if path and resolved not in tracked:
        return [f"{source}:{number}: link target {target} does not resolve to a tracked path"]
    if fragment and is_pipeline_doc(resolved):
        slugs = docs.slugs(resolved)
        if slugs is not None and fragment not in slugs:
            return [f"{source}:{number}: anchor #{fragment} is not a heading in {resolved}"]
    return []


def check(root: Path, percent: int = 100) -> list[str]:
    errors: list[str] = []
    tracked = tracked_paths(root)
    docs = Docs(root)
    topic_dir = root / TOPIC_DIR
    topics = sorted(p.name for p in topic_dir.glob("*.md"))

    # 1. index budget
    index_path = root / INDEX
    if not index_path.is_file():
        return [f"{INDEX}: missing"]
    index_text = index_path.read_text(encoding="utf-8")
    errors += budget_errors(INDEX, index_path.read_bytes(), INDEX_BUDGET, percent)

    # 2. topic budgets
    for name in topics:
        rel = f"{TOPIC_DIR}/{name}"
        budget = TOPIC_BUDGETS.get(name)
        if budget is None:
            errors.append(
                f"{rel}: no TOPIC_BUDGETS row in .github/scripts/check_pipeline_docs.py; a new topic needs a "
                "deliberate budget (its size plus 5 %)"
            )
            continue
        errors += budget_errors(rel, (topic_dir / name).read_bytes(), budget, percent)
    for name in sorted(set(TOPIC_BUDGETS) - set(topics)):
        errors.append(f"{TOPIC_DIR}/{name}: TOPIC_BUDGETS row has no file; delete the row")

    # 3. index completeness + index links
    index_links = links(index_text)
    linked = {
        posixpath.normpath(posixpath.join(posixpath.dirname(INDEX), target.partition("#")[0]))
        for _, target in index_links
        if target.partition("#")[0]
    }
    for name in topics:
        if f"{TOPIC_DIR}/{name}" not in linked:
            errors.append(f"{INDEX}: does not link topic doc {TOPIC_DIR}/{name}; add it to 'Where things are'")
    for number, target in index_links:
        errors += check_link(INDEX, number, target, docs, tracked)

    # 5. relative links in topic docs (and their anchors into pipeline docs)
    sources = [f"{TOPIC_DIR}/{name}" for name in topics]
    changes = root / CHANGES_DIR
    notes = sorted(f"{CHANGES_DIR}/{p.name}" for p in changes.glob("*.md")) if changes.is_dir() else []
    for source in sources:
        for number, target in links((root / source).read_text(encoding="utf-8")):
            errors += check_link(source, number, target, docs, tracked)
    # 4a. change-note links into pipeline docs (path existence is not this check's business)
    for source in notes:
        for number, target in links((root / source).read_text(encoding="utf-8")):
            path, _, fragment = target.partition("#")
            if not path or not fragment or re.match(r"^[a-z][a-z0-9+.-]*:", target):
                continue
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(source), path))
            if is_pipeline_doc(resolved):
                errors += check_link(source, number, target, docs, tracked)

    # 4b. textual anchors anywhere in tracked files
    for path, number, text in grep_anchor_lines(root):
        if path in SELF:
            continue
        for match in TEXT_ANCHOR.finditer(text):
            topic, fragment = match.group(1), match.group(2)
            rel = INDEX if topic is None else f"{TOPIC_DIR}/{topic}.md"
            slugs = docs.slugs(rel)
            if slugs is None:
                errors.append(f"{path}:{number}: {match.group(0)} names a pipeline doc that does not exist")
            elif fragment not in slugs:
                errors.append(f"{path}:{number}: anchor #{fragment} is not a heading in {rel}")
    return sorted(set(errors))


def repo_root() -> Path:
    return Path(
        subprocess.run(
            ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True
        ).stdout.strip()
    )


def default_mode(event: str | None) -> str:
    """A PR or a laptop leaves the buffer free; every other event checks a tree that may already use it."""
    return "pr" if (event or "") in PR_EVENTS else "hard-cap"


def parse_mode(argv: list[str] | None) -> str:
    parser = argparse.ArgumentParser(description="Budget and link check for the Listen + Pusher pipeline docs.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--mode",
        choices=("pr", "hard-cap"),
        default=default_mode(os.environ.get("GITHUB_EVENT_NAME")),
        help=f"pr: {PR_HEADROOM_PERCENT} %% of each budget; hard-cap: 100 %%. Default: pr locally and on pull_request, else hard-cap.",
    )
    group.add_argument("--strict-hard-cap", dest="mode", action="store_const", const="hard-cap", help="--mode hard-cap")
    return parser.parse_args(argv).mode


def main(argv: list[str] | None = None) -> int:
    mode = parse_mode(argv)
    percent = PR_HEADROOM_PERCENT if mode == "pr" else 100
    root = repo_root()
    if not (root / TOPIC_DIR).is_dir() or not fully_checked_out(root):
        print(f"pipeline docs: {TOPIC_DIR} is not fully checked out (sparse checkout); skipped")
        return 0
    errors = check(root, percent)
    if errors:
        print(f"pipeline docs check failed ({mode}, {percent} % of each budget):", file=sys.stderr)
        for error in errors:
            print(f"  {error}", file=sys.stderr)
        return 1
    size = (root / INDEX).stat().st_size
    print(
        f"pipeline docs: index {size} bytes (cap {INDEX_BUDGET[1]}), {len(TOPIC_BUDGETS)} topic docs within "
        f"{percent} % of budget ({mode})"
    )
    print(f"pipeline docs: least headroom {tightest_headroom(root)}")
    return 0


def fully_checked_out(root: Path) -> bool:
    """A sparse fast-tier checkout materializes only changed docs; Hygiene's full tree checks the rest."""
    out = subprocess.run(
        ["git", "ls-files", "-t", "--", INDEX, TOPIC_DIR], cwd=root, capture_output=True, text=True, check=True
    ).stdout
    return not any(line.startswith("S ") for line in out.splitlines())


def tightest_headroom(root: Path) -> str:
    """The topic doc closest to its byte cap: a merge from main can add more than this."""
    name = min(TOPIC_BUDGETS, key=lambda n: TOPIC_BUDGETS[n][1] - (root / TOPIC_DIR / n).stat().st_size)
    left = TOPIC_BUDGETS[name][1] - (root / TOPIC_DIR / name).stat().st_size
    return f"{TOPIC_DIR}/{name} has {left} bytes left of {TOPIC_BUDGETS[name][1]}"


if __name__ == "__main__":
    raise SystemExit(main())
