#!/usr/bin/env python3
"""Unit tests for the Hygiene red-line path notice check."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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

    def test_cli_emits_warning_and_exits_zero(self) -> None:
        script = Path(__file__).resolve().parent / "check_red_line_paths.py"
        with tempfile.TemporaryDirectory() as tmp:
            cf = Path(tmp) / "changed.txt"
            cf.write_text("backend/routers/payment.py\nbackend/utils/support/dsar_export.py\n", encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(script), "--changed-files", str(cf)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("::warning file=backend/routers/payment.py::RED-LINE (payments / billing)", proc.stdout)
            self.assertIn("::warning file=backend/utils/support/dsar_export.py::RED-LINE (DSAR / user data export)", proc.stdout)

    def test_non_red_line_files_stay_quiet(self) -> None:
        self.assertEqual(check_red_line_paths.match_red_line_paths(["backend/routers/apps.py", "README.md"]), [])


if __name__ == "__main__":
    unittest.main()
