#!/usr/bin/env python3
"""Unit tests for the Hygiene red-line path notice check."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_red_line_paths  # noqa: E402


class RedLinePathsTest(unittest.TestCase):
    def test_matches_payment_dsar_and_bulk_notification_paths(self) -> None:
        paths = [
            "backend/routers/payment.py",
            "backend/utils/support/dsar_export.py",
            "backend/utils/support/dsar_export_audio.py",
            "backend/utils/notifications.py",
            "backend/utils/notification_text.py",
            "backend/routers/apps.py",
        ]
        hits = check_red_line_paths.match_red_line_paths(paths)
        self.assertEqual(
            [p for p, _ in hits],
            [
                "backend/routers/payment.py",
                "backend/utils/support/dsar_export.py",
                "backend/utils/support/dsar_export_audio.py",
                "backend/utils/notifications.py",
                "backend/utils/notification_text.py",
            ],
        )

    approval = "David-Payment-Approval: https://github.com/example/repo/issues/1#issuecomment-2"

    def run_check(self, paths, body=""):
        with tempfile.TemporaryDirectory() as tmp:
            files = Path(tmp) / "changed.txt"
            files.write_text("\n".join(paths), encoding="utf-8")
            draft = Path(tmp) / "body.md"
            draft.write_text(body, encoding="utf-8")
            return subprocess.run(
                [sys.executable, check_red_line_paths.__file__, "--changed-files", files, "--pr-body-file", draft],
                capture_output=True,
                text=True,
            )

    def test_payment_needs_own_link_line(self):
        for body in (
            "",
            "David-Payment-Approval: yes",
            "Example: " + self.approval,
            "David-Payment-Approval: https://<host>/<approval>",
        ):
            with self.subTest(body=body):
                proc = self.run_check(["backend/routers/payment.py", "backend/utils/notifications.py"], body)
                self.assertEqual(proc.returncode, 1, proc.stderr)
                self.assertIn("::error file=backend/routers/payment.py", proc.stdout)
                self.assertIn("explicit David approval", proc.stdout)
                self.assertIn("David-Payment-Approval: https://", proc.stdout)
                self.assertIn("cannot verify David wrote", proc.stdout)
                self.assertIn("::warning file=backend/utils/notifications.py", proc.stdout)

    def test_payment_with_record_passes(self):
        proc = self.run_check(["backend/routers/payment.py"], f"Summary\r\n{self.approval}\r\nTests")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("::error", proc.stdout)

    def test_other_paths_only_warn(self):
        paths = [
            "backend/utils/support/dsar_export_audio.py",
            "backend/utils/notifications.py",
            "backend/utils/other/notifications.py",
            "backend/utils/notification_text.py",
            "backend/utils/llm/notifications.py",
            "backend/utils/llm/proactive_notification.py",
        ]
        proc = self.run_check(paths)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for path in paths:
            self.assertIn(f"::warning file={path}::", proc.stdout)

    @patch.dict(os.environ, GITHUB_REPOSITORY="example/repo")
    @patch("subprocess.check_output")
    def test_queue_checks_each_payment_merge(self, output):
        def response(sha, body):
            return json.dumps([[dict(number=1, head=dict(sha=sha), base=dict(ref="main"), state="open", body=body)]])

        output.side_effect = [
            "previous second\nbase first\n",
            response("second", self.approval),
            response("first", None),
        ]
        self.assertEqual(check_red_line_paths.check_queue("base", "head"), 1)
        output.side_effect = ["base first\n", response("first", self.approval)]
        self.assertEqual(check_red_line_paths.check_queue("base", "head"), 0)
        output.side_effect = ["base first\n", response("unrelated", self.approval)]
        self.assertEqual(check_red_line_paths.check_queue("base", "head"), 1)
        output.side_effect = [""]
        self.assertEqual(check_red_line_paths.check_queue("base", "head"), 0)

    def test_non_red_line_files_stay_quiet(self) -> None:
        self.assertEqual(check_red_line_paths.match_red_line_paths(["backend/routers/apps.py", "README.md"]), [])


if __name__ == "__main__":
    unittest.main()
