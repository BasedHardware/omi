#!/usr/bin/env python3
"""Tests for check_pipeline_change_notes_retention.py."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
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


@contextlib.contextmanager
def _in_repo(root: Path):
    previous = Path.cwd()
    try:
        os.chdir(root)
        yield
    finally:
        os.chdir(previous)


class RetentionTests(unittest.TestCase):
    def test_count_thresholds_are_independent_of_dates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _git(root, "init", "-q")
            (root / retention.CHANGES_DIR).mkdir(parents=True)
            with _in_repo(root), mock.patch.dict(os.environ, {"GITHUB_EVENT_NAME": "pull_request"}):
                for count in (200, 201, 500, 501):
                    notes = [f"2000-01-01-note-{index}.md" for index in range(count - 1)] + ["2026-12-25-new.md"]
                    output = io.StringIO()
                    with (
                        self.subTest(count=count),
                        mock.patch.object(retention, "added_notes", return_value=notes[-1:]),
                        mock.patch.object(retention, "list_notes", return_value=notes),
                        contextlib.redirect_stdout(output),
                        contextlib.redirect_stderr(io.StringIO()),
                    ):
                        self.assertEqual(retention.main(["--base", "HEAD"]), int(count > 500))
                        self.assertEqual("::warning " in output.getvalue(), 200 < count <= 500)

    def test_weekly_retirement_dry_run_and_apply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _git(root, "init", "-q")
            changes = root / retention.CHANGES_DIR
            changes.mkdir(parents=True)
            bodies = {
                "2026-12-31-newest.md": "See 2026-12-01-parent.",
                "2026-12-17-boundary.md": "",
                "2026-12-16-expired.md": "",
                "2026-12-01-parent.md": "[child](2026-12-02-child.md)",
                "2026-12-02-child.md": "2026-12-01-parent",
                "2026-12-03-code.md": "",
                "2026-12-04-doc.md": "",
                "2026-12-05-runbook.md": "",
                "2026-12-06-route.md": "## Operator steps",
                "2026-12-07-alert.md": "Operator: check metrics",
                "2026-12-08-cycle.md": "2026-12-09-cycle",
                "2026-12-09-cycle.md": "2026-12-08-cycle.md",
                "2000-12-12-protected-step0-operator.md": "",
                "2000-12-12-long-finish-usage-coverage.md": "```promql\nup == 0\n```",
            }
            for name, body in bodies.items():
                (changes / name).write_text(body)
            (root / "code.py").write_text("# 2026-12-03-code.md")
            (root / "README.md").write_text("See `2026-12-04-doc`")
            (root / "runbook.md").write_text("changes/2026-12-05-runbook.")
            _git(root, "add", "-A")
            expected = ["2026-12-08-cycle.md", "2026-12-09-cycle.md", "2026-12-16-expired.md"]
            evidence = root / "body.md"
            for apply in (False, True):
                args = ["--prune-expired", "--days", "14"]
                if apply:
                    args.extend(["--apply", "--evidence-file", str(evidence)])
                with _in_repo(root), contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(retention.main(args), 0)
                self.assertEqual(json.loads(output.getvalue()), {"retired": expected})
                self.assertEqual(set(bodies) - set(retention.list_notes(root)), set(expected) if apply else set())
            for trailer in ("## Product invariants affected: none", "UI-Evidence: none", "Failure-Class: none"):
                self.assertIn(trailer, evidence.read_text().splitlines())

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
                with (
                    _in_repo(root),
                    contextlib.redirect_stdout(io.StringIO()) as stdout,
                    contextlib.redirect_stderr(stderr),
                    mock.patch.dict(os.environ, {"GITHUB_EVENT_NAME": event}),
                ):
                    code = retention.main(["--base", base])
                return code, stderr.getvalue() or ("warning" if "::warning " in stdout.getvalue() else "")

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
            self.assertIn("cap 500", stderr)
            # Main can reach the cap after the pull request passed. That must not eject a queue entry or turn main red.
            for event in ("merge_group", "push"):
                self.assertEqual(run(event=event), (0, "warning"))

    def test_missing_changes_dir_in_sparse_checkout_lists_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(retention.list_notes(Path(tmp)), [])


if __name__ == "__main__":
    unittest.main()
