#!/usr/bin/env python3
"""Emit a clear Hygiene red-line notice when a PR edits payment, DSAR export, or bulk notification copy paths."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path


@dataclass(frozen=True)
class RedLineRule:
    pattern: str
    category: str
    guidance: str


RED_LINE_RULES: tuple[RedLineRule, ...] = (
    RedLineRule(
        pattern="backend/routers/payment.py",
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--changed-files", required=True, type=Path)
    args = parser.parse_args()

    paths = args.changed_files.read_text(encoding="utf-8").splitlines()
    hits = match_red_line_paths(paths)
    if hits:
        print("RED-LINE PATH NOTICE: this PR edits high-sensitivity path(s):")
        for path, rule in hits:
            msg = f"RED-LINE ({rule.category}): {path} — {rule.guidance}"
            print(f"::warning file={path}::{msg}")
            print(f"  - {msg}")
    else:
        print("Red-line path notice: no red-line paths touched.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
