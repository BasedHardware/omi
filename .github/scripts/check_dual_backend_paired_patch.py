#!/usr/bin/env python3
"""Refuse a PR that hand-patches one route domain in both the Python and Go backends.

R-20261230-02 keeps Python open (no freeze) and has the Go loop re-port changed Python routes, so
one PR should edit one side. A domain is the path segment after /vN in the touched Python router
files and Go api units. Deletion-only files never count, removing a Python route (graduation)
clears its domain, and a `DUAL_BACKEND_REASON:` PR-body line declares a shared contract change.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
from pathlib import Path

ROUTERS = "backend/routers/"
GO_API = "backend-go/internal/api/"
DOMAIN = re.compile(r"""['"`](?:[A-Z]+ )?/v\d+/([\w-]+)""")
PREFIX = re.compile(r"""(\w*router)\s*=\s*APIRouter\([^)]*?prefix\s*=\s*['"]([^'"]*)""")
ROUTE = re.compile(r"""@(\w*router)\.(get|post|put|patch|delete|head|websocket|api_route)\(\s*(['"])(.*?)\3""")
REASON = re.compile(r"^DUAL_BACKEND_REASON:[ \t]*\S", re.MULTILINE)


def git(*args: str) -> str:
    # A hook's GIT_DIR and friends would point these reads at the wrong repository.
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True, encoding="utf-8", env=env).stdout


def show(ref: str, path: str) -> str:
    """File content at ref, or empty when the file does not exist there."""
    return git("show", f"{ref}:{path}") if git("ls-tree", ref, "--", path) else ""


def is_go_handler(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return path.startswith(GO_API) and name.endswith(".go") and not name.endswith(("_test.go", "_gen.go", ".pb.go"))


def routes(source: str) -> set[tuple[str, str]]:
    prefixes = dict(PREFIX.findall(source))
    return {(method, prefixes.get(router, "") + path) for router, method, _, path in ROUTE.findall(source)}


def overlapping_domains(base: str, head: str) -> set[str]:
    merge_base = git("merge-base", base, head).strip()
    changed = [
        line.split("\t", 2)
        for line in git("diff", "--numstat", "--no-renames", merge_base, head, "--", ROUTERS, GO_API).splitlines()
    ]
    # Files with no added lines are pure removals.
    python = [path for added, _, path in changed if added != "0" and path.startswith(ROUTERS) and path.endswith(".py")]
    units = {path[len(GO_API) :].split("/")[0] for added, _, path in changed if added != "0" and is_go_handler(path)}
    if not (python and units):
        return set()
    python_domains = {domain for path in python for domain in DOMAIN.findall(show(head, path))}
    go_domains = {
        domain
        for unit in units
        for path in git("ls-tree", "-r", "--name-only", head, "--", f"{GO_API}{unit}/").splitlines()
        if is_go_handler(path)
        for domain in DOMAIN.findall(show(head, path))
    }
    before: set[tuple[str, str]] = set()
    after: set[tuple[str, str]] = set()
    for _, _, path in changed:
        if path.startswith(ROUTERS):
            before |= routes(show(merge_base, path))
            after |= routes(show(head, path))
    graduated = {domain for _, path in before - after for domain in DOMAIN.findall(f"'{path}")}
    return (python_domains & go_domains) - graduated


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--pr-body-file", required=True, type=Path)
    args = parser.parse_args(argv)
    domains = overlapping_domains(args.base, args.head)
    if not domains:
        print("Dual-backend paired patch: OK.")
        return 0
    body = args.pr_body_file.read_text(encoding="utf-8") if args.pr_body_file.is_file() else ""
    if REASON.search(body.replace("\r\n", "\n")):
        print(f"Dual-backend paired patch: allowed by DUAL_BACKEND_REASON ({', '.join(sorted(domains))}).")
        return 0
    print(f"FAIL: this PR edits both Python and Go handlers for: {', '.join(sorted(domains))}.")
    print("R-20261230-02: Python stays open, but patch one backend per PR; the Go loop re-ports changed")
    print("Python routes. If one PR must change both (shared contract or graduation), add this line to the")
    print("PR body: DUAL_BACKEND_REASON: <why>")
    print("Before the PR exists: scripts/pr-preflight --pr-body-file <file> (or OMI_PR_BODY_FILE for git push).")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
