#!/usr/bin/env python3
"""Report whether a fix's changed tests fail without the fix.

For a PR with a fix commit or title, this copies the head revision to a temporary directory, puts
every changed production file back to its merge-base version and runs the changed tests. The fix is
PROVED when a test fails there on an assertion and passes on the unmodified head. A test that cannot
compile, import or start without the fix proves nothing about behavior and is listed apart.

Each CI job runs only the tests its toolchain is installed for: the backend, Go and Flutter jobs pass
--runner, and Hygiene, which has Python alone, runs the unittest files.

Report only: the exit status is always 0. The caller's checkout is never written.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

FIX_RE = re.compile(r"^(fix|hotfix|bugfix)\b", re.IGNORECASE)
TEST_DIRECTORIES = {"test", "tests", "testdata", "testing", "integration_test", "fixtures", "__fixtures__"}
PYTHON_ASSERTION_RE = re.compile(r"^(AssertionError|assert |Failed: )")
WIDGET_EXPECTATION_RE = re.compile(r"The following TestFailure (object )?was thrown")
UNITTEST_FAIL_RE = re.compile(r"^FAIL: (.+)$", re.MULTILINE)
UNITTEST_ERROR_RE = re.compile(r"^ERROR: (.+)$", re.MULTILINE)
RUNS_ITSELF_RE = re.compile(r"^(if __name__ == |unittest\.main\()", re.MULTILINE)
UNITTEST_RAN_RE = re.compile(r"^Ran [1-9]\d* tests? in ", re.MULTILINE)
# Large trees that no supported test reads.
NOT_COPIED = ("omi", "omiGlass", "plugins", "sdks", ".agent-artifacts")
MAX_TEST_FILES = 12
BUDGET_SECONDS = 240


class NotChecked(Exception):
    """The proof could not be attempted. The message says why."""


@dataclass
class Outcome:
    """Test names by what happened to them."""

    asserted: set[str] = field(default_factory=set)
    broken: set[str] = field(default_factory=set)
    skipped: set[str] = field(default_factory=set)

    def add(self, other: "Outcome") -> None:
        self.asserted |= other.asserted
        self.broken |= other.broken
        self.skipped |= other.skipped


def git(root: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8")
    if result.returncode:
        raise NotChecked(f"git {args[0]} failed: {result.stderr.strip()[:200]}")
    return result.stdout


def is_test_support(path: str) -> bool:
    pure = PurePosixPath(path)
    return (
        bool(TEST_DIRECTORIES & set(pure.parts[:-1]))
        or pure.name.startswith("test_")
        or pure.name == "conftest.py"
        or pure.stem.endswith("_test")
    )


def runner_for(root: Path, revision: str, path: str) -> str | None:
    """The runner for a changed test file, or None when this script cannot run it."""
    pure = PurePosixPath(path)
    if path.startswith("backend/tests/unit/") and pure.name.startswith("test_") and pure.suffix == ".py":
        return "pytest"
    if path.startswith((".github/scripts/", "scripts/")) and pure.name.startswith("test_") and pure.suffix == ".py":
        # Python alone defines the tests of a pytest-style file and exits without running one.
        return "unittest" if RUNS_ITSELF_RE.search(git(root, "show", f"{revision}:{path}")) else "pytest"
    if path.startswith("backend-go/") and path.endswith("_test.go"):
        return "go"
    if path.startswith("app/test/") and path.endswith("_test.dart"):
        return "flutter"
    return None


def run(command: list[str], cwd: Path, deadline: float) -> subprocess.CompletedProcess[str]:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise NotChecked(f"the {BUDGET_SECONDS} s budget ran out")
    try:
        return subprocess.run(
            command,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=remaining,
            # The second run must not reuse bytecode of a file that changed within one second.
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
    except FileNotFoundError as exc:
        raise NotChecked(f"{command[0]} is not installed") from exc
    except subprocess.TimeoutExpired as exc:
        raise NotChecked(f"the {BUDGET_SECONDS} s budget ran out") from exc


def read_junit(report: Path) -> Outcome:
    outcome = Outcome()
    for case in ElementTree.parse(report).getroot().iter("testcase"):
        name = f"{case.get('classname')}::{case.get('name')}"
        failure = case.find("failure")
        if failure is not None and PYTHON_ASSERTION_RE.match(failure.get("message") or ""):
            outcome.asserted.add(name)
        elif failure is not None or case.find("error") is not None:
            outcome.broken.add(name)
        elif case.find("skipped") is not None:
            outcome.skipped.add(name)
    return outcome


def run_pytest(copy: Path, root: Path, tests: list[str], deadline: float) -> Outcome:
    """Backend tests run in backend/, tests of repository scripts at the root."""
    outcome = Outcome()
    backend = [test.removeprefix("backend/") for test in tests if test.startswith("backend/")]
    scripts = [test for test in tests if not test.startswith("backend/")]
    for directory, names in ((copy / "backend", backend), (copy, scripts)):
        if names:
            outcome.add(run_pytest_in(directory, copy, root, names, deadline))
    return outcome


def run_pytest_in(directory: Path, copy: Path, root: Path, names: list[str], deadline: float) -> Outcome:
    python = next(
        (p for p in (root / "backend/.venv/bin/python", root / "backend/.venv/Scripts/python.exe") if p.exists()), None
    )
    if python is None:
        raise NotChecked("backend/.venv is missing; run `make setup`")
    report = copy / "proof-junit.xml"
    report.unlink(missing_ok=True)
    result = run(
        [str(python), "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={report}", *names],
        directory,
        deadline,
    )
    if not report.exists():
        raise NotChecked(f"pytest did not start: {result.stdout.strip()[-200:]}")
    outcome = read_junit(report)
    if result.returncode == 5:  # Nothing was collected.
        outcome.broken.update(f"{name} (no test ran)" for name in names)
    return outcome


def run_unittest(copy: Path, root: Path, tests: list[str], deadline: float) -> Outcome:
    outcome = Outcome()
    for test in tests:
        output = run([sys.executable, test], copy, deadline)
        failed = UNITTEST_FAIL_RE.findall(output.stdout)
        errors = UNITTEST_ERROR_RE.findall(output.stdout)
        outcome.asserted.update(f"{test}: {name}" for name in failed)
        outcome.broken.update(f"{test}: {name}" for name in errors)
        if not UNITTEST_RAN_RE.search(output.stdout):
            outcome.broken.add(f"{test} (no test ran)")
        elif output.returncode and not failed and not errors:
            outcome.broken.add(test)
    return outcome


def read_go(output: str) -> Outcome:
    """`go test -json`. A package that does not build, or a panic, is not an assertion."""
    outcome, panicked, failed, started = Outcome(), set(), set(), False
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        started = True
        name = f"{event.get('Package') or event.get('ImportPath')}::{event.get('Test', '')}"
        text = event.get("Output", "")
        if text.startswith("panic: ") or "[recovered]" in text:
            panicked.add(name)
        if event.get("Action") == "build-fail":
            outcome.broken.add(name)
        if event.get("Action") == "fail" and event.get("Test"):
            failed.add(name)
        if event.get("Action") == "skip" and event.get("Test"):
            outcome.skipped.add(name)
    if not started:
        raise NotChecked(f"go test did not start: {output.strip()[-200:]}")
    outcome.asserted |= failed - panicked
    outcome.broken |= panicked
    return outcome


def run_go(copy: Path, root: Path, tests: list[str], deadline: float) -> Outcome:
    packages = sorted({"./" + str(PurePosixPath(test).parent.relative_to("backend-go")) for test in tests})
    return read_go(run(["go", "test", "-json", *packages], copy / "backend-go", deadline).stdout)


def read_flutter(output: str) -> Outcome:
    """`flutter test --machine`. A failed expectation is marked `isFailure`, except in a widget test,
    whose binding prints it and then throws a plain error."""
    outcome, names, printed, finished = Outcome(), {}, set(), False
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "testStart":
            names[event["test"]["id"]] = event["test"]["name"]
        elif event.get("type") == "print" and WIDGET_EXPECTATION_RE.search(event.get("message", "")):
            printed.add(event.get("testID"))
        elif event.get("type") == "error":
            expected = event.get("isFailure") or event.get("testID") in printed
            kind = outcome.asserted if expected else outcome.broken
            kind.add(names.get(event.get("testID"), "unknown test"))
        elif event.get("type") == "testDone" and event.get("skipped"):
            outcome.skipped.add(names.get(event.get("testID"), "unknown test"))
        finished = finished or event.get("type") == "done"
    if not finished:
        raise NotChecked(f"flutter test did not run: {output.strip()[-200:]}")
    outcome.asserted -= outcome.broken
    return outcome


def run_flutter(copy: Path, root: Path, tests: list[str], deadline: float) -> Outcome:
    resolved = [root / "app/.dart_tool" / name for name in ("package_config.json", "package_graph.json")]
    if not all(path.exists() for path in resolved):
        raise NotChecked("app dependencies are missing; run `flutter pub get` in app/")
    (copy / "app/.dart_tool").mkdir(exist_ok=True)
    for path in resolved:
        shutil.copy(path, copy / "app/.dart_tool")
    names = [test.removeprefix("app/") for test in tests]
    return read_flutter(run(["flutter", "test", "--no-pub", "--machine", *names], copy / "app", deadline).stdout)


RUNNERS = {"pytest": run_pytest, "unittest": run_unittest, "go": run_go, "flutter": run_flutter}


def run_tests(copy: Path, root: Path, tests: dict[str, str], deadline: float) -> Outcome:
    """*tests* maps each file to its runner."""
    outcome = Outcome()
    for name, runner in RUNNERS.items():
        mine = [test for test, its_runner in tests.items() if its_runner == name]
        if mine:
            outcome.add(runner(copy, root, mine, deadline))
    return outcome


def copy_revision(root: Path, revision: str, destination: Path) -> None:
    # A sparse CI checkout lacks whole directories, and archiving one would download each of its files.
    absent = [name for name in git(root, "ls-tree", "--name-only", revision).splitlines() if not (root / name).exists()]
    excludes = [f":(exclude){name}" for name in (*NOT_COPIED, *absent)]
    command = ["git", "archive", revision, "--", ".", *excludes]
    with subprocess.Popen(command, cwd=root, stdout=subprocess.PIPE) as archive:
        extract = subprocess.run(["tar", "-x", "-C", str(destination)], stdin=archive.stdout, capture_output=True)
    if archive.returncode or extract.returncode:
        raise NotChecked("could not copy the head revision")


def write_version(root: Path, revision: str, path: str, copy: Path) -> None:
    """Put one file of the copy at its content in *revision*, or remove it if it did not exist there."""
    shown = subprocess.run(["git", "show", f"{revision}:{path}"], cwd=root, capture_output=True)
    target = copy / path
    if shown.returncode:
        target.unlink(missing_ok=True)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(shown.stdout)


def prove(root: Path, base: str, head: str, title: str = "", only: str | None = None) -> str:
    """One verdict line, then its evidence. *only* limits the tests to one runner."""
    base = git(root, "merge-base", base, head).strip()
    subjects = git(root, "log", "--no-merges", "--format=%s", f"{base}..{head}").splitlines()
    if not any(FIX_RE.match(subject) for subject in [title, *subjects]):
        return "NOT A FIX: no fix commit or title"
    changed = git(root, "diff", "--name-only", "--no-renames", base, head).splitlines()
    alive = set(git(root, "diff", "--name-only", "--no-renames", "--diff-filter=d", base, head).splitlines())
    production = [path for path in changed if not is_test_support(path) and not path.endswith((".md", ".mdx"))]
    runners = {path: runner_for(root, head, path) for path in changed if path in alive}
    tests = {path: runner for path, runner in runners.items() if runner and only in (None, runner)}
    if not production:
        return "NOT A FIX: no production file changed"
    if only and not tests:
        return f"NOTHING TO RUN: no changed {only} test"
    if not tests:
        return "NOT PROVED: no changed test that this check can run"
    if len(tests) > MAX_TEST_FILES:
        raise NotChecked(f"{len(tests)} changed test files; the limit is {MAX_TEST_FILES}")

    deadline = time.monotonic() + BUDGET_SECONDS
    with tempfile.TemporaryDirectory(prefix="omi-fix-proof-") as temporary:
        copy = Path(temporary)
        copy_revision(root, head, copy)
        for path in production:
            write_version(root, base, path, copy)
        without = run_tests(copy, root, tests, deadline)
        if without.asserted:
            for path in production:
                write_version(root, head, path, copy)
            with_fix = run_tests(copy, root, tests, deadline)
            without.asserted -= with_fix.asserted | with_fix.broken

    proof = "".join(f"\n  fails on an assertion without the fix: {name}" for name in sorted(without.asserted)[:10])
    broken = "".join(
        f"\n  cannot run without the fix, which is not proof: {name}" for name in sorted(without.broken)[:10]
    )
    if without.asserted:
        return f"PROVED: {len(without.asserted)} changed test(s) catch the bug{proof}"
    skipped = (
        f"\n  {len(without.skipped)} test(s) were skipped here, for example without a database"
        if without.skipped
        else ""
    )
    return f"NOT PROVED: no changed test fails on an assertion without the fix{broken}{skipped}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--runner", choices=RUNNERS, help="run only the changed tests of this runner")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args()
    runner = args.runner or ("unittest" if os.getenv("GITHUB_ACTIONS") == "true" else None)
    try:
        verdict = prove(args.root.resolve(), args.base, args.head, os.getenv("OMI_PR_TITLE", ""), runner)
    except NotChecked as reason:
        verdict = f"NOT CHECKED: {reason}"
    except Exception as error:  # A report must never fail the caller.
        verdict = f"NOT CHECKED: {type(error).__name__}: {error}"
    print(f"Fix test proof (report only): {verdict}")
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary and not verdict.startswith("NOTHING TO RUN"):
        with open(summary, "a", encoding="utf-8") as out:
            out.write(f"### Fix test proof (report only)\n\n```\n{verdict}\n```\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
