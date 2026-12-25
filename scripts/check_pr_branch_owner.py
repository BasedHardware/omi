#!/usr/bin/env python3
"""Pre-push guard: one owner per open PR branch.

Agents pushed onto PR branches another agent owned and onto PRs sitting in the
merge queue, which ejects them and voids review verdicts (#29304 took three
foreign pushes overnight). Before a push, this asks GitHub, in one bounded
GraphQL call per pushed branch, whether an open PR exists for it, and refuses
the push when:

* the PR is in the merge queue, or
* the PR body carries a `BRANCH_FROZEN: <reason>` line, or
* the PR body's last `OWNER:` / `PR_OWNER:` line names an owner that does not
  match the caller (`OMI_PR_OWNER`, `T3CODE_THREAD_ID` or `MULTICA_AGENT_ID`).

`OMI_ALLOW_FOREIGN_PR_PUSH="<reason>"` overrides every refusal; the reason is
required and logged to `<git-common-dir>/omi-pr-owner-override.log`.

The guard fails open: no `gh`, no auth, offline, a timeout, a non-GitHub remote
or an unexpected answer prints one warning at most and allows the push.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence

DEFAULT_BRANCHES = {"main", "master"}
GH_TIMEOUT_S = 2.0
OVERRIDE_ENV = "OMI_ALLOW_FOREIGN_PR_PUSH"
IDENTITY_ENVS = ("OMI_PR_OWNER", "T3CODE_THREAD_ID", "MULTICA_AGENT_ID")
MIN_IDENTITY_LEN = 6

QUERY = """
query($owner: String!, $name: String!, $branch: String!) {
  repository(owner: $owner, name: $name) {
    pullRequests(headRefName: $branch, states: OPEN, first: 5) {
      nodes { number url body isCrossRepository mergeQueueEntry { state } }
    }
  }
}
"""

MARKER_RE = re.compile(r"^[ \t>*`-]*(OWNER|PR_OWNER|BRANCH_FROZEN):[ \t]*(.*?)[ \t`]*$", re.MULTILINE)
REMOTE_RE = re.compile(r"github\.com[:/]+([^/\s]+)/([^/\s]+?)(?:\.git)?/?$")

Runner = Callable[[Sequence[str]], Optional[str]]


def run_gh(args: Sequence[str]) -> Optional[str]:
    """Run gh; return stdout, or None on any failure (the caller fails open)."""
    try:
        result = subprocess.run(
            ["gh", *args],
            capture_output=True,
            text=True,
            timeout=GH_TIMEOUT_S,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def parse_repo(remote_url: str) -> Optional[tuple[str, str]]:
    match = REMOTE_RE.search(remote_url.strip())
    return (match.group(1), match.group(2)) if match else None


def pushed_branches(stdin_text: str) -> list[str]:
    branches = []
    for line in stdin_text.splitlines():
        parts = line.split()
        if len(parts) != 4:
            continue
        remote_ref = parts[2]
        if not remote_ref.startswith("refs/heads/"):
            continue
        branch = remote_ref[len("refs/heads/") :]
        if branch not in DEFAULT_BRANCHES and branch not in branches:
            branches.append(branch)
    return branches


def caller_identities(env: Mapping[str, str]) -> list[str]:
    return [env[name].strip() for name in IDENTITY_ENVS if len(env.get(name, "").strip()) >= MIN_IDENTITY_LEN]


def owner_matches(owner: str, identities: Sequence[str]) -> bool:
    return any(owner == identity or identity in owner for identity in identities)


def refusal(pr: Mapping, env: Mapping[str, str]) -> Optional[str]:
    """Why this push onto `pr` must not happen, or None when it may."""
    if pr.get("mergeQueueEntry"):
        return "it is in the merge queue; a push ejects it. Comment on the PR instead"
    owner = None
    for key, value in MARKER_RE.findall(pr.get("body") or ""):
        if key == "BRANCH_FROZEN":
            return f"its body declares BRANCH_FROZEN: {value or '(no reason given)'}"
        owner = value.split()[0] if value.split() else None
    if owner is None:
        return None
    identities = caller_identities(env)
    if owner_matches(owner, identities):
        return None
    caller = ", ".join(identities) or "none (set OMI_PR_OWNER)"
    return f"its body declares OWNER: {owner}, and this caller's identity is {caller}"


def log_override(log_path: Optional[Path], branch: str, pr: Mapping, why: str, reason: str) -> None:
    if log_path is None:
        return
    entry = {
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "branch": branch,
        "pr": pr.get("number"),
        "refused_because": why,
        "override_reason": reason,
    }
    try:
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")
    except OSError:
        pass


def check(
    remote_url: str,
    stdin_text: str,
    env: Mapping[str, str],
    gh: Runner = run_gh,
    log_path: Optional[Path] = None,
    err=sys.stderr,
) -> int:
    repo = parse_repo(remote_url)
    branches = pushed_branches(stdin_text)
    if repo is None or not branches:
        return 0
    owner, name = repo
    failed = 0
    for branch in branches:
        out = gh(
            [
                "api", "graphql",
                "-f", f"query={QUERY}",
                "-F", f"owner={owner}",
                "-F", f"name={name}",
                "-F", f"branch={branch}",
            ]
        )
        try:
            nodes = json.loads(out)["data"]["repository"]["pullRequests"]["nodes"]
        except (TypeError, ValueError, KeyError):
            print(f"warning: PR owner guard could not ask GitHub about {branch}; allowing the push.", file=err)
            continue
        for pr in nodes or []:
            if pr.get("isCrossRepository"):
                continue
            why = refusal(pr, env)
            if why is None:
                continue
            override = env.get(OVERRIDE_ENV)
            if override is not None and override.strip():
                print(f"PR owner guard: override for #{pr.get('number')} ({why}): {override.strip()}", file=err)
                log_override(log_path, branch, pr, why, override.strip())
                continue
            failed = 1
            print(f"FAIL: refusing to push {branch}: PR #{pr.get('number')} {pr.get('url', '')}", file=err)
            print(f"  because {why}.", file=err)
            if override is not None:
                print(f"  {OVERRIDE_ENV} is set but empty; it needs a reason.", file=err)
            hint = " or set OMI_PR_OWNER to the declared owner" if "OWNER:" in why else ""
            print(
                f"  If this push is an agreed handoff or the owner's own, rerun with "
                f'{OVERRIDE_ENV}="<reason>" (logged){hint}.',
                file=err,
            )
    return failed


def main(argv: Sequence[str]) -> int:
    remote_url = argv[2] if len(argv) > 2 else ""
    stdin_text = sys.stdin.read()
    log_path = None
    try:
        common = subprocess.run(
            ["git", "rev-parse", "--git-common-dir"], capture_output=True, text=True, timeout=5
        ).stdout.strip()
        if common:
            log_path = Path(common).resolve() / "omi-pr-owner-override.log"
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        return check(remote_url, stdin_text, os.environ, log_path=log_path)
    except Exception as error:  # A guard bug must never lock a push out.
        print(f"warning: PR owner guard failed ({error!r}); allowing the push.", file=sys.stderr)
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
