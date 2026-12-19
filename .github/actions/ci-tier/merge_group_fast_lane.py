#!/usr/bin/env python3
"""Decide whether a merge group may select backend unit tests from its diff.

A merge group that edits no shell script, dependency lock or CI definition
is dealt the same changed-path selection a pull request gets
(backend/scripts/select_backend_unit_tests.py), Python included: the selector
maps Python edits through the backend import graph and still falls back to
the full suite for any unmapped or cross-cutting backend path (database/,
models/, testing/, conftest, locks). Shell, CI, dependency inputs and any
doubt run the full suite; the nightly full run stays the backstop.

    merge_group_fast_lane.py CHANGED_FILES_NUL
        exit 0 and print the reason: select from the group diff
        exit 1 and print the reason: run the full suite
"""
import os
import sys

# A shell edit can change how the suite runs (backend/test.sh,
# scripts/run-unit-ci.sh): run everything. Python edits go to the selector.
SHELL_SUFFIXES = (".sh",)
# CI and test-runner machinery: an edit here can change what "selected" means.
FULL_PREFIXES = (".github/", "scripts/")
# Dependency inputs: never select around a lock or interpreter change.
FULL_NAMES = ("pylock", "pyproject.toml", "requirements", ".python-version", "setup.cfg", "package.json", "package-lock.json")


def decide(paths):
    if not paths:
        return False, "merge group lists no changed paths"
    for path in paths:
        name = path.rsplit("/", 1)[-1]
        if path.endswith(SHELL_SUFFIXES):
            return False, f"{path} is a shell script"
        if path.startswith(FULL_PREFIXES):
            return False, f"{path} is CI configuration"
        if name.startswith(FULL_NAMES):
            return False, f"{path} is a dependency input"
    return True, f"none of {len(paths)} changed paths is shell, a dependency input or CI configuration; selecting from the group diff"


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
