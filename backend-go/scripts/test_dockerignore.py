import runpy
import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path

check = runpy.run_path(str(Path(__file__).with_name("check-dockerignore.py")))["check"]


class DockerContextTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "backend-go"
        (self.root / "cmd/pushd").mkdir(parents=True)
        (self.root / "cmd/pushd/main.go").touch()
        (self.root / "go.mod").touch()
        self.ignore = self.root / ".dockerignore"
        self.ignore.write_text("**\n!go.mod\n!cmd/\n")
        (self.root / "Dockerfile").write_text(
            "COPY --chown=0:0 go.mod \\\n    ./cmd/pushd/ ./\n"
            "COPY --from=build /pushd /pushd\n"
        )

    def test_missing_command(self):
        output = StringIO()
        with redirect_stderr(output):
            self.assertEqual(check(self.root), 1)
        self.assertIn("COPY cmd/pushd", output.getvalue())
        self.assertNotIn("COPY /pushd", output.getvalue())

    def test_allowed(self):
        self.ignore.write_text("**\n!go.mod\n!cmd/\n!cmd/pushd/\n!cmd/pushd/*.go\n")
        self.assertEqual(check(self.root), 0)

    def test_excluded_contents(self):
        self.ignore.write_text("**\n!go.mod\n!cmd/\n!cmd/pushd/\n")
        with redirect_stderr(StringIO()) as output:
            self.assertEqual(check(self.root), 1)
        self.assertIn("COPY cmd/pushd", output.getvalue())

    def test_nested_json_and_last_rule(self):
        (self.root / "cmd/Dockerfile.dev").write_text(
            'copy ["go.mod", "cmd/pushd/main.go", "/out/"]\n'
        )
        self.ignore.write_text("**\n!go.mod\n!cmd/**\ncmd/**/*.go\n")
        with redirect_stderr(StringIO()) as output:
            self.assertEqual(check(self.root), 1)
        self.assertIn("Dockerfile.dev:1: COPY cmd/pushd/main.go", output.getvalue())

    def test_root_context(self):
        self.ignore.write_text("**\n!go.mod\n!cmd/**\n")
        (self.root.parent / ".dockerignore").write_text(".git\n")
        (self.root / "Dockerfile.listend").write_text("COPY backend-go/go.mod ./\n")
        self.assertEqual(check(self.root), 0)
