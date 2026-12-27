"""Unit tests for the pull-request Dart test selection."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import select_dart_tests as selector

SCRIPT = Path(__file__).with_name("select_dart_tests.py")


class Fixture(unittest.TestCase):
    """A small app: a chain of imports, a part, a scanner of lib/ and a whole-app budget."""

    FILES = {
        "app/lib/a.dart": "class A {}",
        "app/lib/b.dart": "import 'package:omi/a.dart';",
        "app/lib/c.dart": "export 'b.dart';",
        "app/lib/d.dart": "import 'c.dart';",
        "app/lib/web.dart": "",
        "app/lib/io.dart": "import 'web.dart'\n    if (dart.library.io) 'package:omi/native/files.dart';",
        "app/lib/native/files.dart": "part 'files_part.dart';",
        "app/lib/native/files_part.dart": "part of 'files.dart';",
        "app/lib/lonely.dart": "",
        "app/test/unit/a_test.dart": "import 'package:omi/a.dart';",
        "app/test/unit/b_test.dart": "import 'package:omi/b.dart';",
        "app/test/unit/c_test.dart": "import '../../lib/c.dart';",
        "app/test/unit/d_test.dart": "import 'package:omi/d.dart';",
        "app/test/unit/io_test.dart": "import 'package:omi/io.dart';",
        "app/test/unit/reuse_test.dart": "import 'a_test.dart' as shared;",
        "app/test/unit/native_test.dart": "final plist = File('ios/Runner/Info.plist');\nconst platform = 'android';",
        "app/test/unit/parity_test.dart": "File('${root.path}/contracts/parity/$name.json'); File('../backend/x/cap.json');",
        "app/test/perf/whole_app_budget_test.dart": "",
    }

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for name, text in self.FILES.items():
            self.write(name, text)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def names(self, *changed):
        tests, _ = selector.select(list(changed), self.root)
        budget = "app/test/perf/whole_app_budget_test.dart"
        self.assertIn(budget, tests)
        return {Path(test).name.removesuffix("_test.dart") for test in tests if test != budget}

    def reason(self, *changed):
        tests, reason = selector.select(list(changed), self.root)
        self.assertEqual(tests, [])
        return reason


class Selection(Fixture):
    def test_a_library_file_selects_its_importers_up_to_the_hop_limit(self):
        # a <- b <- c <- c_test is three imports; d_test is a fourth.
        self.assertEqual(self.names("app/lib/a.dart"), {"a", "b", "c", "reuse"})
        self.assertEqual(self.names("app/lib/d.dart"), {"d"})

    def test_both_branches_of_a_conditional_import_and_parts_count(self):
        self.assertEqual(self.names("app/lib/web.dart"), {"io"})
        self.assertEqual(self.names("app/lib/native/files_part.dart"), {"io"})

    def test_a_changed_test_selects_itself_and_what_imports_it(self):
        self.assertEqual(self.names("app/test/unit/a_test.dart"), {"a", "reuse"})
        self.assertEqual(self.names("app/test/unit/d_test.dart"), {"d"})

    def test_a_deleted_library_file_still_selects_its_importers(self):
        (self.root / "app/lib/d.dart").unlink()
        self.assertEqual(self.names("app/lib/d.dart"), {"d"})

    def test_a_test_that_names_a_file_is_selected_with_it(self):
        self.assertEqual(self.names("app/ios/Runner/Info.plist"), {"native"})
        self.assertEqual(self.names("contracts/parity/day_keys.json"), {"parity"})
        self.assertEqual(self.names("backend/x/cap.json"), {"parity"})
        # 'android' alone is a platform name, not a directory a test opens.
        self.assertEqual(self.names("app/android/app/build.gradle"), set())

    def test_a_test_that_lists_a_directory_is_selected_with_every_file_in_it(self):
        self.write("app/test/unit/scan_test.dart", "for (final f in Directory('lib').listSync(recursive: true)) {}")
        self.assertEqual(self.names("app/lib/lonely.dart"), {"scan"})
        self.assertEqual(self.names("app/lib/d.dart"), {"d", "scan"})

    def test_an_app_change_no_test_can_see_runs_only_the_whole_app_budgets(self):
        for path in ("app/lib/lonely.dart", "app/changelog/unreleased/x.json", "app/scripts/release.py"):
            self.assertEqual(self.names(path), set())

    def test_paths_outside_the_app_do_not_widen_an_app_change(self):
        self.assertEqual(self.names("app/lib/d.dart", "backend/main.py", "app/changelog/unreleased/x.json"), {"d"})

    def test_generated_part_and_unclassified_paths_keep_readers_and_budgets(self):
        self.write("app/lib/events.dart", "part 'events.g.dart';")
        self.write("app/test/unit/events_test.dart", "import 'package:omi/events.dart';")
        self.write("app/test/unit/logo_test.dart", "File('assets/launch_logo.png');")
        self.assertEqual(self.names("app/lib/events.g.dart"), {"events"})
        self.assertEqual(self.names("app/assets/launch_logo.png"), {"logo"})
        for path in ("app/new_tool.yaml", "app/l10n-pending.json", "app/linux/main.cc", "backend/main.py"):
            self.assertEqual(self.names(path), set())

    def test_test_helper_and_fixture_readers_reach_the_end_of_a_cycle(self):
        self.write("app/test/support/a.dart", "File('fixtures/data.json');")
        for name, dependency in zip("bcde", "abcd"):
            self.write(f"app/test/support/{name}.dart", f"export '{dependency}.dart';")
        self.write("app/test/support/b.dart", "export 'a.dart';\nimport 'e.dart';")
        self.write("app/test/unit/deep_test.dart", "import '../support/e.dart';")
        for path in ("app/test/support/a.dart", "app/test/fixtures/data.json"):
            self.assertEqual(self.names(path), {"deep"})

    def test_localization_uses_only_changed_keys_readers_and_l10n_tests(self):
        arb = "app/lib/l10n/app_en.arb"
        self.write(arb, '{"old":"old","@meta":{},"stable":"same","removed":"gone"}')
        self.write("app/lib/lonely.dart", "context.l10n.old")
        self.write("app/test/unit/copy_test.dart", "import 'package:omi/lonely.dart';")
        self.write("app/test/unit/metadata_test.dart", "context.l10n.meta")
        self.write("app/test/unit/deletion_test.dart", "context.l10n.removed")
        self.write("app/test/unit/stable_test.dart", "context.l10n.stable")
        self.write("app/test/unit/l10n_check_test.dart", "")
        self.write("app/test/unit/arb_test.dart", "File('lib/l10n/app_en.arb');")
        for args in (
            ["init", "-q"],
            ["add", "."],
            ["-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "base"],
        ):
            subprocess.run(["git", *args], cwd=self.root, check=True)
        self.write(arb, '{"old":"new","@meta":{"description":"new"},"stable":"same"}')
        tests, _ = selector.select([arb], self.root, base="HEAD")
        self.assertEqual({Path(t).stem for t in tests}, {
            "copy_test", "metadata_test", "deletion_test", "l10n_check_test", "arb_test", "whole_app_budget_test"
        })
        self.assertEqual(selector.select([arb], self.root, base="missing")[0], [])
        self.write(arb, "not json")
        self.assertEqual(selector.select([arb], self.root, base="HEAD")[0], [])


class WholeSuite(Fixture):
    def test_inputs_every_test_depends_on(self):
        for path in (
            "app/pubspec.yaml",
            "app/pubspec.lock",
            "app/build.yaml",
            "app/l10n.yaml",
            "app/dart_test.yaml",
            "app/test.sh",
            "app/flavorizr.yaml",
            "app/shorebird.yaml",
            "app/test/sub/dart_test.yaml",
            "app/test/flutter_test_config.dart",
            "app/test/sub/flutter_test_config.dart",
            "app/packages/sherpa_onnx_stubs/README.md",
            "app/setup/prebuilt/google-services.json",
            ".github/workflows/mobile-pr-checks.yml",
            ".github/scripts/test_select_dart_tests.py",
            ".github/workflows/mobile-app-checks.yml",
            ".github/actions/detect-changes/action.yml",
            ".github/actions/restore-flutter-cache/action.yml",
            ".github/scripts/select_dart_tests.py",
        ):
            with self.subTest(path=path):
                self.assertIn("can affect every test", self.reason("app/lib/a.dart", path))

    def test_missing_or_unreadable_diff(self):
        self.assertIn("unreadable path", self.reason('"app/lib/caf\\303\\251.dart"'))
        self.assertIn("no changed-file list", self.reason())


class Planning(unittest.TestCase):
    def test_strict_threshold_and_sharding_switch(self):
        files = [f"app/test/{i}_test.dart" for i in range(10)]
        self.assertEqual(selector.partition(files, 720), [files])
        self.assertEqual(len(selector.partition(files, 720.01)), 4)
        self.assertEqual(selector.partition(files, 9999, sharding=False), [files])

    def test_full_inventory_is_balanced_deterministic_and_lossless(self):
        files = sorted(p.relative_to(selector.ROOT).as_posix() for p in (selector.ROOT / "app/test").rglob("*_test.dart"))
        seconds = selector.estimate(files)
        shards = selector.partition(files, seconds)
        self.assertEqual(len(shards), 4)
        self.assertEqual(shards, selector.partition(files[::-1], seconds))
        self.assertEqual(sorted(t for shard in shards for t in shard), files)
        self.assertTrue(all(shards))
        self.assertLess(len(shards[0]), min(map(len, shards[1:])))
        self.assertNotIn("app/test/unit/multi_file_storage_index_test.dart", shards[0])

    def test_small_selection_with_one_long_test_still_runs_fixed_checks(self):
        files = ["app/test/unit/multi_file_storage_index_test.dart", "a", "b", "c"]
        shards = selector.partition(files, selector.estimate(files))
        self.assertEqual(len(shards), 4)
        self.assertTrue(all(shards))
        self.assertEqual(sorted(sum(shards, [])), sorted(files))


class CommandLine(unittest.TestCase):
    def run_script(self, changed, mode="--output", **env):
        with tempfile.TemporaryDirectory() as directory:
            listed, output = Path(directory, "changed"), Path(directory, "selected")
            if changed is not None:
                listed.write_text(changed, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "--changed-files", str(listed), mode, str(output)],
                env={**os.environ, "GITHUB_STEP_SUMMARY": str(Path(directory, "summary")), **env},
                capture_output=True,
                text=True,
                check=True,
            )
            return output.read_text(encoding="utf-8").splitlines(), result.stdout

    def test_replay_helper_30898_and_third_hop_dd3cd6ac2(self):
        tests, _ = self.run_script("app/test/support/wait_for_condition.dart")
        for suite in ("wal_startup_admission", "orphan_audio_recovery_policy", "wal_working_set"):
            self.assertIn(f"test/unit/{suite}_test.dart", tests)
        # production_shell <- perf_scenarios <- perf_main <- production_shell_gate_test
        tests, _ = self.run_script("app/integration_test/perf/production_shell.dart")
        self.assertIn("test/perf/production_shell_gate_test.dart", tests)
        self.assertEqual(selector.HOPS, 3)

    def test_plan_expands_full_fallback_and_honors_independent_switches(self):
        page = "app/lib/pages/settings/usage_page.dart"
        full = sorted(p.relative_to(selector.ROOT / "app").as_posix() for p in (selector.ROOT / "app/test").rglob("*_test.dart"))
        for changed, env, count, expected in (
            ("app/pubspec.yaml", {}, 4, full),
            (page, {"DART_PR_SELECTION": "off"}, 4, full),
            (page, {"DART_PR_SHARDING": "off"}, 1, self.run_script(page)[0]),
            (page, {"DART_PR_SELECTION": "off", "DART_PR_SHARDING": "off"}, 1, full),
        ):
            with self.subTest(changed=changed, env=env):
                lines, _ = self.run_script(changed, "--plan", **env)
                outputs = dict(line.split("=", 1) for line in lines)
                self.assertEqual(int(outputs["shard_count"]), count)
                matrix = json.loads(outputs["shards"])
                self.assertEqual([row["id"] for row in matrix], list(range(1, count + 1)))
                self.assertEqual(sorted(t for row in matrix for t in row["files"].splitlines()), expected)

    def test_font_assets_reach_direct_manifest_readers_and_render_helpers(self):
        tests, _ = self.run_script("app/assets/fonts/Geist-Variable.ttf")
        self.assertIn("test/widgets/activity_calendar_render_test.dart", tests)
        self.assertIn("test/widgets/omi_fresh_pages_test.dart", tests)
        self.assertIn("test/perf/locked_minute_budget_test.dart", tests)
        self.assertNotIn("test/unit/wal_working_set_test.dart", tests)

    def test_the_real_app(self):
        page = "app/lib/pages/settings/usage_page.dart\n"
        tests, stdout = self.run_script(page)
        total = len(list((selector.ROOT / "app/test").rglob("*_test.dart")))
        self.assertGreater(len(tests), 0)
        self.assertLess(len(tests), total)
        for test in tests:
            self.assertTrue((selector.ROOT / "app" / test).is_file(), test)
        # The suite's own whole-app checks stay in: a scan of lib/ and the budgets.
        self.assertIn("test/unit/color_token_guard_test.dart", tests)
        self.assertIn("test/perf/locked_minute_budget_test.dart", tests)
        self.assertIn("selected", stdout)
        self.assertEqual(tests, self.run_script(page)[0])

    def test_the_kill_switch_and_every_failure_run_the_whole_suite(self):
        page = "app/lib/pages/settings/usage_page.dart\n"
        self.assertEqual(self.run_script(page, DART_PR_SELECTION="off")[0], [])
        tests, stdout = self.run_script(None)
        self.assertEqual(tests, [])
        self.assertIn("::warning::", stdout)


if __name__ == "__main__":
    unittest.main()
