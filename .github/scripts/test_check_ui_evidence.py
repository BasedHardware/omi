#!/usr/bin/env python3
"""Hermetic Git fixtures for the UI screenshot evidence contract."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("ui_evidence", SCRIPT_DIR / "check_ui_evidence.py")
assert SPEC and SPEC.loader
CHECK = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = CHECK
SPEC.loader.exec_module(CHECK)
UI_FILE = "desktop/macos/Desktop/Sources/Chat/HomeView.swift"
IMAGE = ".agent-artifacts/ui-evidence/test-branch/001-desktop-macos-chat-home.png"


class UIEvidenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.git("init", "-q")
        self.write("README.md", "Fixture\n")
        self.write(UI_FILE, "original\n")
        self.commit()
        self.base = self.git("rev-parse", "HEAD").stdout.strip()
        self.git("update-ref", "refs/remotes/origin/main", self.base)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def git(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", "-c", "user.name=UI Evidence Test", "-c", "user.email=ui-test@example.invalid", *args],
            cwd=self.root, env=CHECK.clean_git_env(), check=True, capture_output=True, text=True,
        )

    def commit_git_only_path(self, relative: str, text: str) -> None:
        """Commit a Git-valid path that the host filesystem may reject."""
        head = self.git("rev-parse", "HEAD").stdout.strip()
        ref = self.git("symbolic-ref", "HEAD").stdout.strip()
        message = b"fixture"
        payload = text.encode("utf-8")
        stream = (
            f"commit {ref}\n"
            "committer UI Evidence Test <ui-test@example.invalid> 1700000000 +0000\n"
            f"data {len(message)}\n"
        ).encode("ascii")
        stream += message
        stream += (
            f"\nfrom {head}\n"
            f"M 100644 inline {json.dumps(relative)}\n"
            f"data {len(payload)}\n"
        ).encode("ascii")
        stream += payload + b"\n\n"
        subprocess.run(
            ["git", "fast-import", "--quiet"],
            cwd=self.root,
            env=CHECK.clean_git_env(),
            input=stream,
            check=True,
            capture_output=True,
        )

    def write(self, relative: str, text: str) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def commit(self) -> None:
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")

    def add_ui(self) -> None:
        self.write(UI_FILE, "modified\n")

    def add_image(self, relative: str = IMAGE) -> None:
        # Deliberately not PNG bytes: content inspection is outside this gate.
        self.write(relative, "image content is not inspected\n")
        entry = {
            "file": Path(relative).name,
            "platform": "desktop-macos",
            "description": "Chat home",
            "captured_by": "agent",
            "source": "visual-audit",
        }
        self.write(str(Path(relative).parent / "evidence.json"), json.dumps({"version": 1, "images": [entry]}, indent=2) + "\n")

    def run_check(self, body: str = "", *, absent_body: bool = False) -> subprocess.CompletedProcess[str]:
        # Keep check inputs outside the repository so no fixture commit includes them.
        with tempfile.TemporaryDirectory() as inputs:
            files = Path(inputs) / "changed-files.txt"
            files.write_text(self.git("diff", "--name-only", "--no-renames", f"{self.base}...HEAD").stdout, encoding="utf-8")
            body_file = Path(inputs) / "body.md"
            if not absent_body:
                body_file.write_text(body, encoding="utf-8")
            return subprocess.run(
                [sys.executable, str(SCRIPT_DIR / "check_ui_evidence.py"), "--root", str(self.root), "--changed-files", str(files), "--base", "origin/main", "--head", "HEAD", "--pr-body-file", str(body_file)],
                env=CHECK.clean_git_env(), capture_output=True, text=True, check=False,
            )

    def assert_pass(self, result: subprocess.CompletedProcess[str]) -> None:
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("OK:", result.stdout)

    def assert_fail(self, result: subprocess.CompletedProcess[str], message: str) -> None:
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(message, result.stderr)
        self.assertIn(CHECK.CONTRACT, result.stderr)

    def run_bloat_check(self, base: str = "origin/main") -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT_DIR / "check_ui_evidence_bloat.py"), "--base", base],
            cwd=self.root, env=CHECK.clean_git_env(), capture_output=True, text=True, check=False,
        )

    def test_bloat_allows_only_this_prs_small_evidence_set(self) -> None:
        self.add_image(".agent-artifacts/ui-evidence/older-pr/screenshot.png")
        self.commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.add_image()
        self.commit()
        # Win32 rejects control characters in working-tree paths, but Git tree
        # objects allow them and the bloat parser must remain NUL-safe.
        self.commit_git_only_path(
            ".agent-artifacts/ui-evidence/test-branch/nested/extra\nview.png", "screenshot"
        )
        result = self.run_bloat_check()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_bloat_rejects_multiple_top_level_directories(self) -> None:
        self.add_image()
        self.add_image(".agent-artifacts/ui-evidence/another-pr/screenshot.png")
        self.commit()
        result = self.run_bloat_check()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("touches 2 top-level evidence directories (limit 1)", result.stderr)
        self.assertIn("'another-pr', 'test-branch'", result.stderr)
        self.assertIn("Remove unrelated .agent-artifacts/ui-evidence/ history", result.stderr)

    def test_bloat_caps_additions_and_edits_at_50_and_excludes_deletions(self) -> None:
        directory = ".agent-artifacts/ui-evidence/test-branch"
        self.write(f"{directory}/existing.png", "old")
        self.write(f"{directory}/delete.png", "old")
        self.commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("rm", f"{directory}/delete.png")
        self.write(f"{directory}/existing.png", "new")
        for number in range(49):
            self.write(f"{directory}/added-{number}.png", "screenshot")
        self.commit()
        result = self.run_bloat_check()
        self.assertEqual(result.returncode, 0, result.stderr)

        self.write(f"{directory}/added-49.png", "screenshot")
        self.commit()
        result = self.run_bloat_check()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("adds or modifies 51 evidence files (limit 50)", result.stderr)

    def test_bloat_allows_pure_multi_directory_deletions(self) -> None:
        for slug in ("slug-a", "slug-b", "slug-c"):
            self.write(f".agent-artifacts/ui-evidence/{slug}/shot.png", "old")
        self.commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        for slug in ("slug-a", "slug-b", "slug-c"):
            self.git("rm", "-r", f".agent-artifacts/ui-evidence/{slug}")
        self.commit()
        result = self.run_bloat_check()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_bloat_rejects_modifications_across_multiple_directories(self) -> None:
        self.write(".agent-artifacts/ui-evidence/slug-a/shot.png", "old")
        self.write(".agent-artifacts/ui-evidence/slug-b/shot.png", "old")
        self.commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.write(".agent-artifacts/ui-evidence/slug-a/shot.png", "new-a")
        self.write(".agent-artifacts/ui-evidence/slug-b/shot.png", "new-b")
        self.commit()
        result = self.run_bloat_check()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("touches 2 top-level evidence directories (limit 1)", result.stderr)
        self.assertIn("'slug-a', 'slug-b'", result.stderr)

    def test_bloat_rejects_mixed_delete_and_edit_across_directories(self) -> None:
        # Deleting slug-b while editing slug-a still triggers the 1-directory cap
        # because changed_files > 0.
        self.write(".agent-artifacts/ui-evidence/slug-a/shot.png", "old")
        self.write(".agent-artifacts/ui-evidence/slug-b/shot.png", "old")
        self.commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("rm", ".agent-artifacts/ui-evidence/slug-b/shot.png")
        self.write(".agent-artifacts/ui-evidence/slug-a/shot.png", "edited")
        self.write(".agent-artifacts/ui-evidence/slug-a/added.png", "new")
        self.commit()
        result = self.run_bloat_check()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("touches 2 top-level evidence directories (limit 1)", result.stderr)

    def test_bloat_checks_both_directories_of_a_move_and_fails_on_missing_base(self) -> None:
        self.write(IMAGE, "screenshot")
        self.commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        (self.root / ".agent-artifacts/ui-evidence/another-pr").mkdir()
        self.git("mv", IMAGE, ".agent-artifacts/ui-evidence/another-pr/moved.png")
        self.commit()
        result = self.run_bloat_check()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("touches 2 top-level evidence directories (limit 1)", result.stderr)
        self.assertNotEqual(self.run_bloat_check("missing-base").returncode, 0)

    def test_no_ui_passes_without_body(self) -> None:
        self.write("README.md", "updated\n")
        self.commit()
        self.assert_pass(self.run_check(absent_body=True))

    def test_body_image_passes(self) -> None:
        self.add_ui()
        self.add_image()
        self.commit()
        self.assert_pass(self.run_check(f"![Chat home]({IMAGE})"))

    def test_commit_pinned_url_passes(self) -> None:
        self.add_ui()
        self.add_image()
        self.commit()
        sha = self.git("rev-parse", "HEAD").stdout.strip()
        for url in (
            f"https://raw.githubusercontent.com/BasedHardware/omi/{sha}/{IMAGE}",
            f"https://raw.githubusercontent.com/some-fork/omi/{sha[:10]}/{IMAGE}",
            f"https://github.com/BasedHardware/omi/blob/{sha}/{IMAGE}?raw=true",
            f"https://github.com/BasedHardware/omi/raw/{sha}/{IMAGE}",
        ):
            with self.subTest(url=url):
                self.assert_pass(self.run_check(f"![Chat home]({url})"))

    def test_branch_pinned_or_foreign_url_does_not_count(self) -> None:
        self.add_ui()
        self.add_image()
        self.commit()
        for url in (
            f"https://raw.githubusercontent.com/BasedHardware/omi/main/{IMAGE}",
            f"https://raw.githubusercontent.com/BasedHardware/omi/refs/heads/feat/{IMAGE}",
            f"https://example.com/abcdef1/{IMAGE}",
            f"https://github.com/BasedHardware/omi/tree/abcdef1/{IMAGE}",
        ):
            with self.subTest(url=url):
                self.assert_fail(self.run_check(f"![Chat home]({url})"), "no tracked UI screenshot")

    def test_commit_pinned_url_to_untracked_path_fails(self) -> None:
        self.add_ui()
        self.commit()
        self.assert_fail(self.run_check(f"![Missing](https://raw.githubusercontent.com/o/r/abcdef1/{IMAGE})"), "no tracked UI screenshot")

    def test_preexisting_tracked_image_passes(self) -> None:
        self.add_image()
        self.commit()
        self.base = self.git("rev-parse", "HEAD").stdout.strip()
        self.git("update-ref", "refs/remotes/origin/main", self.base)
        self.add_ui()
        self.commit()
        self.assert_pass(self.run_check(f"UI screenshot: `{IMAGE}`"))

    def test_escape_passes_with_or_without_reason(self) -> None:
        self.add_ui()
        self.commit()
        for line in ("UI-Evidence: none", "UI-Evidence: none -- Internal state only"):
            with self.subTest(line=line):
                self.assert_pass(self.run_check(line))

    def test_escape_must_be_an_exact_line(self) -> None:
        self.add_ui()
        self.commit()
        for line in (" UI-Evidence: none", "UI-Evidence: none.", "Example UI-Evidence: none", "UI-Evidence: none -- "):
            with self.subTest(line=line):
                self.assert_fail(self.run_check(line), "no tracked UI screenshot")

    def test_missing_or_empty_body_fails_with_bootstrap_guidance(self) -> None:
        self.add_ui()
        self.commit()
        for absent in (False, True):
            with self.subTest(absent=absent):
                result = self.run_check(absent_body=absent)
                self.assert_fail(result, "no tracked UI screenshot")
                self.assertIn("OMI_PR_BODY_FILE=/tmp/pr-body.md git push", result.stderr)

    def test_missing_image_fails(self) -> None:
        self.add_ui()
        self.commit()
        self.assert_fail(self.run_check(f"![Missing]({IMAGE})"), "no tracked UI screenshot")

    def test_untracked_image_and_manifest_do_not_count(self) -> None:
        self.add_ui()
        self.commit()
        self.add_image()
        self.assert_fail(self.run_check(f"![Untracked]({IMAGE})"), "no tracked UI screenshot")

    def test_directory_and_symlink_do_not_count(self) -> None:
        self.add_ui()
        (self.root / IMAGE).mkdir(parents=True)
        self.write(IMAGE + "/placeholder", "directory\n")
        link = ".agent-artifacts/ui-evidence/test-branch/001-desktop-macos-link.png"
        (self.root / link).symlink_to("../../../README.md")
        self.commit()
        self.assert_fail(self.run_check(f"![Directory]({IMAGE})"), "no tracked UI screenshot")
        self.assert_fail(self.run_check(f"![Link]({link})"), "regular tracked file")

    def test_bad_filenames_fail_even_with_escape(self) -> None:
        names = ("chat-home.png", "000-desktop-macos-home.png", "001-linux-home.png", "001-web-Upper.png", "001-web-home.jpg", "001-web-" + "a" * 41 + ".png")
        for name in names:
            with self.subTest(name=name):
                relative = CHECK.EVIDENCE_ROOT + "test-branch/" + name
                self.add_ui()
                self.add_image(relative)
                self.commit()
                self.assert_fail(self.run_check("UI-Evidence: none"), "invalid screenshot directory or filename")

    def test_valid_reference_does_not_hide_another_bad_image(self) -> None:
        self.add_ui()
        self.add_image()
        self.write(CHECK.EVIDENCE_ROOT + "test-branch/bad.png", "bad\n")
        self.commit()
        self.assert_fail(self.run_check(f"![Chat]({IMAGE})"), "invalid screenshot directory or filename")

    def test_missing_manifest_fails(self) -> None:
        self.add_ui()
        self.write(IMAGE, "image\n")
        self.commit()
        self.assert_fail(self.run_check(f"![Chat]({IMAGE})"), "missing sibling")

    def test_invalid_manifest_fails(self) -> None:
        self.add_ui()
        self.add_image()
        manifest = str(Path(IMAGE).parent / "evidence.json")
        for text in ("not json", "[]", '{"version": 2, "images": []}', '{"version": 1, "images": []}'):
            with self.subTest(text=text):
                self.write(manifest, text)
                self.commit()
                self.assert_fail(self.run_check(f"![Chat]({IMAGE})"), "evidence.json")

    def test_invalid_entry_metadata_fails(self) -> None:
        self.add_ui()
        self.add_image()
        manifest = str(Path(IMAGE).parent / "evidence.json")
        data = json.loads((self.root / manifest).read_text(encoding="utf-8"))
        data["images"][0]["platform"] = "web"
        self.write(manifest, json.dumps(data, indent=2) + "\n")
        self.commit()
        self.assert_fail(self.run_check(f"![Chat]({IMAGE})"), "invalid metadata")

    def test_deleted_only_ui_does_not_trigger(self) -> None:
        (self.root / UI_FILE).unlink()
        self.commit()
        self.assert_pass(self.run_check(absent_body=True))

    def test_added_ui_triggers(self) -> None:
        self.write("app/lib/pages/home/page.dart", "new\n")
        self.commit()
        self.assert_fail(self.run_check(), "no tracked UI screenshot")

    def test_client_logic_outside_ui_paths_needs_no_evidence(self) -> None:
        # David 2026-11-29: the check fires on rendered UI, not on all client code.
        for path in (
            "app/lib/main.dart",
            "app/lib/services/wals/live_wal_receipt.dart",
            "app/lib/providers/home_provider.dart",
            "app/lib/backend/http/api/conversations.dart",
            "app/lib/utils/analytics/analytics_manager.dart",
            "desktop/windows/src/main/transcription.ts",
            "desktop/windows/src/renderer/src/lib/api.ts",
            "web/frontend/src/lib/api.ts",
            "web/admin/app/api/route.ts",
            "web/frontend/src/components/Row.test.tsx",
            "desktop/windows/src/renderer/src/BarApp.test.tsx",
            "desktop/macos/Desktop/Sources/Generated/OmiApi.generated.swift",
        ):
            self.write(path, "changed\n")
        self.write("desktop/macos/Desktop/Sources/Services/TranscriptionService.swift", "import Foundation\nfinal class S {}\n")
        self.commit()
        self.assert_pass(self.run_check(absent_body=True))

    def test_sampled_ui_paths_and_ui_declaring_files_still_need_evidence(self) -> None:
        cases = {
            "app/lib/pages/home/page.dart": "x",
            "app/lib/widgets/row.dart": "x",
            "app/lib/ui/atoms/pill.dart": "x",
            "app/lib/l10n/app_localizations_en.dart": "x",
            "desktop/macos/Desktop/Sources/Views/Card.swift": "struct Card {}",
            "desktop/macos/Desktop/Sources/Chat/ChatPanel.swift": "final class ChatPanel {}",
            "desktop/macos/Desktop/Sources/IntegrationNudges/IntegrationNudgeCard.swift": "import SwiftUI\nstruct C: View {}",
            "desktop/macos/Desktop/Sources/Chrome/Custom.swift": "final class Custom: Base, NSPanel {}",
            "desktop/macos/Desktop/Sources/AppState/Store.swift": "import AppKit\nfinal class Store {}",
            "app/lib/main.dart": "void main() => runApp(const App());",
            "app/lib/startup/failure.dart": "class Failure extends StatelessWidget {}",
            "app/lib/utils/alerts/sheet.dart": "Future<void> ask(c) => showModalBottomSheet(context: c, builder: b);",
            "app/lib/services/overlay.dart": "class _P extends CustomPainter {}",
            "app/lib/utils/styles.dart": "const title = TextStyle(fontSize: 18);",
            "desktop/windows/src/main/overlay.tsx": "x",
            "desktop/windows/src/renderer/src/insightToast.tsx": "x",
            "desktop/windows/src/renderer/src/components/bar/bar.css": "x",
            "desktop/windows/src/renderer/src/styles/globals.css": "x",
            "desktop/windows/src/renderer/src/assets/omilogo.svg": "x",
            "desktop/windows/src/renderer/index.html": "x",
            "app/lib/core/app_shell.dart": "class AppShell { Widget build(BuildContext context) => const MobileApp(); }",
            "app/lib/startup_failure_app.dart": "class StartupFailureApp extends StatelessWidget {}",
            "app/lib/theme.dart": "ThemeData buildOmiTheme() => ThemeData.dark();",
            "web/frontend/src/Home.tsx": "x",
            "web/frontend/src/styles/app.css": "x",
        }
        for path, text in cases.items():
            with self.subTest(path=path):
                self.git("checkout", "-q", "--detach", self.base)
                self.write(path, text + "\n")
                self.commit()
                self.assert_fail(self.run_check(), "no tracked UI screenshot")
                self.assert_pass(self.run_check("UI-Evidence: none -- reason"))

    def test_unreadable_swift_counts_as_ui(self) -> None:
        path = "desktop/macos/Desktop/Sources/AppState/Blob.swift"
        (self.root / path).parent.mkdir(parents=True, exist_ok=True)
        (self.root / path).write_bytes(b"\xff\xfe not utf-8 \xff")
        self.commit()
        self.assert_fail(self.run_check(), "no tracked UI screenshot")
        self.assertTrue(CHECK.is_ui_source(path))            # no source in hand: UI
        self.assertFalse(CHECK.is_ui_source(path, "import Foundation\n"))
        dart = "app/lib/services/blob.dart"
        (self.root / dart).parent.mkdir(parents=True, exist_ok=True)
        (self.root / dart).write_bytes(b"\xff\xfe not utf-8 \xff")
        self.git("checkout", "-q", "--detach", self.base)
        (self.root / dart).parent.mkdir(parents=True, exist_ok=True)
        (self.root / dart).write_bytes(b"\xff\xfe not utf-8 \xff")
        self.commit()
        self.assert_fail(self.run_check(), "no tracked UI screenshot")
        self.assertFalse(CHECK.is_ui_source(dart, "class WalService {}\n"))

    def test_ui_paths_match_manifest_globs_in_both_lanes(self) -> None:
        from run_checks import load_manifest, resolve_checks

        manifest = load_manifest(SCRIPT_DIR.parent / "checks-manifest.yaml")
        paths = ("app/lib/pages/home.dart", UI_FILE, "desktop/macos/Desktop/Sources/Main.swift", "desktop/windows/src/views/Home.tsx", "desktop/windows/src/renderer/src/styles/globals.css", "web/frontend/src/Home.tsx")
        for path in paths:
            self.assertTrue(CHECK.is_ui_source(path), path)
            for lane in ("local", "ci"):
                self.assertIn("ui-evidence", {check.id for check in resolve_checks(manifest, [path], lane)}, (path, lane))
        for path in ("backend/main.py", "app/test/home.dart", "desktop/windows/src/main.js", "web/admin/lib/api.ts", "desktop/windows/src/main.ts", "web/admin/app/page.tsx"):
            self.assertFalse(CHECK.is_ui_source(path), path)

    def test_pure_dart_analytics_under_pages_needs_no_evidence(self) -> None:
        path = "app/lib/pages/conversations/conversation_action_analytics.dart"
        self.write(path, "import 'package:omi/utils/analytics/registry/events.g.dart';\nvoid track() {}\n")
        self.commit()
        self.assert_pass(self.run_check())
        self.assertTrue(CHECK.is_ui_source(path))  # fail closed without source
        self.assertTrue(CHECK.is_ui_source(path, "import 'package:flutter/material.dart';\nvoid track() {}\n"))

    def test_non_ui_dart_helpers_under_pages_need_no_evidence(self) -> None:
        for suffix in ("mixin", "service", "controller", "helper", "telemetry"):
            path = f"app/lib/pages/home/firmware_{suffix}.dart"
            with self.subTest(path=path):
                self.git("checkout", "-q", "--detach", self.base)
                self.write(path, "import 'package:omi/utils/logger.dart';\nvoid retry() {}\n")
                self.commit()
                self.assert_pass(self.run_check())
                self.write(path, "import 'package:flutter/widgets.dart';\nmixin M on State<StatefulWidget> {}\n")
                self.commit()
                self.assert_fail(self.run_check(), "no tracked UI screenshot")
        self.assertTrue(CHECK.is_ui_source("app/lib/pages/home/firmware_page.dart", "void retry() {}\n"))

    def test_internal_admin_dashboard_needs_no_evidence(self) -> None:
        # ANX event:ev-3d5a821ec02a51b992c7: admin.omi.me is an internal ops tool, not customer UI.
        self.write("web/admin/app/(protected)/dashboard/ops/page.tsx", "x\n")
        self.write("web/admin/app/globals.css", "x\n")
        self.commit()
        self.assert_pass(self.run_check(absent_body=True))

    def test_translation_fill_needs_no_evidence_unless_english_changes(self) -> None:
        de = "app/lib/l10n/app_localizations_de.dart"
        self.write(de, "class AppLocalizationsDe {\n  String get a => 'A';\n}\n")
        self.write("app/lib/l10n/app_en.arb", '{"a": "A"}\n')
        self.commit()
        self.base = self.git("rev-parse", "HEAD").stdout.strip()
        self.git("update-ref", "refs/remotes/origin/main", self.base)
        self.write(de, "class AppLocalizationsDe {\n  String get a => 'Ä';\n}\n")
        self.commit()
        self.assert_pass(self.run_check(absent_body=True))
        self.write("app/lib/l10n/app_en.arb", '{"a": "Aa"}\n')
        self.commit()
        self.assert_fail(self.run_check(), "no tracked UI screenshot")
        # English and the shared registry stay rendered UI.
        self.assertFalse(CHECK.translation_fill("app/lib/l10n/app_localizations_en.dart", set()))
        self.assertFalse(CHECK.translation_fill("app/lib/l10n/app_localizations.dart", set()))
        self.assertTrue(CHECK.translation_fill("app/lib/l10n/app_localizations_zh.dart", set()))

    def test_deletion_only_string_table_needs_no_evidence(self) -> None:
        en = "app/lib/l10n/app_localizations_en.dart"
        self.write(en, "class AppLocalizationsEn {\n  String get a => 'A';\n  String get gone => 'Gone';\n}\n")
        self.commit()
        self.base = self.git("rev-parse", "HEAD").stdout.strip()
        self.git("update-ref", "refs/remotes/origin/main", self.base)
        self.write(en, "class AppLocalizationsEn {\n  String get a => 'A';\n}\n")
        self.commit()
        self.assert_pass(self.run_check(absent_body=True))
        self.write(en, "class AppLocalizationsEn {\n  String get a => 'B';\n}\n")
        self.commit()
        self.assert_fail(self.run_check(), "no tracked UI screenshot")
        # F3: deleting a locale from the shared registry app_localizations.dart stays gated.
        reg = "app/lib/l10n/app_localizations.dart"
        self.git("checkout", "-q", "--detach", self.base)
        self.write(reg, "const supportedLocales = [\n  Locale('en'),\n  Locale('fr'),\n];\n")
        self.commit()
        self.base = self.git("rev-parse", "HEAD").stdout.strip()
        self.git("update-ref", "refs/remotes/origin/main", self.base)
        self.write(reg, "const supportedLocales = [\n  Locale('en'),\n];\n")
        self.commit()
        self.assert_fail(self.run_check(absent_body=True), "no tracked UI screenshot")
        # F1: nested Sources/*/UI/ Swift files stay gated.
        self.assertTrue(CHECK.is_ui_source("desktop/macos/Desktop/Sources/Rewind/UI/RewindPage+CaptureHealth.swift", "import Foundation\n"))

    def test_path_rules_come_from_the_shared_config(self) -> None:
        shared = json.loads((SCRIPT_DIR / "ui-paths.json").read_text(encoding="utf-8"))
        self.assertEqual(CHECK.GENERATED_API_FILES, frozenset(shared["generated_api_files"]))
        self.assertEqual(CHECK.INTERNAL_UI_PREFIXES, ("web/admin/",))
        self.assertEqual(CHECK.DART_ANALYTICS_PATH_RE.pattern, shared["dart_non_ui_helper"]["path"])
        self.assertEqual(CHECK.L10N_EN_SOURCE, "app/lib/l10n/app_en.arb")


if __name__ == "__main__":
    unittest.main()
