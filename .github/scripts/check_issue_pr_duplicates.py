#!/usr/bin/env python3
"""One open PR per Multica issue: fail a PR whose issue key already has an older open PR by the same author.

A second open PR for one issue splits review and deadlocks the ship stage, which refuses to merge while an
issue has more than one open linked PR (SCA-5294: four open PRs since 2026-11-28; SCA-8351: 29 PRs opened
on 2026-12-11). Push to the existing PR's branch instead, or say why the split is deliberate.

Replacing an older PR needs a second step: closing that PR sends no event to this one, so after closing it,
push to this PR or edit its body to re-run this check (PR Metadata / Duplicate PR check).
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

ISSUE_KEY = re.compile(r"\bSCA-[0-9]+\b", re.I)
SPLIT = re.compile(r"^[ \t]*ISSUE_PR_SPLIT:[ \t]*\S", re.M)
# PRs opened before this check existed keep their split; it applies to new PRs only.
CUTOFF = "2026-12-12T00:00:00Z"


def keys(pr):
    return {key.upper() for key in ISSUE_KEY.findall(f"{pr['title']} {pr['head']['ref']}")}


def get_page(url, token):
    """One page, with three tries for the transient answers pr_metadata.py also retries."""
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}",
                                                   "Accept": "application/vnd.github+json"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except (urllib.error.URLError, TimeoutError) as error:
            transient = not isinstance(error, urllib.error.HTTPError) or error.code in (500, 502, 503, 504)
            if not transient or attempt == 2:
                raise SystemExit(f"could not list open PRs: {error}; re-run the PR Metadata job")
            time.sleep(2 * (attempt + 1))


def open_prs(repo, token):
    rows, page = [], 1
    while True:
        batch = get_page(f"https://api.github.com/repos/{repo}/pulls?state=open&per_page=100&page={page}", token)
        rows += batch
        if len(batch) < 100:
            return rows
        page += 1


def conflicts(pr, others):
    """Older open PRs by the same author that name one of this PR's issue keys."""
    mine = keys(pr)
    if not mine or pr["created_at"] < CUTOFF or SPLIT.search(pr.get("body") or ""):
        return []
    found = []
    for other in others:
        if (other["number"] == pr["number"] or other["user"]["login"] != pr["user"]["login"]
                or (other["created_at"], other["number"]) > (pr["created_at"], pr["number"])):
            continue
        for key in sorted(mine & keys(other)):
            found.append((key, other["number"], other["head"]["ref"]))
    return sorted(found)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--event-file", default=os.environ.get("GITHUB_EVENT_PATH"))
    parser.add_argument("--open-prs-file", help="JSON list of open PRs (tests); default: read the GitHub API")
    args = parser.parse_args()
    with open(args.event_file, encoding="utf-8") as handle:
        pr = json.load(handle)["pull_request"]
    if args.open_prs_file:
        with open(args.open_prs_file, encoding="utf-8") as handle:
            others = json.load(handle)
    else:
        repo, token = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"]
        # A re-run replays the original event payload; read the PR as it is now, so a body edit counts.
        pr = get_page(f"https://api.github.com/repos/{repo}/pulls/{pr['number']}", token)
        others = open_prs(repo, token)
    found = conflicts(pr, others)
    if not found:
        print(f"OK: no older open PR shares an issue key with #{pr['number']}")
        return 0
    for key, number, branch in found:
        print(f"{key} already has open PR #{number} (branch {branch}).", file=sys.stderr)
    print("Push this change to that PR's branch. If this PR replaces it, close #N, then push to this PR or "
          "edit its body: closing #N sends no event to this PR, and this check only re-runs on an event on "
          "this PR (PR Metadata / Duplicate PR check). If the split is deliberate (a D5 or risk boundary), "
          "add a body line `ISSUE_PR_SPLIT: <why>`: that body edit also re-runs this check.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
