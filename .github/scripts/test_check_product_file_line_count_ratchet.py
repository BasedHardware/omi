#!/usr/bin/env python3
"""Behavioral tests for the base-derived oversized product-file ratchet."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT_DIR = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location(
    "product_file_line_count_ratchet",
    SCRIPT_DIR / "check_product_file_line_count_ratchet.py",
)
assert SPEC and SPEC.loader
RATCHET = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = RATCHET
SPEC.loader.exec_module(RATCHET)


class ProductFileLineCountRatchetTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "ratchet-test@example.invalid")
        self.git("config", "user.name", "Ratchet Test")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def git(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", *args],
            cwd=self.root,
            check=True,
            capture_output=True,
            text=True,
            env=RATCHET.clean_git_env(),
        )

    def write_source(self, relative: str, lines: int) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("line\n" * lines, encoding="utf-8")

    def commit_base(self) -> str:
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        return self.git("rev-parse", "HEAD").stdout.strip()

    def evaluate(self, base: str, changed: set[str], body: str = "") -> list[str]:
        return self.evaluate_with_warnings(base, changed, body)[0]

    def evaluate_with_warnings(self, base: str, changed: set[str], body: str = "") -> tuple[list[str], str]:
        """Return fatal failures alongside anything the check merely warned about."""

        exceptions, parse_failures = RATCHET.parse_exceptions(body)
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            failures = RATCHET.evaluate_changes(self.root, base, changed, exceptions)
        return parse_failures + failures, stream.getvalue()

    def test_rejects_oversized_growth_with_exact_suggestion(self) -> None:
        relative = "backend/routers/large.py"
        self.write_source(relative, 1500)
        base = self.commit_base()
        self.write_source(relative, 1501)

        failures = self.evaluate(base, {relative})

        self.assertEqual(len(failures), 1)
        self.assertIn("grew from 1500 to 1501", failures[0])
        self.assertIn(f"Line-Count-Exception: {relative} | 1500 -> 1501", failures[0])

    def test_exact_exception_approves_growth_without_repository_metadata(self) -> None:
        relative = "desktop/macos/Desktop/Sources/MainWindow/Large.swift"
        self.write_source(relative, 1600)
        base = self.commit_base()
        self.write_source(relative, 1625)
        body = f"Line-Count-Exception: {relative} | 1600 -> 1625 | Citation layout remains at its owner."

        self.assertEqual(self.evaluate(base, {relative}, body), [])
        self.assertFalse((self.root / ".github").exists())

    def test_threshold_crossing_requires_exception(self) -> None:
        relative = "desktop/macos/Desktop/Sources/NewCoordinator.swift"
        self.write_source(relative, 1499)
        base = self.commit_base()
        self.write_source(relative, 1500)

        failures = self.evaluate(base, {relative})

        self.assertEqual(len(failures), 1)
        self.assertIn("1499 to 1500", failures[0])

    def test_new_oversized_file_uses_zero_as_base(self) -> None:
        placeholder = "backend/routers/existing.py"
        self.write_source(placeholder, 1)
        base = self.commit_base()
        relative = "backend/routers/new_large.py"
        self.write_source(relative, 1500)
        body = f"Line-Count-Exception: {relative} | 0 -> 1500 | New generated-free router boundary."

        self.assertEqual(self.evaluate(base, {relative}, body), [])

    def test_reduction_and_split_ratchet_down_automatically(self) -> None:
        reduced = "backend/routers/reduced.py"
        split = "desktop/macos/Desktop/Sources/Split.swift"
        self.write_source(reduced, 1800)
        self.write_source(split, 1700)
        base = self.commit_base()
        self.write_source(reduced, 1600)
        self.write_source(split, 1499)

        self.assertEqual(self.evaluate(base, {reduced, split}), [])

    def test_synthetic_merge_honors_a_concurrent_target_branch_reduction(self) -> None:
        relative = "backend/routers/concurrent.py"
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(f"base-{index}\n" for index in range(1600)), encoding="utf-8")
        common = self.commit_base()

        self.git("checkout", "-qb", "candidate")
        with path.open("a", encoding="utf-8") as source:
            source.write("".join(f"candidate-{index}\n" for index in range(10)))
        self.git("add", relative)
        self.git("commit", "-qm", "candidate growth")
        head = self.git("rev-parse", "HEAD").stdout.strip()

        self.git("checkout", "-qb", "target", common)
        path.write_text("".join(f"base-{index}\n" for index in range(100, 1600)), encoding="utf-8")
        self.git("add", relative)
        self.git("commit", "-qm", "target reduction")
        base = self.git("rev-parse", "HEAD").stdout.strip()

        candidate_tree = RATCHET.synthetic_merge_tree(self.root, base, head)
        failures = RATCHET.evaluate_changes(
            self.root,
            base,
            {relative},
            {},
            candidate_ref=candidate_tree,
        )

        absent = "backend/routers/absent.py"
        wanted = [(base, relative), (base, absent), (candidate_tree, relative)]
        self.assertEqual(
            RATCHET.source_counts_at_refs(self.root, wanted),
            {(base, relative): 1500, (base, absent): None, (candidate_tree, relative): 1510},
        )
        self.assertEqual(len(failures), 1)
        self.assertIn("grew from 1500 to 1510", failures[0])

    def test_counts_match_text_mode_and_use_one_git_process(self) -> None:
        sources = {
            "backend/a/empty.py": b"",
            "backend/a/no_final_newline.py": b"x\ny",
            "backend/a/crlf.py": b"x\r\ny\r\n",
            "backend/a/lone_cr.py": b"x\ry\n",
            "backend/a/with space.py": b"missing\n",
        }
        for relative, content in sources.items():
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        base = self.commit_base()
        with patch.object(RATCHET.subprocess, "run", wraps=subprocess.run) as run:
            counts = RATCHET.source_counts_at_refs(self.root, [(base, relative) for relative in sources])
        self.assertEqual(run.call_count, 1)
        self.assertEqual(counts, {(base, relative): RATCHET.source_count(self.root, relative) for relative in sources})
        (self.root / "backend/a/latin.py").write_bytes(b"\xe9\n")
        base = self.commit_base()
        with self.assertRaises(UnicodeDecodeError):
            RATCHET.source_counts_at_refs(self.root, [(base, "backend/a/latin.py")])

    def test_rejects_malformed_and_duplicate_exceptions(self) -> None:
        growing = "backend/routers/growing.py"
        self.write_source(growing, 1500)
        base = self.commit_base()
        self.write_source(growing, 1510)
        body = "\n".join(
            [
                "Line-Count-Exception: malformed",
                f"Line-Count-Exception: {growing} | 1500 -> 1510 | First declaration is the binding one.",
                f"Line-Count-Exception: {growing} | 1500 -> 1600 | Duplicate declaration is rejected.",
            ]
        )

        failures = self.evaluate(base, {growing}, body)

        self.assertTrue(any("malformed" in failure for failure in failures))
        self.assertTrue(any("duplicate" in failure for failure in failures))

    def test_base_drift_keeps_a_correct_declaration_valid(self) -> None:
        """The target branch moving must not invalidate an unchanged authored delta."""

        relative = "backend/routers/drifting.py"
        # The author declared 1600 -> 1610 against the base they branched from; the target branch
        # has since grown by five lines, so the same edit now reads as 1605 -> 1615.
        self.write_source(relative, 1605)
        base = self.commit_base()
        self.write_source(relative, 1615)
        body = f"Line-Count-Exception: {relative} | 1600 -> 1610 | Extracted helper keeps the owner readable."

        self.assertEqual(self.evaluate(base, {relative}, body), [])

    def test_growth_beyond_the_declared_allowance_still_fails(self) -> None:
        relative = "backend/routers/overrun.py"
        self.write_source(relative, 1605)
        base = self.commit_base()
        self.write_source(relative, 1620)
        body = f"Line-Count-Exception: {relative} | 1600 -> 1610 | Extracted helper keeps the owner readable."

        failures = self.evaluate(base, {relative}, body)

        self.assertEqual(len(failures), 1)
        self.assertIn("declares growth of 10 line(s)", failures[0])
        self.assertIn("grows 15 line(s)", failures[0])
        self.assertIn("(1605 -> 1620)", failures[0])

    def test_growth_beyond_the_allowance_and_drift_tolerance_still_fails(self) -> None:
        relative = "backend/routers/overrun.py"
        self.write_source(relative, 1605)
        base = self.commit_base()
        self.write_source(relative, 1620)
        body = f"Line-Count-Exception: {relative} | 1600 -> 1610 | Extracted helper keeps the owner readable."

        failures = self.evaluate(base, {relative}, body)

        self.assertEqual(len(failures), 1)
        self.assertIn("declares growth of 10 line(s)", failures[0])
        self.assertIn("grows 15 line(s)", failures[0])
        self.assertIn("(1605 -> 1620)", failures[0])
        self.assertIn(
            f"'Line-Count-Exception: {relative} | 1605 -> 1620 | Extracted helper keeps the owner readable.'",
            failures[0],
        )

    def test_target_branch_editing_the_same_file_keeps_a_correct_declaration_valid(self) -> None:
        """A target-branch edit moves the signed delta by a line or two without changing the author's work.

        Repo Checks failed three pull requests this way in the 24 hours to 2026-12-02 (#26700, #26332,
        #26205): the author approved a growth allowance, the target branch edited the same file, and
        the same hunks then read as a larger delta on the unchanged head.
        """

        relative = "backend/routers/churned.py"
        self.write_source(relative, 1490)
        base = self.commit_base()
        self.write_source(relative, 1503)
        body = f"Line-Count-Exception: {relative} | 1600 -> 1610 | Extracted helper keeps the owner readable."

        failures, warnings = self.evaluate_with_warnings(base, {relative}, body)

        self.assertEqual(failures, [])
        self.assertIn("within the 4-line merge-drift tolerance", warnings)
        self.assertIn(f"'Line-Count-Exception: {relative} | 1490 -> 1503 |", warnings)

    def test_drift_beyond_the_tolerance_still_fails(self) -> None:
        """Churn is bounded: five lines past the allowance is a stale approval, not drift."""

        relative = "backend/routers/churn-overrun.py"
        self.write_source(relative, 1490)
        base = self.commit_base()
        self.write_source(relative, 1505)
        body = f"Line-Count-Exception: {relative} | 1600 -> 1610 | Extracted helper keeps the owner readable."

        failures = self.evaluate(base, {relative}, body)

        self.assertEqual(len(failures), 1)
        self.assertIn("grows 15 line(s)", failures[0])
        self.assertIn("past the 4-line merge-drift tolerance", failures[0])

    def test_actual_growth_below_the_declared_allowance_passes(self) -> None:
        relative = "backend/routers/shrunken.py"
        self.write_source(relative, 1600)
        base = self.commit_base()
        self.write_source(relative, 1605)
        body = f"Line-Count-Exception: {relative} | 1600 -> 1620 | Declared allowance was trimmed before review."

        self.assertEqual(self.evaluate(base, {relative}, body), [])

    def test_unused_exception_for_unchanged_source_warns_instead_of_failing(self) -> None:
        """The target branch can absorb the edit, stranding a previously mandatory declaration."""

        growing = "backend/routers/growing.py"
        absorbed = "backend/routers/absorbed.py"
        self.write_source(growing, 1500)
        self.write_source(absorbed, 1600)
        base = self.commit_base()
        self.write_source(growing, 1510)
        body = "\n".join(
            [
                f"Line-Count-Exception: {growing} | 1500 -> 1510 | Extracted helper keeps the owner readable.",
                f"Line-Count-Exception: {absorbed} | 1600 -> 1620 | Target branch absorbed an equivalent edit.",
            ]
        )

        failures, warnings = self.evaluate_with_warnings(base, {growing}, body)

        self.assertEqual(failures, [])
        self.assertIn("WARN", warnings)
        self.assertIn(f"unused exception for unchanged source {absorbed}", warnings)

    def test_unused_exception_for_a_still_listed_source_warns_instead_of_failing(self) -> None:
        """The real absorbed-edit shape: `base...head` keeps the path in the changed list."""

        absorbed = "backend/routers/absorbed.py"
        self.write_source(absorbed, 1600)
        base = self.commit_base()
        body = f"Line-Count-Exception: {absorbed} | 1600 -> 1620 | Target branch absorbed an equivalent edit."

        failures, warnings = self.evaluate_with_warnings(base, {absorbed}, body)

        self.assertEqual(failures, [])
        self.assertIn("WARN", warnings)
        self.assertIn(f"unused exception for {absorbed}", warnings)
        self.assertIn("do not require approval", warnings)

    def test_excludes_tests_generated_and_vendored_paths(self) -> None:
        excluded = [
            "backend/tests/test_big.py",
            "backend/routers/generated.gen.py",
            "backend/routers/../escaped.py",
            "desktop/macos/Desktop/Generated/Big.swift",
            "desktop/macos/Desktop/.build/checkouts/Vendor.swift",
            "app/lib/gen/assets.gen.dart",
            "app/lib/pages/chat/page.g.dart",
            "app/lib/backend/schema/gen/schema.dart",
            "app/lib/l10n/app_localizations.dart",
            "app/lib/l10n/app_localizations_en.dart",
            "app/lib/gen_l10n/app_localizations.dart",
            "app/lib/firebase_options.dart",
            "app/lib/firebase_options_dev.dart",
            "app/lib/firebase_options_local.dart",
            "app/test/unit/big_test.dart",
        ]

        for relative in excluded:
            self.assertFalse(RATCHET.is_product_source(relative), relative)

    def test_hand_written_app_lib_dart_is_product_source(self) -> None:
        included = [
            "app/lib/pages/chat/page.dart",
            "app/lib/utils/app_localizations_helper.dart",
            "app/lib/services/capture/capture_controller.dart",
            "app/lib/main.dart",
        ]
        for relative in included:
            self.assertTrue(RATCHET.is_product_source(relative), relative)

    def test_rejects_oversized_dart_growth_with_exact_suggestion(self) -> None:
        relative = "app/lib/pages/settings/wrapped_2025_page.dart"
        self.write_source(relative, 1500)
        base = self.commit_base()
        self.write_source(relative, 1501)

        failures = self.evaluate(base, {relative})

        self.assertEqual(len(failures), 1)
        self.assertIn("grew from 1500 to 1501", failures[0])
        self.assertIn(f"Line-Count-Exception: {relative} | 1500 -> 1501", failures[0])

    def test_dart_under_threshold_is_unconstrained(self) -> None:
        relative = "app/lib/utils/date_formats.dart"
        self.write_source(relative, 200)
        base = self.commit_base()
        self.write_source(relative, 1499)

        self.assertEqual(self.evaluate(base, {relative}), [])

    def test_new_oversized_dart_file_is_refused_without_declaration(self) -> None:
        placeholder = "app/lib/main.dart"
        self.write_source(placeholder, 1)
        base = self.commit_base()
        relative = "app/lib/pages/settings/new_giant_page.dart"
        self.write_source(relative, 1500)

        failures = self.evaluate(base, {relative})

        self.assertEqual(len(failures), 1)
        self.assertIn("a new app/lib file has 1500 lines", failures[0])

    def test_new_app_lib_file_is_capped_at_500_lines(self) -> None:
        placeholder = "app/lib/main.dart"
        self.write_source(placeholder, 1)
        base = self.commit_base()
        at_cap, over = "app/lib/services/wals/at_cap.dart", "app/lib/services/wals/over_cap.dart"
        self.write_source(at_cap, 500)
        self.write_source(over, 501)
        body = f"Line-Count-Exception: {over} | 0 -> 501 | A declaration does not lift the new-file cap."

        failures = self.evaluate(base, {at_cap, over}, body)

        self.assertEqual(len(failures), 1)
        self.assertIn(f"{over}: a new app/lib file has 501 lines", failures[0])
        self.assertIn("at most 500", failures[0])

    def test_existing_app_lib_file_keeps_the_threshold_regime(self) -> None:
        relative = "app/lib/services/wals/grown.dart"
        self.write_source(relative, 400)
        base = self.commit_base()
        self.write_source(relative, 900)

        self.assertEqual(self.evaluate(base, {relative}), [])

    def test_new_file_cap_is_app_lib_only(self) -> None:
        placeholder = "backend/main.py"
        self.write_source(placeholder, 1)
        base = self.commit_base()
        relative = "backend/utils/new_module.py"
        self.write_source(relative, 900)

        self.assertEqual(self.evaluate(base, {relative}), [])

    def test_dart_exception_approves_oversized_growth(self) -> None:
        relative = "app/lib/services/capture/capture_controller.dart"
        self.write_source(relative, 1600)
        base = self.commit_base()
        self.write_source(relative, 1625)
        body = f"Line-Count-Exception: {relative} | 1600 -> 1625 | Capture session ownership stays in one file."

        self.assertEqual(self.evaluate(base, {relative}, body), [])

    def test_parser_rejects_short_reason_and_unsupported_path(self) -> None:
        _, failures = RATCHET.parse_exceptions(
            "\n".join(
                [
                    "Line-Count-Exception: README.md | 0 -> 1500 | Long enough reason.",
                    "Line-Count-Exception: backend/routers/large.py | 1500 -> 1501 | short",
                ]
            )
        )

        self.assertEqual(len(failures), 2)

    def test_repository_has_no_mutable_baseline_ledger(self) -> None:
        ledger = SCRIPT_DIR / "product_file_line_count_ratchet_baseline"
        self.assertEqual(list(ledger.glob("*.json")), [])

    def test_git_subprocess_environment_drops_hook_redirects(self) -> None:
        original = RATCHET.os.environ.copy()
        try:
            RATCHET.os.environ["GIT_DIR"] = "/wrong/repository"
            RATCHET.os.environ["GIT_WORK_TREE"] = "/wrong/worktree"
            RATCHET.os.environ["GIT_COMMON_DIR"] = "/wrong/common-directory"
            RATCHET.os.environ["GIT_INDEX_FILE"] = "/wrong/index"
            cleaned = RATCHET.clean_git_env()
        finally:
            RATCHET.os.environ.clear()
            RATCHET.os.environ.update(original)

        self.assertNotIn("GIT_DIR", cleaned)
        self.assertNotIn("GIT_WORK_TREE", cleaned)
        self.assertNotIn("GIT_COMMON_DIR", cleaned)
        self.assertNotIn("GIT_INDEX_FILE", cleaned)


if __name__ == "__main__":
    unittest.main()
