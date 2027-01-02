#!/usr/bin/env python3
"""Behavioral tests for the fix-PR proof, on throwaway repositories."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(SCRIPT_DIR.parents[1] / "scripts"))

import check_fix_pr_test_proof as proof
from git_test_env import clean_git_env

BUGGY = "def double(x):\n    return x\n"
FIXED = "def double(x):\n    return 2 * x\n"
TEST = """import unittest
import {module} as lib


class T(unittest.TestCase):
    def test_it(self):
        self.assertEqual({call}, {want})


unittest.main()
"""


class ProofTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.git("init", "-q", "-b", "main")
        self.commit("chore: start", {"scripts/lib.py": BUGGY})
        self.base = self.git("rev-parse", "HEAD")

    def git(self, *args: str) -> str:
        command = ["git", "-c", "user.name=t", "-c", "user.email=t@example.test", *args]
        return subprocess.run(
            command, cwd=self.root, env=clean_git_env(), check=True, capture_output=True, text=True
        ).stdout.strip()

    def commit(self, subject: str, files: dict[str, str]) -> None:
        for name, text in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", subject)

    def verdict(self, title: str = "", only: str | None = None) -> str:
        return proof.prove(self.root, self.base, "HEAD", title, only)

    def test_an_assertion_without_the_fix_is_proof(self) -> None:
        self.commit(
            "fix: double doubles",
            {"scripts/lib.py": FIXED, "scripts/test_lib.py": TEST.format(module="lib", call="lib.double(2)", want=4)},
        )
        self.assertRegex(self.verdict(), r"^PROVED: 1 changed test")
        self.assertEqual((self.root / "scripts/lib.py").read_text(encoding="utf-8"), FIXED)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_a_test_that_passes_either_way_is_not_proof(self) -> None:
        self.commit(
            "fix: double doubles",
            {"scripts/lib.py": FIXED, "scripts/test_lib.py": TEST.format(module="lib", call="lib.double(0)", want=0)},
        )
        self.assertEqual(self.verdict(), "NOT PROVED: no changed test fails on an assertion without the fix")

    def test_missing_names_modules_and_syntax_are_not_proof(self) -> None:
        cases = {
            "attribute": ({"scripts/lib.py": FIXED + "\n\nnew = double\n"}, "lib", "lib.new(2)"),
            "import": ({"scripts/lib.py": FIXED, "scripts/lib2.py": FIXED}, "lib2", "lib.double(2)"),
        }
        for name, (files, module, call) in cases.items():
            with self.subTest(name):
                self.git("reset", "-q", "--hard", self.base)
                test = TEST.format(module=module, call=call, want=4)
                self.commit("fix: add it", {**files, "scripts/test_lib.py": test})
                self.assertRegex(self.verdict(), r"^NOT PROVED: .*\n  cannot run without the fix")
        self.git("reset", "-q", "--hard", self.base)
        self.commit("chore: break it", {"scripts/lib.py": "def double(:\n"})
        self.base = self.git("rev-parse", "HEAD")
        test = TEST.format(module="lib", call="lib.double(2)", want=4)
        self.commit("fix: syntax", {"scripts/lib.py": FIXED, "scripts/test_lib.py": test})
        self.assertRegex(self.verdict(), r"^NOT PROVED: .*\n  cannot run without the fix")

    def test_a_test_that_also_fails_with_the_fix_is_not_proof(self) -> None:
        test = TEST.format(module="lib", call="lib.double(2)", want=5)
        self.commit("fix: double doubles", {"scripts/lib.py": FIXED, "scripts/test_lib.py": test})
        self.assertRegex(self.verdict(), r"^NOT PROVED")

    def test_a_file_that_runs_no_test_is_not_proof(self) -> None:
        test = "import unittest\nimport lib\n\nassert lib\nunittest.main()\n"
        self.commit("fix: double doubles", {"scripts/lib.py": FIXED, "scripts/test_lib.py": test})
        self.assertRegex(self.verdict(), r"^NOT PROVED: .*\n.*: scripts/test_lib.py \(no test ran\)")

    def test_a_pytest_style_script_test_goes_to_pytest(self) -> None:
        test = "import lib\n\n\ndef test_it():\n    assert lib.double(2) == 4\n"
        self.commit("fix: double doubles", {"scripts/lib.py": FIXED, "scripts/test_lib.py": test})
        with self.assertRaisesRegex(proof.NotChecked, "backend/.venv is missing"):
            self.verdict()
        # Stands in for the backend's Python and answers as pytest does with and without the fix.
        python = self.root / "backend/.venv/bin/python"
        python.parent.mkdir(parents=True)
        python.write_text(
            f"#!{sys.executable}\n"
            "import pathlib, sys\n"
            "assert sys.argv[1:3] == ['-m', 'pytest'] and sys.argv[-1] == 'scripts/test_lib.py'\n"
            "fixed = '2 * x' in pathlib.Path('scripts/lib.py').read_text()\n"
            "report = next(a.split('=', 1)[1] for a in sys.argv if a.startswith('--junitxml='))\n"
            "inner = '' if fixed else '<failure message=\"assert 2 == 4\"/>'\n"
            "case = f'<testcase classname=\"t\" name=\"test_it\">{inner}</testcase>'\n"
            "pathlib.Path(report).write_text(f'<testsuite>{case}</testsuite>')\n"
            "sys.exit(0 if fixed else 1)\n",
            encoding="utf-8",
        )
        python.chmod(0o755)
        self.assertRegex(self.verdict(), r"^PROVED: 1 changed test.*\n.*t::test_it")

    def test_a_file_with_its_own_text_runner_runs_itself(self) -> None:
        test = TEST.format(module="lib", call="lib.double(2)", want=4).replace(
            "unittest.main()",
            'if __name__ == "__main__":\n'
            "    suite = unittest.defaultTestLoader.loadTestsFromTestCase(T)\n"
            "    raise SystemExit(not unittest.TextTestRunner().run(suite).wasSuccessful())",
        )
        self.commit("fix: double doubles", {"scripts/lib.py": FIXED, "scripts/test_lib.py": test})
        self.assertRegex(self.verdict(only="unittest"), r"^PROVED: 1 changed test")

    def test_a_job_runs_only_the_tests_of_its_toolchain(self) -> None:
        test = TEST.format(module="lib", call="lib.double(2)", want=4)
        files = {"scripts/test_lib.py": test, "backend/tests/unit/test_a.py": "def test_a(): pass\n"}
        self.commit("fix: double doubles", {"scripts/lib.py": FIXED, **files})
        self.assertRegex(self.verdict(only="unittest"), r"^PROVED: 1 changed test")
        self.assertEqual(self.verdict(only="go"), "NOTHING TO RUN: no changed go test")

    def test_directories_absent_from_a_sparse_checkout_are_not_copied(self) -> None:
        self.commit("chore: more", {"kept/a.txt": "a", "absent/a.txt": "a"})
        self.git("sparse-checkout", "init", "--cone")
        self.git("sparse-checkout", "add", "scripts", "kept")
        with tempfile.TemporaryDirectory() as temporary:
            proof.copy_revision(self.root, "HEAD", Path(temporary))
            self.assertEqual({path.name for path in Path(temporary).iterdir()}, {"scripts", "kept"})

    def test_only_fixes_with_production_changes_are_judged(self) -> None:
        self.commit("feat: more", {"scripts/lib.py": FIXED})
        self.assertRegex(self.verdict(), r"^NOT A FIX")
        self.assertRegex(self.verdict("fix: titled"), r"^NOT PROVED: no changed test")
        self.git("reset", "-q", "--hard", self.base)
        self.commit("fix: only a test", {"scripts/test_lib.py": "pass\n"})
        self.assertRegex(self.verdict(), r"^NOT A FIX: no production")

    def test_the_command_reports_and_exits_zero_even_when_it_cannot_run(self) -> None:
        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPT_DIR / "check_fix_pr_test_proof.py"),
                "--root",
                str(self.root),
                "--base",
                "absent",
            ],
            env=clean_git_env(),
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("NOT CHECKED: git merge-base failed", result.stdout)


class ReaderTests(unittest.TestCase):
    def test_pytest_tells_assertions_from_other_failures(self) -> None:
        cases = {
            "plain": '<failure message="assert 1 == 2"/>',
            "raised": '<failure message="AssertionError: no"/>',
            "did_not_raise": '<failure message="Failed: DID NOT RAISE"/>',
            "type": '<failure message="TypeError: no"/>',
            "late_import": '<failure message="ImportError: no"/>',
            "collection": '<error message="collection failure"/>',
            "passed": "",
            "no_database": "<skipped/>",
        }
        with tempfile.TemporaryDirectory() as temporary:
            report = Path(temporary) / "r.xml"
            body = "".join(f'<testcase classname="t" name="{name}">{inner}</testcase>' for name, inner in cases.items())
            report.write_text(f"<testsuites><testsuite>{body}</testsuite></testsuites>", encoding="utf-8")
            outcome = proof.read_junit(report)
        self.assertEqual(outcome.asserted, {"t::plain", "t::raised", "t::did_not_raise"})
        self.assertEqual(outcome.broken, {"t::type", "t::late_import", "t::collection"})
        self.assertEqual(outcome.skipped, {"t::no_database"})

    def test_go_tells_failures_from_panics_and_builds(self) -> None:
        events = [
            {"Action": "fail", "Package": "p", "Test": "TestBad"},
            {"Action": "output", "Package": "p", "Test": "TestPanic", "Output": "panic: nil map\n"},
            {"Action": "fail", "Package": "p", "Test": "TestPanic"},
            {"Action": "build-fail", "ImportPath": "q"},
            {"Action": "fail", "Package": "q"},
            {"Action": "pass", "Package": "p", "Test": "TestGood"},
            {"Action": "skip", "Package": "p", "Test": "TestDatabase"},
        ]
        outcome = proof.read_go("\n".join(["not json", *map(json.dumps, events)]))
        self.assertEqual(outcome.asserted, {"p::TestBad"})
        self.assertEqual(outcome.broken, {"p::TestPanic", "q::"})
        self.assertEqual(outcome.skipped, {"p::TestDatabase"})

    def test_flutter_tells_expectations_from_exceptions(self) -> None:
        events = [
            {"type": "testStart", "test": {"id": 1, "name": "expects"}},
            {"type": "testStart", "test": {"id": 2, "name": "loading x_test.dart"}},
            {"type": "error", "testID": 1, "isFailure": True},
            {"type": "error", "testID": 2, "isFailure": False},
            {"type": "testStart", "test": {"id": 3, "name": "widget"}},
            {"type": "print", "testID": 3, "message": "The following TestFailure was thrown running a test:"},
            {"type": "error", "testID": 3, "isFailure": False},
            {"type": "done", "success": False},
        ]
        outcome = proof.read_flutter("\n".join(["[]", *map(json.dumps, events)]))
        self.assertEqual((outcome.asserted, outcome.broken), ({"expects", "widget"}, {"loading x_test.dart"}))

    def test_a_runner_that_never_started_is_not_a_verdict(self) -> None:
        for read in (proof.read_go, proof.read_flutter):
            with self.assertRaisesRegex(proof.NotChecked, "no such file"):
                read("no such file")

    def test_paths_are_sorted_into_tests_and_production(self) -> None:
        runners = {
            "backend/tests/unit/test_a.py": "pytest",
            "backend-go/internal/a/a_test.go": "go",
            "app/test/unit/a_test.dart": "flutter",
            "backend/tests/integration/test_a.py": None,
        }
        for path, runner in runners.items():
            self.assertEqual(proof.runner_for(SCRIPT_DIR, "HEAD", path), runner, path)
        for path in ("backend/tests/unit/helper.py", "backend-go/a/testdata/x.json", "app/test/a.dart"):
            self.assertTrue(proof.is_test_support(path), path)
        for path in ("backend/utils/latest.py", "backend-go/a/a.go", "app/lib/contest.dart"):
            self.assertFalse(proof.is_test_support(path), path)


if __name__ == "__main__":
    unittest.main()
