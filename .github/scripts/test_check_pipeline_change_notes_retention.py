#!/usr/bin/env python3
"""Tests for check_pipeline_change_notes_retention.py."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).with_name("check_pipeline_change_notes_retention.py")
SPEC = importlib.util.spec_from_file_location("check_pipeline_change_notes_retention", SCRIPT)
assert SPEC and SPEC.loader
retention = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = retention
SPEC.loader.exec_module(retention)


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


class RetentionTests(unittest.TestCase):
    def test_within_cap_prunes_nothing(self) -> None:
        notes = [f"2026-11-{day:02d}-a.md" for day in range(1, 11)]
        self.assertEqual(retention.notes_to_prune(notes, cap=10, prune_to=5), [])

    def test_over_cap_prunes_oldest_down_to_target(self) -> None:
        notes = [f"2026-11-{day:02d}-a.md" for day in range(11, 0, -1)]
        self.assertEqual(
            retention.notes_to_prune(notes, cap=10, prune_to=7),
            ["2026-11-01-a.md", "2026-11-02-a.md", "2026-11-03-a.md", "2026-11-04-a.md"],
        )

    def test_prune_command_lists_full_paths(self) -> None:
        command = retention.prune_command(["2026-11-01-a.md"])
        self.assertIn(f"git rm \\\n  {retention.CHANGES_DIR}/2026-11-01-a.md", command)

    def test_references_outside_changes_dir_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _git(root, "init", "-q")
            changes = root / retention.CHANGES_DIR
            changes.mkdir(parents=True)
            for name in ("2026-11-01-kept.md", "2026-11-02-orphan.md", "2026-11-03-self.md"):
                (changes / name).write_text("# note\n", encoding="utf-8")
            (changes / "README.md").write_text("see 2026-11-02-orphan.md\n", encoding="utf-8")
            (changes / "2026-11-03-self.md").write_text("see 2026-11-02-orphan.md\n", encoding="utf-8")
            (root / "alerts.json").write_text('{"doc": "pipeline notes: 2026-11-01-kept.md"}\n', encoding="utf-8")
            _git(root, "add", "-A")

            notes = retention.list_notes(root)
            self.assertEqual(notes, ["2026-11-01-kept.md", "2026-11-02-orphan.md", "2026-11-03-self.md"])
            referenced = retention.referenced_names(root, notes)
            self.assertEqual(referenced, {"2026-11-01-kept.md"})
            self.assertEqual(
                retention.unreferenced_notes(notes, referenced),
                ["2026-11-02-orphan.md", "2026-11-03-self.md"],
            )

    def test_only_a_change_adding_an_unreferenced_note_over_the_cap_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _git(root, "init", "-q")
            _git(root, "config", "user.email", "t@example.com")
            _git(root, "config", "user.name", "t")
            changes = root / retention.CHANGES_DIR
            changes.mkdir(parents=True)
            # The base is already over the cap.
            for index in range(retention.MAX_UNREFERENCED_NOTES + 1):
                (changes / f"2026-10-01-old-{index:03d}.md").write_text("# note\n", encoding="utf-8")
            (root / "code.py").write_text("x = 1\n", encoding="utf-8")
            _git(root, "add", "-A")
            _git(root, "commit", "-q", "-m", "base")

            def run(base: str = "HEAD~1", event: str = "pull_request") -> tuple[int, str]:
                stderr = io.StringIO()
                cwd = os.getcwd()
                os.chdir(root)
                try:
                    with (
                        contextlib.redirect_stdout(io.StringIO()),
                        contextlib.redirect_stderr(stderr),
                        mock.patch.dict(os.environ, {"GITHUB_EVENT_NAME": event}),
                    ):
                        code = retention.main(["--base", base])
                finally:
                    os.chdir(cwd)
                return code, stderr.getvalue()

            (root / "code.py").write_text("x = 2\n", encoding="utf-8")
            _git(root, "commit", "-q", "-am", "no note")
            self.assertEqual(run(), (0, ""))

            (changes / "2026-12-01-referenced.md").write_text("# note\n", encoding="utf-8")
            (root / "code.py").write_text("# see 2026-12-01-referenced.md\n", encoding="utf-8")
            _git(root, "add", "-A")
            _git(root, "commit", "-q", "-m", "referenced note")
            self.assertEqual(run(), (0, ""))

            (changes / "2026-12-02-new.md").write_text("# note\n", encoding="utf-8")
            _git(root, "add", "-A")
            _git(root, "commit", "-q", "-m", "unreferenced note")
            code, stderr = run()
            self.assertEqual(code, 1)
            self.assertIn(f"git rm \\\n  {retention.CHANGES_DIR}/2026-10-01-old-000.md", stderr)
            self.assertNotIn("2026-12-02-new.md", stderr)
            # Main can reach the cap after the pull request passed. That must not eject a queue entry or turn main red.
            for event in ("merge_group", "push"):
                self.assertEqual(run(event=event), (0, stderr))

    def test_missing_changes_dir_in_sparse_checkout_lists_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(retention.list_notes(Path(tmp)), [])


if __name__ == "__main__":
    unittest.main()
