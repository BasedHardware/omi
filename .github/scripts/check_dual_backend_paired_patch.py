#!/usr/bin/env python3
"""Refuse a PR that hand-patches one route domain in both the Python and Go backends.

R-20261230-02 keeps Python open (no freeze) and has the Go loop re-port changed Python routes, so
one PR should edit one side. A domain is the path segment after /vN in the touched Python router
files and Go api units. In Python only added or modified definitions count, so deleting a route
(graduation) does not, and a `DUAL_BACKEND_REASON:` PR-body line declares a shared contract change.
"""

from __future__ import annotations

import argparse
import ast
import os
import re
import subprocess
from pathlib import Path

ROUTERS = "backend/routers/"
GO_API = "backend-go/internal/api/"
DOMAIN = re.compile(r"""['"`](?:[A-Z]+ )?/v\d+/([\w-]+)""")
PREFIX = re.compile(r"""(\w*router)\s*=\s*APIRouter\([^)]*?prefix\s*=\s*['"]([^'"]*)""")
# Go units also pass the path without /vN to a route helper: route("POST", "apps/enable", ...).
GO_RELATIVE = re.compile(r'''"(?:GET|POST|PUT|PATCH|DELETE|HEAD)",\s*(?:\w+\s*\+\s*)?"/?(?!v\d+/)([\w-]+)''')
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


def definitions(path: str, source: str) -> dict[tuple[str, str], str]:
    """Top-level code of a router file: routes keyed by (method, full path), the rest by (file, name)."""
    prefixes = dict(PREFIX.findall(source))
    found: dict[tuple[str, str], str] = {}
    for node in ast.parse(source).body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        dump = ast.dump(node)
        keys = [
            (call.func.attr, prefixes.get(getattr(call.func.value, "id", ""), "") + call.args[0].value)
            for call in getattr(node, "decorator_list", [])
            if isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and getattr(call.func.value, "id", "").endswith("router")
            and call.args
            and isinstance(call.args[0], ast.Constant)
        ]
        for key in keys or [(path, getattr(node, "name", dump))]:
            found[key] = dump
    return found


def python_domains(base: str, head: str, paths: list[str]) -> set[str]:
    """Domains of the added or modified code; a changed helper stands for every route in its file."""
    before: dict[tuple[str, str], str] = {}
    for path in paths:
        before |= definitions(path, show(base, path))
    domains: set[str] = set()
    for path in paths:
        source = show(head, path)
        for key, dump in definitions(path, source).items():
            if before.get(key) != dump:
                domains.update(DOMAIN.findall(source if key[0] == path else f"'{key[1]}"))
    return domains


def go_domains(head: str, units: set[str]) -> set[str]:
    domains: set[str] = set()
    for unit in units:
        for path in git("ls-tree", "-r", "--name-only", head, "--", f"{GO_API}{unit}/").splitlines():
            if is_go_handler(path):
                source = show(head, path)
                domains.update(DOMAIN.findall(source), GO_RELATIVE.findall(source))
    return domains


def overlapping_domains(base: str, head: str) -> set[str]:
    merge_base = git("merge-base", base, head).strip()
    changed = [
        line.split("\t", 2)
        for line in git("diff", "--numstat", "--no-renames", merge_base, head, "--", ROUTERS, GO_API).splitlines()
    ]
    python = [path for _, _, path in changed if path.startswith(ROUTERS) and path.endswith(".py")]
    # Go files with no added lines are pure removals.
    units = {path[len(GO_API) :].split("/")[0] for added, _, path in changed if added != "0" and is_go_handler(path)}
    if not (python and units):
        return set()
    return python_domains(merge_base, head, python) & go_domains(head, units)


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
