#!/usr/bin/env python3
"""Tests for check-sources-root-layout.py: new root files fail even under the ceiling."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "check-sources-root-layout.py"
SPEC = importlib.util.spec_from_file_location("check_sources_root_layout", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
CHECKER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CHECKER)


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


class SourcesRootLayoutTests(unittest.TestCase):
    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.root = Path(self._dir.name)
        self.sources = self.root / CHECKER.SOURCES_ROOT
        (self.sources / "Chat").mkdir(parents=True)
        (self.sources / "Legacy.swift").write_text("// existing\n")
        (self.sources / "Old.swift").write_text("// existing\n")
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "-c", "user.name=t", "-c", "user.email=t@t", "add", ".")
        git(self.root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
        git(self.root, "branch", "base")

    def tearDown(self) -> None:
        self._dir.cleanup()

    def run_check(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--root", str(self.root), "--base", "base"],
            capture_output=True, text=True, check=False,
        )

    def commit(self) -> None:
        git(self.root, "add", "-A")
        git(self.root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "change")

    def test_existing_root_files_and_feature_dir_additions_pass(self) -> None:
        (self.sources / "Chat" / "New.swift").write_text("// feature\n")
        (self.sources / "Legacy.swift").write_text("// edited\n")
        self.commit()

        result = self.run_check()

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_new_root_file_fails_even_when_count_stays_under_baseline(self) -> None:
        (self.sources / "Old.swift").unlink()
        (self.sources / "Brand.swift").write_text("// new\n")
        self.commit()
        self.assertLessEqual(len(CHECKER.scan(self.root)), CHECKER.BASELINE)

        result = self.run_check()

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"{CHECKER.SOURCES_ROOT}/Brand.swift", result.stderr)
        self.assertIn("Onboarding/, MainWindow/, Chat/", result.stderr)
        self.assertIn("check-sources-root-layout.py", result.stderr)

    def test_uncommitted_tracked_root_file_and_rename_into_root_fail(self) -> None:
        (self.sources / "Chat" / "Moved.swift").write_text("// feature\n")
        self.commit()
        git(self.root, "branch", "-f", "base")
        git(self.root, "mv", f"{CHECKER.SOURCES_ROOT}/Chat/Moved.swift", f"{CHECKER.SOURCES_ROOT}/Moved.swift")

        result = self.run_check()

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"{CHECKER.SOURCES_ROOT}/Moved.swift", result.stderr)

    def test_untracked_root_file_fails_when_a_deletion_offsets_the_count(self) -> None:
        (self.sources / "Old.swift").unlink()
        (self.sources / "Untracked.swift").write_text("// new\n")

        result = self.run_check()

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"{CHECKER.SOURCES_ROOT}/Untracked.swift", result.stderr)


if __name__ == "__main__":
    unittest.main()
