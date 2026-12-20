#!/usr/bin/env python3
"""Reject pull requests whose head branch lives in the maintainers' personal fork.

On 2026-12-11 an agent opened #28091-#28104 from branches on the public fork
`Git-on-my-level/omi`. Fork PRs skip the internal-only CI lanes, so #28091
merged and broke `main` until #29087. Internal work belongs on BasedHardware/omi
branches and security fixes in the private omi-ghsa-* advisory repositories.

External contributors' forks are untouched: only the names in BLOCKED_HEAD_REPOS
fail. This is a hygiene guard, not a security boundary, so a head repository
that cannot be determined passes with a warning.

CI reads the head repository from the pull_request event payload
($GITHUB_EVENT_PATH). Locally it asks `gh pr view` about the current branch.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

BLOCKED_HEAD_REPOS = frozenset({"git-on-my-level/omi"})
GH_TIMEOUT_SECONDS = 20


class LookupFailed(RuntimeError):
    """The head repository could not be determined."""


def head_repo_from_event(event_path: Path) -> str | None:
    """Head repository full name, or None when the event is not a pull request."""
    try:
        event = json.loads(event_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise LookupFailed(f"could not read GitHub event payload {event_path}: {exc}") from exc
    pull_request = event.get("pull_request") if isinstance(event, dict) else None
    if not isinstance(pull_request, dict):
        return None
    repo = (pull_request.get("head") or {}).get("repo")
    full_name = repo.get("full_name") if isinstance(repo, dict) else None
    if not isinstance(full_name, str) or not full_name:
        raise LookupFailed("pull_request event has no head repository (deleted fork?)")
    return full_name


def head_repo_from_gh() -> str | None:
    """Head repository of the current branch's PR, or None when the branch has no PR."""
    try:
        result = subprocess.run(
            ["gh", "pr", "view", "--json", "headRepository,headRepositoryOwner"],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=GH_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise LookupFailed(f"gh pr view failed: {exc}") from exc
    if result.returncode:
        detail = result.stderr.strip()
        if "no pull requests found" in detail.lower():
            return None
        raise LookupFailed(f"gh pr view failed: {detail or f'exit {result.returncode}'}")
    try:
        payload = json.loads(result.stdout)
        owner = payload["headRepositoryOwner"]["login"]
        name = payload["headRepository"]["name"]
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        raise LookupFailed(f"gh pr view returned no head repository: {exc}") from exc
    return f"{owner}/{name}"


def resolve_head_repo(env: dict[str, str]) -> str | None:
    event_path = env.get("GITHUB_EVENT_PATH", "")
    if event_path:
        return head_repo_from_event(Path(event_path))
    if env.get("GITHUB_ACTIONS") == "true":
        raise LookupFailed("GITHUB_EVENT_PATH is not set")
    return head_repo_from_gh()


def main(env: dict[str, str] | None = None) -> int:
    env = dict(os.environ) if env is None else env
    try:
        head_repo = resolve_head_repo(env)
    except LookupFailed as exc:
        print(f"::warning::pr-head-repo: {exc}; head repository unknown, not blocking.")
        return 0
    if head_repo is None:
        print("pr-head-repo: no pull request for this run; nothing to check.")
        return 0
    if head_repo.lower() in BLOCKED_HEAD_REPOS:
        print(
            f"::error::pr-head-repo: this PR's head branch is in {head_repo}, a maintainer's personal fork. "
            "Fork PRs skip internal CI. Push the branch to BasedHardware/omi and open the PR from there; "
            "security fixes go to the private omi-ghsa-* advisory repositories, never a public fork."
        )
        return 1
    print(f"pr-head-repo: head repository {head_repo} is allowed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
