#!/usr/bin/env python3
"""Split the module's packages by whether a cached Go test result can be trusted.

`go test` replays a cached pass when the test binary, its arguments, the
environment variables it read and the module files it opened are unchanged. It
does not see three inputs this module's tests use:

* a service: Postgres, the Firestore emulator and Redis answer over a socket;
* a file outside backend-go, such as ../backend/config/plan_catalog.json. The
  go command skips those, and main can change them between the nightly run that
  seeds the cache and the pull request that restores it;
* whatever a child process reads, such as a Python oracle.

Such packages are "fresh": the Makefile always runs them with -count=1. The rest
are "cached". The split is read from the source on every run, so a new test that
starts using Postgres moves its package without anyone editing a list.

    package_sets.py fresh|cached     one ./package per line
"""

from pathlib import Path
import posixpath
import re
import sys

MODULE = Path(__file__).resolve().parents[1]
IMPORT = re.compile(r'"github\.com/BasedHardware/omi/backend-go/([^"]+)"')
PARENTS = re.compile(r'(?:"\.\."\s*,\s*)+')
STRING = re.compile(r'"((?:[^"\\\n]|\\.)*)"|`([^`]*)`')
# Naming one of these means the test picks its server from the environment.
SERVICE_VARIABLES = (
    "TEST_DATABASE_URL",
    "TEST_DATABASE_REQUIRED",
    "FIRESTORE_EMULATOR_HOST",
    "TEST_FIRESTORE_REQUIRED",
    "REDIS_TEST_ADDR",
    "TEST_REDIS_REQUIRED",
)
UNSEEN_INPUT = re.compile(
    # A child process, or a walk up from the test's own directory to the repository root.
    r'"os/exec"|\bos\.StartProcess\(|\bruntime\.Caller\(|\bos\.Getwd\('
    # A repository path of another component, joined onto a root found elsewhere.
    r'|["`](?:backend|contracts)/'
    r'|"(?:' + "|".join(SERVICE_VARIABLES) + r')"'
)


def leaves_module(text, package):
    """Whether a relative path in text, opened from package's directory, is outside backend-go."""
    for quoted, raw in STRING.findall(text):
        value = quoted or raw
        # go test runs each test in its package directory. "../../.." is how a
        # test spells the repository root before joining a path onto it.
        if value.startswith("..") and posixpath.normpath(posixpath.join(package, value)).startswith(".."):
            return True
    # filepath.Join("..", "..", "..", "backend")
    depth = package.count("/") + 1
    return any(run.count('".."') > depth for run in PARENTS.findall(text))


def load(module=MODULE):
    """{package: (its non-test source, its test source)} for every package directory."""
    packages = {}
    for path in sorted(module.rglob("*.go")):
        relative = path.relative_to(module)
        if any(part in ("testdata", "vendor") or part[0] in "._" for part in relative.parts[:-1]):
            continue
        source, tests = packages.setdefault(relative.parent.as_posix(), ([], []))
        (tests if path.name.endswith("_test.go") else source).append(path.read_text(encoding="utf-8"))
    return {name: ("\n".join(source), "\n".join(tests)) for name, (source, tests) in packages.items()}


def dependencies(text, packages):
    """Packages of this module that the text imports, directly or not."""
    seen, queue = set(), IMPORT.findall(text)
    while queue:
        name = queue.pop()
        if name in packages and name not in seen:
            seen.add(name)
            queue.extend(IMPORT.findall(packages[name][0]))
    return seen


def split(packages):
    fresh = set()
    for name, (source, tests) in packages.items():
        if not tests:
            continue
        linked = [source, tests, *(packages[used][0] for used in dependencies(source + tests, packages))]
        if any(UNSEEN_INPUT.search(text) or leaves_module(text, name) for text in linked):
            fresh.add(name)
    return sorted(fresh), sorted(set(packages) - fresh)


def main(argv):
    if len(argv) != 1 or argv[0] not in ("fresh", "cached"):
        print("usage: package_sets.py fresh|cached", file=sys.stderr)
        return 2
    fresh, cached = split(load())
    if not fresh or not cached:
        print("package_sets.py: one side is empty; refusing to guess", file=sys.stderr)
        return 1
    print("\n".join("./" + name for name in (fresh if argv[0] == "fresh" else cached)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
