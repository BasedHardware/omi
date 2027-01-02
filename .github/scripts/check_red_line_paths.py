#!/usr/bin/env python3
"""Require a payment approval record and warn about DSAR export and notification copy changes."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path

PAYMENT = "backend/routers/payment.py"
APPROVAL = re.compile(r"David-Payment-Approval:[ \t]+https://[a-zA-Z0-9.-]+/[^\s<>]+")


@dataclass(frozen=True)
class RedLineRule:
    pattern: str
    category: str
    guidance: str


RED_LINE_RULES: tuple[RedLineRule, ...] = (
    RedLineRule(
        pattern=PAYMENT,
        category="payments / billing",
        guidance="Pricing, billing, or payment-router edits require explicit David approval before merge.",
    ),
    RedLineRule(
        pattern="backend/**/dsar_export*.py",
        category="DSAR / user data export",
        guidance="DSAR export changes affect user privacy/compliance; confirm review and deletion/export parity.",
    ),
    RedLineRule(
        pattern="backend/utils/notifications.py",
        category="bulk notification copy",
        guidance="Bulk notification copy changes are end-user-facing; confirm David approval for net-new copy.",
    ),
    RedLineRule(
        pattern="backend/utils/other/notifications.py",
        category="bulk notification copy",
        guidance="Bulk notification copy changes are end-user-facing; confirm David approval for net-new copy.",
    ),
    RedLineRule(
        pattern="backend/utils/notification_text.py",
        category="bulk notification copy",
        guidance="Bulk notification copy changes are end-user-facing; confirm David approval for net-new copy.",
    ),
    RedLineRule(
        pattern="backend/utils/llm/notifications.py",
        category="bulk notification copy",
        guidance="Bulk notification copy changes are end-user-facing; confirm David approval for net-new copy.",
    ),
    RedLineRule(
        pattern="backend/utils/llm/proactive_notification.py",
        category="bulk notification copy",
        guidance="Proactive notification copy changes are end-user-facing; confirm David approval for net-new copy.",
    ),
)


def _matches(path: str, pattern: str) -> bool:
    if "**" in pattern:
        prefix, _, suffix = pattern.partition("**/")
        return path.startswith(prefix) and fnmatch(Path(path).name, suffix)
    return fnmatch(path, pattern)


def match_red_line_paths(paths: list[str]) -> list[tuple[str, RedLineRule]]:
    hits: list[tuple[str, RedLineRule]] = []
    for path in paths:
        norm = path.strip()
        if not norm:
            continue
        for rule in RED_LINE_RULES:
            if _matches(norm, rule.pattern):
                hits.append((norm, rule))
                break
    return hits


def check_paths(paths: list[str], body: str) -> int:
    failed = False
    hits = match_red_line_paths(paths)
    if hits:
        print("RED-LINE PATH NOTICE: this PR edits high-sensitivity path(s):")
        for path, rule in hits:
            msg = f"RED-LINE ({rule.category}): {path} — {rule.guidance}"
            if path == PAYMENT and not any(APPROVAL.fullmatch(line.strip()) for line in body.splitlines()):
                print(
                    f"::error file={path}::{msg} Add this PR-body line with a link to David's recorded yes: "
                    "David-Payment-Approval: https://<host>/<approval> "
                    "This check only verifies a link is present. It cannot verify David wrote the approval."
                )
                failed = True
                continue
            print(f"::warning file={path}::{msg}")
            print(f"  - {msg}")
    else:
        print("Red-line path notice: no red-line paths touched.")
    return int(failed)


def check_queue(base: str, head: str) -> int:
    # Each first-parent merge has its own PR head. A later PR can undo a
    # payment edit, so checking only the net diff or the tail body is unsafe.
    parents = subprocess.check_output(
        ["git", "log", "--first-parent", "--format=%P", f"{base}..{head}", "--", PAYMENT], text=True
    )
    for line in parents.splitlines():
        if len(line.split()) != 2:
            print(f"::error file={PAYMENT}::Cannot identify the queued payment PR head.")
            return 1
        sha = line.split()[1]
        endpoint = f"repos/{os.environ['GITHUB_REPOSITORY']}/commits/{sha}/pulls"
        pages = json.loads(subprocess.check_output(["gh", "api", "--paginate", "--slurp", endpoint]))
        matches = [
            pr
            for page in pages
            for pr in page
            if pr["head"]["sha"] == sha and pr["base"]["ref"] == "main" and pr["state"] == "open"
        ]
        if len(matches) != 1:
            print(f"::error file={PAYMENT}::Cannot identify a unique open payment PR for {sha}.")
            return 1
        print(f"Checking payment approval for PR #{matches[0]['number']}")
        if check_paths([PAYMENT], matches[0]["body"] or ""):
            return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--changed-files", type=Path)
    source.add_argument("--merge-group", nargs=2, metavar=("BASE", "HEAD"))
    parser.add_argument("--pr-body-file", type=Path)
    args = parser.parse_args()
    if args.merge_group:
        return check_queue(*args.merge_group)
    paths = args.changed_files.read_text(encoding="utf-8").splitlines()
    body = args.pr_body_file.read_text(encoding="utf-8") if args.pr_body_file else ""
    return check_paths(paths, body)


if __name__ == "__main__":
    raise SystemExit(main())
