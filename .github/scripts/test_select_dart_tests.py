"""Unit tests for the pull-request Dart test selection."""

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


class WholeSuite(Fixture):
    def test_inputs_every_test_depends_on(self):
        for path in (
            "app/pubspec.yaml",
            "app/pubspec.lock",
            "app/build.yaml",
            "app/l10n.yaml",
            "app/dart_test.yaml",
            "app/test.sh",
            "app/assets/images/logo.png",
            "app/packages/sherpa_onnx_stubs/README.md",
            "app/lib/l10n/app_en.arb",
            "app/lib/l10n/app_localizations_en.dart",
            "app/lib/gen/assets.gen.dart",
            "app/lib/env/dev_env.g.dart",
            "app/lib/models/x.freezed.dart",
            ".github/workflows/mobile-app-checks.yml",
            ".github/actions/detect-changes/action.yml",
            ".github/actions/restore-flutter-cache/action.yml",
            ".github/scripts/select_dart_tests.py",
        ):
            with self.subTest(path=path):
                self.assertIn("can affect every test", self.reason("app/lib/a.dart", path))

    def test_shared_test_files(self):
        for path in ("app/test/support/fakes.dart", "app/test/fixtures/x.json", "app/test/flutter_test_config.dart"):
            with self.subTest(path=path):
                self.assertIn("shared test helper or fixture", self.reason("app/lib/a.dart", path))

    def test_paths_without_a_rule(self):
        for path in ("app/new_tool.yaml", "app/lib/data.json", "app/linux/main.cc"):
            with self.subTest(path=path):
                self.assertIn("no selection rule covers", self.reason("app/lib/a.dart", path))
        self.assertIn("unreadable path", self.reason('"app/lib/caf\\303\\251.dart"'))

    def test_nothing_known(self):
        self.assertIn("reaches no test", self.reason("backend/main.py"))
        self.assertIn("no changed-file list", self.reason())


class CommandLine(unittest.TestCase):
    def run_script(self, changed, **env):
        with tempfile.TemporaryDirectory() as directory:
            listed, output = Path(directory, "changed"), Path(directory, "selected")
            if changed is not None:
                listed.write_text(changed, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "--changed-files", str(listed), "--output", str(output)],
                env={**os.environ, "GITHUB_STEP_SUMMARY": str(Path(directory, "summary")), **env},
                capture_output=True,
                text=True,
                check=True,
            )
            return output.read_text(encoding="utf-8").splitlines(), result.stdout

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
