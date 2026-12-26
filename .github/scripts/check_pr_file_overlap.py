#!/usr/bin/env python3
"""Advisory Hygiene guard: warn when another open non-draft PR overlaps on files or ticket ID (Class 6).

Emits GitHub Actions `::warning::` annotations whenever another open non-draft PR:
  1. Touches >=3 identical non-generated files as this PR, OR
  2. Carries the same `SCA-NNNN` ticket ID (in title, branch name, or explicit metadata line).

This guard is intentionally non-blocking (always exits 0) and fails-open on GitHub API
errors, timeouts, or missing credentials so local preflight and CI never stall on API hiccups.
Stdlib-only; no third-party dependencies.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

DEFAULT_MIN_OVERLAP = 3
DEFAULT_API_TIMEOUT_SECONDS = 15
ISSUE_KEY_RE = re.compile(r"\bSCA-[0-9]+\b", re.IGNORECASE)
EXPLICIT_TICKET_LINE_RE = re.compile(
    r"^[ \t]*(?:Ticket|Issue|Multica|Fixes|Closes|Refs)[ \t]*:[ \t]*(.+)$",
    re.IGNORECASE | re.MULTILINE,
)

# Generated artifacts, lockfiles, and auto-rendered manifests excluded from the
# non-generated file-overlap count so unrelated PRs do not collide on churn.
GENERATED_BASENAMES = frozenset(
    {
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "bun.lock",
        "bun.lockb",
        "pubspec.lock",
        "Podfile.lock",
        "Package.resolved",
        "go.sum",
        "uv.lock",
        "Cargo.lock",
    }
)

GENERATED_PATTERNS = (
    "*.g.dart",
    "*.freezed.dart",
    "*.pb.dart",
    "*.pb.go",
    "*.pb.py",
    "*_pb2.py",
    "*_pb2.pyi",
    "*.generated.*",
    "*/generated/*",
    "generated/*",
    "app/lib/l10n/app_localizations*.dart",
    "backend/deploy/runtime_env.yaml",
    "backend/pylock*.toml",
    "*/openapi*.json",
    "openapi*.json",
)

GRAPHQL_OPEN_PRS_QUERY = """
query($owner: String!, $name: String!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    pullRequests(states: OPEN, first: 100, after: $cursor, orderBy: {field: UPDATED_AT, direction: DESC}) {
      pageInfo {
        hasNextPage
        endCursor
      }
      nodes {
        number
        title
        headRefName
        isDraft
        url
        body
        files(first: 100) {
          nodes {
            path
          }
        }
      }
    }
  }
}
"""


@dataclass(frozen=True)
class OpenPR:
    number: int
    title: str
    head_ref: str
    is_draft: bool
    files: tuple[str, ...]
    url: str = ""
    ticket_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class OverlapCollision:
    pr_number: int
    head_ref: str
    title: str
    url: str
    shared_files: tuple[str, ...]
    shared_tickets: tuple[str, ...]


def normalize_path(path: str) -> str:
    return path.strip().replace("\\", "/").lstrip("./")


def is_generated_path(path: str) -> bool:
    norm = normalize_path(path)
    if not norm:
        return True
    basename = norm.rsplit("/", 1)[-1]
    if basename in GENERATED_BASENAMES:
        return True
    return any(fnmatch.fnmatchcase(norm, pattern) for pattern in GENERATED_PATTERNS)


def extract_ticket_ids(title: str = "", head_ref: str = "", body: str = "") -> set[str]:
    found = {m.upper() for m in ISSUE_KEY_RE.findall(f"{title} {head_ref}")}
    if body:
        for line_match in EXPLICIT_TICKET_LINE_RE.finditer(body):
            found.update(m.upper() for m in ISSUE_KEY_RE.findall(line_match.group(1)))
    return found


def normalize_open_pr(raw: Mapping[str, Any]) -> OpenPR:
    number = int(raw["number"])
    title = str(raw.get("title") or "")
    head_ref = str(raw.get("head_ref") or raw.get("headRefName") or (raw.get("head") or {}).get("ref") or "")
    is_draft = bool(raw.get("isDraft") if "isDraft" in raw else raw.get("draft", False))
    url = str(raw.get("url") or raw.get("html_url") or "")
    body = str(raw.get("body") or "")

    raw_files = raw.get("files") or ()
    if isinstance(raw_files, Mapping):
        raw_files = raw_files.get("nodes") or ()
    files: list[str] = []
    for item in raw_files:
        if isinstance(item, str):
            norm = normalize_path(item)
            if norm:
                files.append(norm)
        elif isinstance(item, Mapping):
            path = normalize_path(str(item.get("path") or item.get("filename") or ""))
            if path:
                files.append(path)

    explicit_tickets = {str(t).upper() for t in (raw.get("ticket_ids") or ()) if t}
    tickets = sorted(explicit_tickets | extract_ticket_ids(title=title, head_ref=head_ref, body=body))

    return OpenPR(
        number=number,
        title=title,
        head_ref=head_ref,
        is_draft=is_draft,
        files=tuple(sorted(set(files))),
        url=url,
        ticket_ids=tuple(tickets),
    )


def find_overlaps(
    current_files: Iterable[str],
    open_prs: Iterable[OpenPR],
    *,
    current_pr_number: int | None = None,
    current_head_ref: str = "",
    current_tickets: Iterable[str] = (),
    min_overlap: int = DEFAULT_MIN_OVERLAP,
) -> list[OverlapCollision]:
    my_files = {normalize_path(p) for p in current_files if not is_generated_path(p)}
    my_tickets = {str(t).upper() for t in current_tickets if t}

    collisions: list[OverlapCollision] = []
    for other in open_prs:
        if other.is_draft:
            continue
        if current_pr_number and other.number == current_pr_number:
            continue
        if not current_pr_number and current_head_ref and other.head_ref == current_head_ref:
            continue

        other_files = {p for p in other.files if not is_generated_path(p)}
        shared_files = tuple(sorted(my_files & other_files))
        shared_tickets = tuple(sorted(my_tickets & set(other.ticket_ids)))

        if len(shared_files) >= min_overlap or shared_tickets:
            collisions.append(
                OverlapCollision(
                    pr_number=other.number,
                    head_ref=other.head_ref,
                    title=other.title,
                    url=other.url,
                    shared_files=shared_files,
                    shared_tickets=shared_tickets,
                )
            )

    collisions.sort(key=lambda c: c.pr_number)
    return collisions


def format_warning(collision: OverlapCollision, *, max_files_shown: int = 10) -> str:
    parts: list[str] = []
    if collision.shared_tickets:
        parts.append(f"shares ticket ID(s) {', '.join(collision.shared_tickets)}")
    if collision.shared_files:
        shown = list(collision.shared_files[:max_files_shown])
        extra = len(collision.shared_files) - len(shown)
        file_list = ", ".join(shown) + (f" (+{extra} more)" if extra > 0 else "")
        parts.append(f"touches {len(collision.shared_files)} identical non-generated file(s): {file_list}")
    detail = " and ".join(parts)
    ref_label = f" ({collision.head_ref})" if collision.head_ref else ""
    return (
        f"::warning title=PR overlap with #{collision.pr_number}::"
        f"Open non-draft PR #{collision.pr_number}{ref_label} {detail}. "
        "Coordinate or consolidate to avoid merge conflicts and split review."
    )


def fetch_open_prs_graphql(
    repo: str,
    token: str,
    *,
    timeout: int = DEFAULT_API_TIMEOUT_SECONDS,
    max_pages: int = 3,
) -> list[OpenPR]:
    if "/" not in repo:
        raise ValueError(f"invalid repository name: {repo!r}")
    owner, name = repo.split("/", 1)
    prs: list[OpenPR] = []
    cursor: str | None = None

    for _ in range(max_pages):
        payload = json.dumps(
            {
                "query": GRAPHQL_OPEN_PRS_QUERY,
                "variables": {"owner": owner, "name": name, "cursor": cursor},
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            "https://api.github.com/graphql",
            data=payload,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/vnd.github+json",
                "User-Agent": "omi-pr-file-overlap-guard",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        if body.get("errors"):
            raise RuntimeError(f"GraphQL errors: {body['errors'][0].get('message', 'unknown')}")
        conn = ((body.get("data") or {}).get("repository") or {}).get("pullRequests") or {}
        for node in conn.get("nodes") or ():
            if isinstance(node, Mapping):
                prs.append(normalize_open_pr(node))
        page_info = conn.get("pageInfo") or {}
        if not page_info.get("hasNextPage") or not page_info.get("endCursor"):
            break
        cursor = str(page_info["endCursor"])

    return prs


def _git_current_branch() -> str:
    try:
        res = subprocess.run(
            ["git", "symbolic-ref", "--short", "-q", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        return res.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _git_changed_files(base: str, head: str) -> list[str]:
    try:
        res = subprocess.run(
            ["git", "diff", "--name-only", "--no-renames", f"{base}...{head}"],
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
        return [line.strip() for line in res.stdout.splitlines() if line.strip()]
    except (OSError, subprocess.SubprocessError):
        return []


def _load_event_pr(event_file: str | None) -> Mapping[str, Any]:
    if not event_file:
        return {}
    path = Path(event_file)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    pr = data.get("pull_request")
    return pr if isinstance(pr, Mapping) else {}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--changed-files", help="newline-separated file listing changed paths in this PR")
    parser.add_argument("--files", nargs="*", default=[], help="explicit list of changed file paths")
    parser.add_argument("--base", default="origin/main", help="git base ref fallback when --changed-files omitted")
    parser.add_argument("--head", default="HEAD", help="git head ref fallback when --changed-files omitted")
    parser.add_argument("--pr-number", type=int, default=None, help="current PR number (auto-read from event file)")
    parser.add_argument("--pr-title", default="", help="current PR title (auto-read from event file)")
    parser.add_argument("--head-ref", default="", help="current branch name (auto-read from event file or git)")
    parser.add_argument("--pr-body-file", help="optional PR body file for explicit Ticket:/Issue: lines")
    parser.add_argument("--ticket-id", action="append", default=[], help="explicit SCA-NNNN ticket ID (repeatable)")
    parser.add_argument("--event-file", default=os.environ.get("GITHUB_EVENT_PATH"), help="GitHub Actions event JSON")
    parser.add_argument("--open-prs-file", help="JSON list of open PRs for offline/test execution")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""), help="owner/name for live API lookup")
    parser.add_argument("--min-overlap", type=int, default=DEFAULT_MIN_OVERLAP, help="minimum shared non-generated files")
    parser.add_argument("--offline", action="store_true", help="skip live GitHub API lookup")
    parser.add_argument("--json", action="store_true", help="emit JSON report instead of plain summary")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    # 1. Resolve changed files
    files: list[str] = list(args.files)
    if args.changed_files:
        cf_path = Path(args.changed_files)
        if cf_path.is_file():
            files.extend(line.strip() for line in cf_path.read_text(encoding="utf-8").splitlines() if line.strip())
    if not files and not args.changed_files:
        files = _git_changed_files(args.base, args.head)

    # 2. Resolve current PR metadata
    event_pr = _load_event_pr(args.event_file)
    pr_number = args.pr_number if args.pr_number is not None else event_pr.get("number")
    pr_title = args.pr_title or str(event_pr.get("title") or "")
    head_ref = (
        args.head_ref
        or str((event_pr.get("head") or {}).get("ref") or "")
        or os.environ.get("GITHUB_HEAD_REF", "")
        or _git_current_branch()
    )
    pr_body = ""
    if args.pr_body_file and Path(args.pr_body_file).is_file():
        pr_body = Path(args.pr_body_file).read_text(encoding="utf-8", errors="replace")
    elif event_pr.get("body"):
        pr_body = str(event_pr.get("body") or "")

    tickets = extract_ticket_ids(title=pr_title, head_ref=head_ref, body=pr_body)
    tickets.update(t.upper() for t in args.ticket_id if ISSUE_KEY_RE.fullmatch(t.strip()))

    # 3. Load open PRs (fixture file OR live GraphQL API with strict fail-open)
    open_prs: list[OpenPR] = []
    source = "fixture"
    if args.open_prs_file:
        try:
            raw_list = json.loads(Path(args.open_prs_file).read_text(encoding="utf-8"))
            if isinstance(raw_list, list):
                open_prs = [normalize_open_pr(item) for item in raw_list if isinstance(item, Mapping)]
        except (OSError, ValueError, KeyError) as exc:
            print(f"INFO: PR file-overlap check skipped (could not read open-prs fixture: {exc})")
            return 0
    else:
        source = "live"
        token = os.environ.get("GITHUB_TOKEN", "").strip()
        repo = args.repo.strip()
        if args.offline or not token or not repo:
            if args.json:
                print(json.dumps({"status": "skipped", "reason": "offline_or_no_github_api_context", "collisions": []}))
            else:
                print("OK: PR file-overlap check skipped (local/offline mode without GitHub API context)")
            return 0
        try:
            open_prs = fetch_open_prs_graphql(repo, token)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, RuntimeError) as exc:
            # Advisory & fail-open: never stall CI on GitHub API hiccups.
            if args.json:
                print(json.dumps({"status": "fail_open", "error": str(exc), "collisions": []}))
            else:
                print(f"::notice title=PR overlap check skipped::GitHub API lookup failed ({exc}); continuing (fail-open).")
            return 0

    collisions = find_overlaps(
        files,
        open_prs,
        current_pr_number=int(pr_number) if pr_number is not None else None,
        current_head_ref=head_ref,
        current_tickets=tickets,
        min_overlap=max(1, args.min_overlap),
    )

    if args.json:
        print(
            json.dumps(
                {
                    "status": "warn" if collisions else "ok",
                    "source": source,
                    "current_pr_number": pr_number,
                    "current_head_ref": head_ref,
                    "current_tickets": sorted(tickets),
                    "collisions": [
                        {
                            "pr_number": c.pr_number,
                            "head_ref": c.head_ref,
                            "title": c.title,
                            "url": c.url,
                            "shared_files": list(c.shared_files),
                            "shared_tickets": list(c.shared_tickets),
                        }
                        for c in collisions
                    ],
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 0

    if not collisions:
        print(f"OK: no open non-draft PR overlaps on >={args.min_overlap} non-generated files or shared SCA ticket IDs.")
        return 0

    for collision in collisions:
        print(format_warning(collision))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
