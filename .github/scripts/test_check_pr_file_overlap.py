#!/usr/bin/env python3
"""Unit tests for .github/scripts/check_pr_file_overlap.py (Footgun Class 6)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_pr_file_overlap as mod  # noqa: E402


class PRFileOverlapGuardTest(unittest.TestCase):
    def test_warns_when_three_or_more_non_generated_files_overlap(self) -> None:
        mine = [
            "backend/utils/a.py",
            "backend/utils/b.py",
            "backend/utils/c.py",
            "backend/utils/only_mine.py",
        ]
        others = [
            mod.normalize_open_pr(
                {
                    "number": 29100,
                    "title": "refactor: touch a, b, c",
                    "headRefName": "lane/other-refactor",
                    "isDraft": False,
                    "files": [
                        {"path": "backend/utils/a.py"},
                        {"path": "backend/utils/b.py"},
                        {"path": "backend/utils/c.py"},
                        {"path": "backend/utils/other.py"},
                    ],
                }
            ),
            mod.normalize_open_pr(
                {
                    "number": 29101,
                    "title": "chore: only two overlap",
                    "headRefName": "lane/small-overlap",
                    "isDraft": False,
                    "files": ["backend/utils/a.py", "backend/utils/b.py"],
                }
            ),
        ]
        collisions = mod.find_overlaps(mine, others, current_pr_number=29200)
        self.assertEqual(len(collisions), 1)
        self.assertEqual(collisions[0].pr_number, 29100)
        self.assertEqual(
            collisions[0].shared_files,
            ("backend/utils/a.py", "backend/utils/b.py", "backend/utils/c.py"),
        )
        warning = mod.format_warning(collisions[0])
        self.assertIn("::warning title=PR overlap with #29100::", warning)
        self.assertIn("backend/utils/a.py", warning)
        self.assertIn("backend/utils/c.py", warning)

    def test_excludes_generated_files_and_skips_drafts_and_self(self) -> None:
        mine = [
            "backend/utils/a.py",
            "backend/utils/b.py",
            "package-lock.json",
            "app/lib/l10n/app_localizations_en.dart",
            "app/lib/models/foo.g.dart",
            "backend/deploy/runtime_env.yaml",
        ]
        others = [
            mod.normalize_open_pr(
                {
                    "number": 29110,
                    "title": "chore: generated churn only brings overlap to 2 real files",
                    "headRefName": "lane/gen-churn",
                    "isDraft": False,
                    "files": list(mine),
                }
            ),
            mod.normalize_open_pr(
                {
                    "number": 29111,
                    "title": "wip: draft touching everything",
                    "headRefName": "lane/draft-pr",
                    "isDraft": True,
                    "files": ["backend/utils/a.py", "backend/utils/b.py", "backend/utils/c.py"],
                }
            ),
            mod.normalize_open_pr(
                {
                    "number": 29200,
                    "title": "self PR",
                    "headRefName": "lane/self",
                    "isDraft": False,
                    "files": ["backend/utils/a.py", "backend/utils/b.py", "backend/utils/c.py"],
                }
            ),
        ]
        collisions = mod.find_overlaps(
            mine + ["backend/utils/c.py"],
            others,
            current_pr_number=29200,
        )
        # 29110 only shares 2 non-generated files (a.py, b.py), 29111 is draft, 29200 is self.
        self.assertEqual(collisions, [])

    def test_warns_on_shared_sca_ticket_even_with_zero_file_overlap(self) -> None:
        others = [
            mod.normalize_open_pr(
                {
                    "number": 29150,
                    "title": "fix(pipeline): handle retry storm (SCA-9876)",
                    "headRefName": "lane/retry-fix",
                    "isDraft": False,
                    "files": ["backend/utils/other.py"],
                }
            )
        ]
        tickets = mod.extract_ticket_ids(
            title="chore: follow-up work",
            head_ref="lane/sca-9876-part2",
            body="Background mentions SCA-1111 in prose.\nTicket: SCA-9876\n",
        )
        self.assertEqual(tickets, {"SCA-9876"})
        collisions = mod.find_overlaps(
            ["backend/utils/different.py"],
            others,
            current_pr_number=29200,
            current_tickets=tickets,
        )
        self.assertEqual(len(collisions), 1)
        self.assertEqual(collisions[0].pr_number, 29150)
        self.assertEqual(collisions[0].shared_tickets, ("SCA-9876",))
        warning = mod.format_warning(collisions[0])
        self.assertIn("SCA-9876", warning)
        self.assertIn("#29150", warning)

    def test_cli_fixture_emits_warning_and_exits_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            changed = tmp_path / "changed.txt"
            changed.write_text("backend/a.py\nbackend/b.py\nbackend/c.py\n", encoding="utf-8")
            open_prs = tmp_path / "open_prs.json"
            open_prs.write_text(
                json.dumps(
                    [
                        {
                            "number": 29300,
                            "title": "SCA-4242 sibling",
                            "head_ref": "lane/sibling",
                            "draft": False,
                            "files": ["backend/a.py", "backend/b.py", "backend/c.py"],
                        }
                    ]
                ),
                encoding="utf-8",
            )
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = mod.main(
                    [
                        "--changed-files",
                        str(changed),
                        "--open-prs-file",
                        str(open_prs),
                        "--pr-number",
                        "29305",
                        "--pr-title",
                        "SCA-4242 mine",
                    ]
                )
            self.assertEqual(code, 0)
            text = out.getvalue()
            self.assertIn("::warning title=PR overlap with #29300::", text)
            self.assertIn("SCA-4242", text)
            self.assertIn("3 identical non-generated file(s)", text)

    def test_cli_fails_open_on_github_api_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            changed = Path(tmp) / "changed.txt"
            changed.write_text("backend/a.py\n", encoding="utf-8")
            env_patch = {"GITHUB_TOKEN": "fake-token", "GITHUB_REPOSITORY": "BasedHardware/omi"}
            out = io.StringIO()
            with mock.patch.dict(os.environ, env_patch, clear=False):
                with mock.patch.object(
                    mod,
                    "fetch_open_prs_graphql",
                    side_effect=urllib.error.URLError("simulated outage"),
                ):
                    with contextlib.redirect_stdout(out):
                        code = mod.main(["--changed-files", str(changed), "--pr-number", "29305"])
            self.assertEqual(code, 0)
            self.assertIn("fail-open", out.getvalue())

    def test_cli_skips_cleanly_in_local_offline_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            changed = Path(tmp) / "changed.txt"
            changed.write_text("backend/a.py\n", encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = mod.main(["--changed-files", str(changed), "--offline", "--json"])
            self.assertEqual(code, 0)
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["status"], "skipped")
            self.assertEqual(payload["collisions"], [])


if __name__ == "__main__":
    unittest.main()
