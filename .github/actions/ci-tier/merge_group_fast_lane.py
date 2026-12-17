#!/usr/bin/env python3
"""Decide whether a merge group may select backend unit tests from its diff.

A merge group runs the full backend unit suite by default. A group that edits
no Python, shell, dependency lock or CI definition (Helm charts, deploy and flag YAML, docs, Go,
Dart) is instead dealt the same changed-path selection a pull request gets
(backend/scripts/select_backend_unit_tests.py), which still falls back to the
full suite for any unmapped backend path. Anything else, and any doubt, runs
the full suite.

    merge_group_fast_lane.py CHANGED_FILES_NUL
        exit 0 and print the reason: select from the group diff
        exit 1 and print the reason: run the full suite
"""
import os
import sys

# A Python edit can change what any test imports, and a shell edit can change
# how the suite runs (backend/test.sh, scripts/run-unit-ci.sh): run everything.
CODE_SUFFIXES = (".py", ".pyi", ".pyx", ".pxd", ".sh")
# CI and test-runner machinery: an edit here can change what "selected" means.
FULL_PREFIXES = (".github/", "scripts/")
# Dependency inputs: never select around a lock or interpreter change.
FULL_NAMES = ("pylock", "pyproject.toml", "requirements", ".python-version", "setup.cfg", "package.json", "package-lock.json")


def decide(paths):
    if not paths:
        return False, "merge group lists no changed paths"
    for path in paths:
        name = path.rsplit("/", 1)[-1]
        if path.endswith(CODE_SUFFIXES):
            return False, f"{path} is Python or shell"
        if path.startswith(FULL_PREFIXES):
            return False, f"{path} is CI configuration"
        if name.startswith(FULL_NAMES):
            return False, f"{path} is a dependency input"
    return True, f"none of {len(paths)} changed paths is Python or CI configuration; selecting from the group diff"


def main(argv):
    if len(argv) != 2 or not argv[1]:
        print("merge-group changed paths are unavailable")
        return 1
    try:
        with open(argv[1], "rb") as stream:
            paths = [os.fsdecode(path) for path in stream.read().split(b"\0") if path]
    except OSError as error:
        print(f"merge-group changed paths are unreadable: {error.strerror}")
        return 1
    eligible, reason = decide(paths)
    print(reason)
    return 0 if eligible else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
