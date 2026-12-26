#!/usr/bin/env python3
"""Fail when a PR title, body, commit message or added line publishes a company metric.

This repository is public, and GitHub keeps the edit history of a PR body, so a figure
that reaches it stays readable. Business results (revenue, churn, conversion, active
users, customer counts) belong in the private notes, never here.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

from check_prose_hold import _resolve_title

_MONEY = r"(?:US)?\\?\$\s?\d[\d,.]*\s?[kKmM]?"
_PERCENT = r"\d+(?:\.\d+)?\s?%"
_BIG = r"(?:\d{1,3}(?:,\d{3})+|\d{4,}|\d+(?:\.\d+)?[kKmM])"
_GAP = r"[^\n|.;]{0,30}?"

_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "revenue or profit",
        re.compile(
            rf"\b(?:MRR|ARR|LTV|ARPMAU|[Rr]evenue|[Nn]et profit|[Ss]oftware profit|[Ss]w profit)\b{_GAP}(?<![\w.]){_MONEY}"
        ),
    ),
    ("revenue or profit", re.compile(rf"{_MONEY}(?:/mo(?:nth)?)?\*{{0,2}}\s(?:of\s|in\s)?(?:MRR|ARR|LTV|revenue)\b")),
    ("revenue or profit", re.compile(r"\bmrr(?:_usd|Desktop|Mobile)?\b[`'\"]?\s?(?:=+|:|of|is|was)?\s?\$?\d{1,3}(?:,?\d{3})+", re.IGNORECASE)),
    (
        "churn, retention or conversion rate",
        re.compile(
            rf"(?:\bchurn(?:s|ed)?|(?:free|trial)[ -]?(?:→|->|to)[ -]?paid|\bpaid conversion|\bowners who pay)\b"
            rf"[^\n|.;,]{{0,30}}?(?<![\d.]){_PERCENT}",
            re.IGNORECASE,
        ),
    ),
    ("active users", re.compile(rf"\b(?:MAU|WAU|DAU)\b{_GAP}(?<![\w.-]){_BIG}\b")),
    ("active users", re.compile(rf"(?<![\w$.-]){_BIG}\s(?:\w+ )?(?:MAU|WAU|DAU)\b")),
    (
        "customer count",
        re.compile(
            rf"(?<![\w$#.-]){_BIG}\s(?:active |monthly |paid |current |renewing |owner )*"
            r"(?:payers|subscribers|signups|paying (?:users|customers|subscribers|accounts|(?:\w+ )?owners))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "customer count",
        re.compile(
            r"\b\d[\d,]*\s(?:of|out of)\s(?:\d{1,3}(?:,\d{3})+|\d{3,})\s(?:\w+[ -]){0,2}"
            r"(?:payers|subscribers|customers|viewers|readers|signups|trials|accounts)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "experiment result",
        re.compile(rf"{_PERCENT}\s(?:vs\.?|versus|against)\s(?:the\s)?(?:control|holdout)\b", re.IGNORECASE),
    ),
    ("customer count", re.compile(r"\bpaying_(?:subs|customers)\b[`'\"]?\s?(?:=+|:)?\s?\d[\d,]{2,}")),
)
_WAIVER = re.compile(r"(?im)^[ \t]*Company-Metrics:[ \t]*none[ \t]*--[ \t]*\S+")
# Synthetic figures live here by design: test data, prompt and eval examples, app strings.
_EXEMPT = re.compile(
    r"(^|/)(tests?|__tests__|Tests|evals?|testing|fixtures|test_fixtures|l10n|node_modules)/"
    r"|(^|/)test_[^/]+$|[._](test|spec)\.|prompts?\.|check_company_metrics\.py$"
)


def find_metrics(text: str) -> list[tuple[int, str]]:
    """Return (line number, kind) for each line that states a company metric."""
    return [
        (number, kind)
        for number, line in enumerate(text.splitlines(), 1)
        for kind in dict.fromkeys(kind for kind, pattern in _PATTERNS if pattern.search(line))
    ]


def added_lines(diff: str) -> list[tuple[str, int, str]]:
    """Return (path, line number, text) for the added lines of a -U0 diff."""
    result: list[tuple[str, int, str]] = []
    path, number, in_hunk = "", 0, False
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            path, in_hunk = "", False
        elif not in_hunk and line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else ""
        elif line.startswith("@@ "):
            number, in_hunk = int(line.split("+", 1)[1].split(" ", 1)[0].split(",")[0]), True
        elif in_hunk and line.startswith("+"):
            result.append((path, number, line[1:]))
            number += 1
    return result


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True, errors="replace").stdout


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--pr-body-file", type=Path, required=True)
    args = parser.parse_args()

    body = args.pr_body_file.read_text(encoding="utf-8") if args.pr_body_file.is_file() else ""
    if _WAIVER.search(body):
        print("Company-metrics guard waived in the PR body.")
        return 0

    # Locations only: CI logs are public too.
    hits = [f"PR title: {kind}" for _, kind in find_metrics(_resolve_title(None))]
    hits += [f"PR body line {number}: {kind}" for number, kind in find_metrics(body)]
    commits = _git("log", "--no-merges", "--format=%h%x00%B%x01", f"{args.base}..{args.head}")
    for record in commits.split("\x01"):
        sha, _, message = record.strip().partition("\x00")
        hits += [f"commit {sha} message line {number}: {kind}" for number, kind in find_metrics(message)]
    for path, number, text in added_lines(_git("diff", "-U0", "--no-color", f"{args.base}...{args.head}")):
        if path and not _EXEMPT.search(path):
            hits += [f"{path}:{number}: {kind}" for _, kind in find_metrics(text)]

    if hits:
        print("FAIL: this public PR states company metrics:", file=sys.stderr)
        for hit in hits:
            print(f"  - {hit}", file=sys.stderr)
        print(
            "Move the figures to private notes. For a commit message, reword the commit. If a PR body already\n"
            "showed them, also delete its old revisions (body header, 'edited' menu).\n"
            "Not a real figure? Add a PR body line `Company-Metrics: none -- <reason>`.",
            file=sys.stderr,
        )
        return 1
    print("Company-metrics guard passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
