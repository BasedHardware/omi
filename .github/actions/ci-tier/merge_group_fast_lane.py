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
import json
import os
import sys
from pathlib import Path, PurePosixPath

# A shell edit can change how the suite runs (backend/test.sh,
# scripts/run-unit-ci.sh): run everything. Python edits go to the selector.
SHELL_SUFFIXES = (".sh",)
# Test-selection machinery: an edit here can change what "selected" means.
FULL_PREFIXES = (".github/actions/ci-tier/", ".github/workflows/backend-unit-tests.yml", "scripts/")
# Any other .github/ file runs the full suite only when a backend unit test
# names it and no workflow contract (backend/testing/workflow_contracts.json)
# selects every such reader. A blanket ".github/" sent 49 of 103 merge groups
# to the full 8-shard suite on 2026-12-18, 63% of merge-group unit runner
# minutes, mostly for files no unit test reads (ci-budget.yaml) or whose
# readers a contract selects (checks-manifest.yaml) (SCA-9202).
REPO_ROOT = Path(os.environ.get("FAST_LANE_REPO_ROOT") or Path(__file__).resolve().parents[3])
UNIT_TEST_ROOTS = ("backend/tests/unit", "backend/tests/services", "backend/tests/routers", "backend/scripts/jobstore_operator/tests")
CONTRACTS = "backend/testing/workflow_contracts.json"


def _matches(path, pattern):
    if pattern.endswith("/**"):
        return path.startswith(pattern[:-3].rstrip("/") + "/")
    return PurePosixPath(path).match(pattern)


def _unit_test_texts():
    texts = {}
    for root in UNIT_TEST_ROOTS:
        for test in sorted((REPO_ROOT / root).rglob("test_*.py")):
            texts[test.relative_to(REPO_ROOT / "backend").as_posix()] = test.read_text(encoding="utf-8", errors="ignore")
    for test in sorted((REPO_ROOT / "backend/tests").glob("test_*.py")):
        texts[test.relative_to(REPO_ROOT / "backend").as_posix()] = test.read_text(encoding="utf-8", errors="ignore")
    return texts


def ci_file_unselected_readers(path, texts, contracts):
    """Unit tests that name a .github/ file but no workflow contract selects for it."""
    short = path.removeprefix(".github/")
    readers = {test for test, text in texts.items() if path in text or short in text}
    selected = set()
    for contract in contracts:
        if any(_matches(path, source) for source in contract.get("sources") or ()):
            selected.update(contract.get("tests") or ())
    return sorted(readers - selected)
# Dependency inputs: never select around a lock or interpreter change.
FULL_NAMES = ("pylock", "pyproject.toml", "requirements", ".python-version", "setup.cfg", "package.json", "package-lock.json")


def decide(paths):
    if not paths:
        return False, "merge group lists no changed paths"
    texts = None
    contracts = None
    for path in paths:
        name = path.rsplit("/", 1)[-1]
        if path.endswith(SHELL_SUFFIXES):
            return False, f"{path} is a shell script"
        if path.startswith(FULL_PREFIXES):
            return False, f"{path} is test-selection machinery"
        if name.startswith(FULL_NAMES):
            return False, f"{path} is a dependency input"
        if path.startswith(".github/"):
            if texts is None:
                try:
                    texts = _unit_test_texts()
                    contracts = json.loads((REPO_ROOT / CONTRACTS).read_text(encoding="utf-8"))["workflows"]
                except (OSError, ValueError, KeyError) as error:
                    return False, f"{path} is CI configuration and its unit-test readers are unknown ({error})"
            unselected = ci_file_unselected_readers(path, texts, contracts)
            if unselected:
                return False, f"{path} is read by {unselected[0]}, which no workflow contract selects for it"
    return True, f"none of {len(paths)} changed paths is shell, a dependency input, test-selection machinery or CI read by an unselected unit test; selecting from the group diff"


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
