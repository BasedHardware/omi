#!/usr/bin/env python3
"""Every external action a privileged job runs must be pinned to a full commit SHA.

WHY: a tag such as `google-github-actions/auth@v3` can be moved to other code at any time, and the next
run executes it with this repository's write token, cloud identity or secrets (2027-01-02 supply-chain
audit, W8D). A 40-hex commit SHA cannot be moved. Keep the tag as a trailing comment: `@<sha> # v3`.
A `docker://` action has the same problem and must name its image by `@sha256:` digest.

A job is privileged when it can mint an OIDC token (`id-token: write`), holds any other write permission,
or reads a secret (`secrets.*` or `secrets: inherit`), including through workflow-level permissions or env.
The local composite actions such a job calls run with the same identity, so their `uses:` lines count too.
Jobs that only read are not held to this rule.

Usage: check_action_pins.py [WORKFLOW ...]   (default: every .github/workflows/*.yml)
Exit 0 clean, 1 findings.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
PINNED = re.compile(r"@[0-9a-f]{40}$")
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
SECRET = re.compile(r"\bsecrets\s*[.\[]")


def load(path: Path) -> dict:
    return yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader) or {}


def privilege(doc: dict, job: dict) -> str | None:
    """Why this job is privileged, or None."""
    permissions = job.get("permissions", doc.get("permissions"))
    if permissions == "write-all":
        return "permissions: write-all"
    if isinstance(permissions, dict):
        for scope, level in permissions.items():
            if level not in ("read", "none"):
                return f"{scope}: {level}"
    if job.get("secrets") == "inherit" or SECRET.search(json.dumps([job, doc.get("env")])):
        return "reads secrets"
    return None


def action_file(uses: str, root: Path) -> Path | None:
    """The composite behind a local `uses:`, including a copy staged under a checkout prefix."""
    _, marker, name = uses.partition(".github/actions/")
    if not marker:
        return None
    return next(iter(sorted((root / ".github/actions" / name).glob("action.y*ml"))), None)


def unpinned(uses_lines: list[str], root: Path, where: str, seen: set[Path]) -> list[tuple[str, str]]:
    found = []
    for uses in uses_lines:
        if uses.startswith("docker://"):
            if not DIGEST.search(uses):
                found.append((where, uses))
            continue
        if not uses.startswith("./"):
            if not PINNED.search(uses):
                found.append((where, uses))
            continue
        path = action_file(uses, root)
        if path is None or path in seen:
            continue
        seen.add(path)
        steps = (load(path).get("runs") or {}).get("steps") or []
        found += unpinned([s["uses"] for s in steps if "uses" in s], root, str(path.relative_to(root)), seen)
    return found


def check_file(path: Path, root: Path = ROOT) -> list[str]:
    doc = load(path)
    name = path.relative_to(root) if path.is_relative_to(root) else path
    findings = []
    for job_id, job in (doc.get("jobs") or {}).items():
        reason = privilege(doc, job)
        if reason is None:
            continue
        uses_lines = [job["uses"]] if "uses" in job else []
        uses_lines += [step["uses"] for step in job.get("steps") or [] if "uses" in step]
        for where, uses in unpinned(uses_lines, root, str(name), set()):
            via = "" if where == str(name) else f" (through {where})"
            findings.append(f"{name}: job {job_id} ({reason}) runs movable `{uses}`{via}; "
                            "pin it to the tag's 40-hex commit SHA (docker:// images: @sha256 digest) and keep the tag as a comment")
    return findings


def main(argv: list[str]) -> int:
    files = [Path(a).resolve() for a in argv] or sorted((ROOT / ".github/workflows").glob("*.y*ml"))
    findings = [f for path in files for f in check_file(path)]
    for finding in findings:
        print(finding)
    print(f"action pins: {len(files)} files, {len(findings)} findings")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
