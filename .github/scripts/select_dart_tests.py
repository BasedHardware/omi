#!/usr/bin/env python3
"""Pick the Dart test files a pull request can affect.

Main pushes, manual runs, the schedule and the nightly call keep the whole
suite, so a miss here is found on main and never becomes release evidence.

A test is selected when it

* is itself changed;
* is within HOPS imports of a changed file (import, export, part, and every
  branch of a conditional import);
* names a changed file, or a directory above it, in a string. Tests also read
  Dart source, native projects and shared fixtures from disk;
* measures a budget over the whole app (ALWAYS).

The hop limit is what makes this a selection at all: 985 of the 1,395 library
files import each other in one cycle, so without it a typical pull request runs
90% of the suite. On 2026-12-24, 77 red pull-request runs from Dec 7 to 23 were
replayed against 206 app merges:

    hops        red runs still red    median share of the suite
    2           68                    13%
    3           72                    30%
    no limit    74                    89%

The 5 runs that 3 hops misses failed only phone_recordings_picker_render_test
(3) and l10n_free_tier_minutes_test (2); 3 of them are out of reach at any
depth.

The whole suite runs instead when the diff touches something every test can
depend on: packages, generated code and its inputs, shared test helpers and
fixtures, the test runner or CI definitions, or a path no rule here covers. It
also runs when a diff outside app/ reaches no test, when the file list is
missing, when this script fails, and when DART_PR_SELECTION=off.

    select_dart_tests.py --changed-files FILE --output SELECTED

SELECTED gets one path per line, relative to app/. An empty SELECTED means the
whole suite.
"""

import argparse
import os
from pathlib import Path
import posixpath
import re
import sys

ROOT = Path(__file__).resolve().parents[2]

# Every test is compiled against these, or runs through them.
FULL_SUITE = re.compile(
    r"""
    app/(?:pubspec\.(?:yaml|lock)|build\.yaml|l10n\.yaml|flavorizr\.yaml|shorebird\.yaml|(?:.*/)?dart_test\.yaml)$
    | app/test\.sh$
    | app/(?:assets|packages)/
    | app/lib/(?:l10n|gen)/
    | app/.*\.(?:g|gen|freezed)\.dart$
    | app/setup/prebuilt/
    | \.github/workflows/mobile-(?:app|pr)-checks\.yml$
    | \.github/actions/(?:detect-changes|restore-flutter-cache)/
    | \.github/scripts/(?:test_)?select_dart_tests\.py$
    """,
    re.VERBOSE,
)
# No test compiles these trees or files; one that reads a file there names it.
READ_ONLY = re.compile(
    r"""
    app/(?:\.maestro|\.vscode|android|changelog|config|contracts|docs|e2e|integration_test|ios|macos|scripts|setup|tool|web)/
    | app/analysis_(?:baseline\.json|options\.yaml)$
    | app/[^/]+\.md$
    | app/lib/.*\.md$
    """,
    re.VERBOSE,
)
DIRECTIVE = re.compile(r"^\s*(?:import|export|part)\s+(?!of\b)([^;]*);", re.MULTILINE)
QUOTED = re.compile(r"'((?:[^'\\\n]|\\.)*)'|\"((?:[^\"\\\n]|\\.)*)\"")
INTERPOLATION = re.compile(r"\$\{[^}]*\}|\$\w+")
TEST_CONFIG = "flutter_test_config.dart"
HOPS = 3
ALWAYS = re.compile(r"app/test/perf/\w*budget_test\.dart$")


def strings(text):
    return [single or double for single, double in QUOTED.findall(text)]


def imports(path, text):
    """Repository paths a Dart file names in its directives, whether or not they exist."""
    found = set()
    for directive in DIRECTIVE.findall(text):
        for uri in strings(directive):
            if uri.startswith("package:omi/"):
                found.add("app/lib/" + uri.removeprefix("package:omi/"))
            elif ":" not in uri and uri.endswith(".dart"):
                found.add(posixpath.normpath(posixpath.join(posixpath.dirname(path), uri)))
    return found


class Graph:
    def __init__(self, root):
        self.text = {
            path.relative_to(root).as_posix(): path.read_text(encoding="utf-8", errors="replace")
            for tree in ("lib", "test", "integration_test", "tool")
            for path in sorted((root / "app" / tree).rglob("*.dart"))
        }
        self.tests = {path for path in self.text if path.startswith("app/test/") and path.endswith("_test.dart")}
        self.importers = {}
        for path, text in self.text.items():
            for target in imports(path, text):
                self.importers.setdefault(target, set()).add(path)
        # flutter test wraps every suite below a flutter_test_config.dart in it.
        for path in self.text:
            if posixpath.basename(path) == TEST_CONFIG:
                below = {test for test in self.tests if test.startswith(posixpath.dirname(path) + "/")}
                self.importers.setdefault(path, set()).update(below)
        self.named = {
            path: names for path, text in self.text.items() if path.startswith("app/test/") and (names := fragments(text))
        }

    def near(self, sources):
        """Tests among the sources or within HOPS imports of one."""
        seen = edge = set(sources)
        for _ in range(HOPS):
            edge = {importer for path in edge for importer in self.importers.get(path, ())} - seen
            seen = seen | edge
        return seen & self.tests

    def readers(self, changed):
        """Files under app/test that name the changed path or a directory above it."""
        parts = changed.split("/")
        tails = {"/".join(parts[index:]) for index in range(len(parts))}
        above = {"/".join(parts[:end]) for end in range(2, len(parts))}
        if parts[0] == "app":
            above |= {"/".join(parts[1:end]) for end in range(2, len(parts))}
        return {
            path
            for path, (whole, starts) in self.named.items()
            if not whole.isdisjoint(tails | above) or any(tail.startswith(start) for start in starts for tail in tails)
        }


def fragments(text):
    """(strings that may be a path, starts of paths finished by interpolation)."""
    # A bare word such as 'test' or 'ios' is a path only where a directory is opened.
    whole, starts = set(re.findall(r"""Directory\(\s*['"](\w+)['"]""", text)), set()
    for value in strings(text):
        *interpolated, last = INTERPOLATION.split(value)
        for piece in interpolated:
            if "/" in piece.lstrip("./"):
                starts.add(piece.lstrip("./"))
        for piece in (*interpolated, last):
            if "/" in piece or "." in piece:
                whole.add(piece.strip("./"))
    return whole - {""}, starts


def select(changed, root=ROOT):
    """(selected test paths, reason). No paths means the whole suite."""
    if not changed:
        return [], "no changed-file list"
    for path in changed:
        if FULL_SUITE.match(path):
            return [], f"{path} can affect every test"
        if path.startswith("app/test/") and not path.endswith("_test.dart"):
            return [], f"{path} is a shared test helper or fixture"
        covered = path.startswith("app/test/") or (path.startswith("app/lib/") and path.endswith(".dart"))
        if path.startswith("app/") and not covered and not READ_ONLY.match(path):
            return [], f"no selection rule covers {path}"
        if path.startswith('"'):
            return [], f"unreadable path {path}"

    graph = Graph(root)
    sources = set(changed)
    for path in changed:
        sources |= graph.readers(path)
    near = graph.near(sources)
    if not near and not any(path.startswith("app/") for path in changed):
        # Something outside the app woke this job, and no rule says what.
        return [], "the diff reaches no test"
    tests = sorted(near | {test for test in graph.tests if ALWAYS.match(test)})
    return tests, f"{len(tests)} of {len(graph.tests)} test files for {len(changed)} changed paths"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--changed-files", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    tests, reason = [], "DART_PR_SELECTION=off"
    if os.environ.get("DART_PR_SELECTION", "").strip().lower() != "off":
        try:
            changed = [line for line in args.changed_files.read_text(encoding="utf-8").splitlines() if line]
            tests, reason = select(changed)
        except Exception as error:  # A broken selector must widen the run, not end or narrow it.
            tests, reason = [], f"selection failed: {type(error).__name__}: {error}"
            print(f"::warning::Dart test {reason}")
    args.output.write_text("".join(test.removeprefix("app/") + "\n" for test in tests), encoding="utf-8")
    line = f"Dart tests: {'selected' if tests else 'whole suite'} ({reason})"
    print(line)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
