"""A cached Go pass may only be replayed for a package whose every input the go command sees."""

from pathlib import Path
import re
import subprocess
import tempfile
import time
import unittest

import content_mtimes
import package_sets

MODULE = Path(__file__).resolve().parents[1]
SERVICE_HELPERS = (
    "internal/platform/pgtest",
    "internal/platform/docstore/docstoretest",
    "internal/platform/redisx/redistest",
)
IMPORT = "github.com/BasedHardware/omi/backend-go/"


class RealModule(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.packages = package_sets.load()
        cls.fresh, cls.cached = package_sets.split(cls.packages)

    def test_every_package_runs_exactly_once(self):
        self.assertEqual(sorted(self.fresh + self.cached), sorted(self.packages))

    def test_no_package_that_uses_a_service_is_cached(self):
        # Found here by plain search, not by the rules under test.
        for helper in SERVICE_HELPERS:
            self.assertTrue((MODULE / helper).is_dir(), f"{helper} moved; update SERVICE_HELPERS")
        for package in self.cached:
            source, tests = self.packages[package]
            if not tests:
                continue
            for helper in SERVICE_HELPERS:
                self.assertNotIn(f'"{IMPORT}{helper}"', source + tests, package)
            self.assertNotRegex(source + tests, r'"(?:TEST_DATABASE_URL|FIRESTORE_EMULATOR_HOST|REDIS_TEST_ADDR)"')
        users = [name for name in self.fresh if any(IMPORT + helper in self.packages[name][1] for helper in SERVICE_HELPERS)]
        self.assertGreater(len(users), 50, "the service helpers are no longer recognised")

    def test_packages_seen_reading_other_components_are_fresh(self):
        # A run that logged every file each test opened found these. They spell
        # the repository root three different ways.
        for package in (
            "internal/api/actionitems/rules",
            "internal/api/chatwrite",
            "internal/adapters/authfences",
            "internal/api/entitlements/rules",
        ):
            self.assertIn(package, self.fresh)

    def test_the_makefile_lets_only_the_cached_set_use_the_cache(self):
        makefile = (MODULE / "Makefile").read_text(encoding="utf-8")
        recipe = re.search(r"^test: deps\n((?:\t.*\n)+)", makefile, re.MULTILINE).group(1)
        cached, fresh = re.split(r"(?<!\\)\n", recipe.strip())
        self.assertIn("package_sets.py cached", cached)
        self.assertIn("$(GO) test -race $(GO_TEST_COUNT) $$packages", cached)
        self.assertNotIn("with-", cached)
        self.assertIn("package_sets.py fresh", fresh)
        self.assertIn("with-postgres.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh", fresh)
        self.assertIn("$(GO) test -race -count=1 -timeout=20m $$packages", fresh)
        self.assertRegex(makefile, r"(?m)^GO_TEST_COUNT \?=$")
        self.assertRegex(makefile, r"(?m)^check: lint ")


class Classification(unittest.TestCase):
    def fresh(self, files):
        with tempfile.TemporaryDirectory() as directory:
            for name, text in files.items():
                path = Path(directory, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            return package_sets.split(package_sets.load(Path(directory)))[0]

    def test_inputs_the_go_command_does_not_see(self):
        for body in (
            'os.Getenv("REDIS_TEST_ADDR")',
            'import "os/exec"',
            "_, file, _, _ := runtime.Caller(0)",
            "dir, err := os.Getwd()",
            'os.ReadFile("../../../backend/x.json")',
            "os.ReadFile(`../../../backend/x.json`)",
            'filepath.Join("..", "..", "..", "contracts")',
            'const manifest = "backend/route_policy_manifest.yaml"',
            't.Chdir("../../..")',
        ):
            with self.subTest(body=body):
                self.assertEqual(self.fresh({"internal/a/a_test.go": body}), ["internal/a"])

    def test_files_inside_the_module_stay_cached(self):
        for body in ('os.ReadFile("../../testdata/x.json")', 'filepath.Join("..", "..", "parity")', 'id == ".."'):
            with self.subTest(body=body):
                self.assertEqual(self.fresh({"internal/a/a_test.go": body}), [])

    def test_a_helper_makes_every_test_that_links_it_fresh(self):
        files = {
            "internal/pgtest/pgtest.go": 'os.Getenv("TEST_DATABASE_URL")',
            "internal/mid/mid.go": f'import "{IMPORT}internal/pgtest"',
            "internal/a/a_test.go": f'import "{IMPORT}internal/mid"',
            "internal/b/b_test.go": "package b",
        }
        self.assertEqual(self.fresh(files), ["internal/a"])


class ContentMtimes(unittest.TestCase):
    def git(self, directory, *args):
        identity = ("-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false")
        subprocess.run(["git", *identity, *args], cwd=directory, check=True, capture_output=True)

    def stamps(self, root):
        content_mtimes.stamp(root / "module")
        paths = [root / "module", *(root / "module").rglob("*")]
        return {path.relative_to(root).as_posix(): path.stat().st_mtime_ns for path in paths}

    def test_equal_content_gets_equal_times_on_every_checkout(self):
        with tempfile.TemporaryDirectory() as directory:
            first, second = Path(directory, "first"), Path(directory, "second")
            (first / "module/testdata").mkdir(parents=True)
            (first / "module/testdata/a.json").write_text("one")
            (first / "module/b.go").write_text("package module")
            self.git(first, "init", "-q")
            self.git(first, "add", ".")
            self.git(first, "commit", "-qm", "one")
            self.git(directory, "clone", "-q", str(first), str(second))
            before = self.stamps(first)
            self.assertEqual(before, self.stamps(second))
            self.assertIn("module/testdata", before)
            # The go command refuses to cache a test that read a just-written file.
            self.assertLess(max(before.values()) / 1e9, time.time() - 86_400)

            # Same size, other content: the file and each directory above it move.
            (second / "module/testdata/a.json").write_text("two")
            with self.assertRaises(SystemExit):
                content_mtimes.stamp(second / "module")
            self.git(second, "commit", "-qam", "two")
            after = self.stamps(second)
            moved = {path for path in before if before[path] != after[path]}
            self.assertEqual(moved, {"module", "module/testdata", "module/testdata/a.json"})


if __name__ == "__main__":
    unittest.main()
