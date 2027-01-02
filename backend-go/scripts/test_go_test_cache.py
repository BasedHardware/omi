"""A cached Go pass may only be replayed for a package whose every input the go command sees."""

from pathlib import Path
import posixpath
import re
import subprocess
import sys
import tempfile
import time
import unittest

import content_mtimes
import package_sets

MODULE = Path(__file__).resolve().parents[1]
REPO = MODULE.parent
sys.path.insert(0, str(REPO / ".github/scripts"))
from go_port_tasks import GO_TEST_INPUTS  # noqa: E402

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
        self.assertIn("$(GO) test -race -count=1 -parallel=1 -timeout=20m $$packages", fresh)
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


def external_inputs(text, package, tracked):
    """Tracked files outside backend-go that a package's source names, except Python.

    A name is a literal, or literals passed together to filepath.Join. It is read
    from the package directory, the repository root, or an outside directory the
    same source names, which is how tests join a file onto a root variable.
    """
    names = {quoted or raw for quoted, raw in package_sets.STRING.findall(text)}
    for call in re.findall(r'\bJoin\(([^()]*)\)', text):
        names.add("/".join(re.findall(r'"([^"]*)"', call)))
    names = {name for name in names if name and "\n" not in name}
    home = posixpath.join("backend-go", package)
    bases = {home}
    for name in names:
        path = posixpath.normpath(posixpath.join(home, name))
        if name.startswith("..") and not path.startswith(("..", "backend-go")):
            bases.add(path)
    found = {posixpath.normpath(posixpath.join(base, name)) for base in bases for name in names}
    # From the repository root only with a directory: a bare "README.md" is any README.
    found |= {name for name in names if "/" in name}
    return {path for path in found & tracked if not path.startswith("backend-go/") and not path.endswith(".py")}


class ExternalInputs(unittest.TestCase):
    """A change to a file the Go tests read must select the Go checks."""

    def test_every_file_a_go_test_reads_is_in_go_scope(self):
        listed = subprocess.run(
            ["git", "-C", str(REPO), "ls-files", "-z"], capture_output=True, text=True, check=True
        ).stdout
        tracked = set(listed.split("\0"))
        read = set()
        for package, (source, tests) in package_sets.load().items():
            if tests:
                read |= external_inputs(source + tests, package, tracked)
        self.assertEqual(sorted(read - set(GO_TEST_INPUTS)), [], "add these to GO_TEST_INPUTS in go_port_tasks.py")
        self.assertEqual(sorted(set(GO_TEST_INPUTS) - read), [], "no Go test reads these; remove them")

    def test_the_spellings_go_tests_use(self):
        tracked = {"contracts/a.json", "backend/b.json", "backend/c.py", "backend-go/d.json"}
        for text, want in (
            ('os.ReadFile("../../../contracts/a.json")', {"contracts/a.json"}),
            ('filepath.Join("..", "..", "..", "contracts", "a.json")', {"contracts/a.json"}),
            ('const root = "../../../backend"; filepath.Join(root, "b.json")', {"backend/b.json"}),
            ('repo(t, "contracts/a.json")', {"contracts/a.json"}),
            ('os.ReadFile("../../../backend/c.py"); os.ReadFile("../../d.json")', set()),
        ):
            with self.subTest(text=text):
                self.assertEqual(external_inputs(text, "cmd/x", tracked), want)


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
