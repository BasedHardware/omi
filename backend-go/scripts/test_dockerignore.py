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

    def test_uncopied_import(self):
        self.ignore.write_text("**\n!go.mod\n!cmd/**\n")
        (self.root / "go.mod").write_text("module example.invalid/go\n")
        (self.root / "cmd/internal/wire").mkdir(parents=True)
        (self.root / "cmd/internal/wire/wire.go").write_text("package wire\n")
        (self.root / "cmd/pushd/main.go").write_text(
            'package main\n\nimport (\n\t"example.invalid/go/cmd/internal/wire"\n)\n'
        )
        with redirect_stderr(StringIO()) as output:
            self.assertEqual(check(self.root), 1)
        self.assertIn("imports cmd/internal/wire, which no COPY provides", output.getvalue())
        with (self.root / "Dockerfile").open("a") as dockerfile:
            dockerfile.write("COPY cmd/internal ./cmd/internal\n")
        self.assertEqual(check(self.root), 0)

    def test_import_copied_after_go_build_fails(self):
        self.ignore.write_text("**\n!go.mod\n!cmd/**\n")
        (self.root / "go.mod").write_text("module example.invalid/go\n")
        (self.root / "cmd/workerd").mkdir(parents=True)
        (self.root / "cmd/internal/captureconfig").mkdir(parents=True)
        (self.root / "cmd/internal/captureconfig/config.go").write_text("package captureconfig\n")
        (self.root / "cmd/workerd/config.go").write_text(
            'package main\n\nimport "example.invalid/go/cmd/internal/captureconfig"\n'
        )
        (self.root / "Dockerfile").write_text(
            "FROM golang:1.27 AS build\n"
            "COPY go.mod ./\n"
            "COPY cmd/workerd ./cmd/workerd\n"
            "RUN go build -o /workerd ./cmd/workerd\n"
            "COPY cmd/pushd ./cmd/pushd\n"
            "COPY cmd/internal ./cmd/internal\n"
            "RUN go build -o /pushd ./cmd/pushd\n"
        )
        with redirect_stderr(StringIO()) as output:
            self.assertEqual(check(self.root), 1)
        self.assertIn(
            "imports cmd/internal/captureconfig, which is not copied before go build",
            output.getvalue(),
        )
        (self.root / "Dockerfile").write_text(
            "FROM golang:1.27 AS build\n"
            "COPY go.mod ./\n"
            "COPY cmd/workerd ./cmd/workerd\n"
            "COPY cmd/internal ./cmd/internal\n"
            "RUN go build -o /workerd ./cmd/workerd\n"
            "COPY cmd/pushd ./cmd/pushd\n"
            "RUN go build -o /pushd ./cmd/pushd\n"
        )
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

    def test_remote_add(self):
        (self.root / "Dockerfile").write_text("ADD https://example.invalid/file /out/\n")
        self.assertEqual(check(self.root), 0)

    def test_local_add(self):
        (self.root / "Dockerfile").write_text(
            'add --chown=0:0 ["go.mod", "cmd/pushd/main.go", "/out/"]\n'
        )
        with redirect_stderr(StringIO()) as output:
            self.assertEqual(check(self.root), 1)
        self.assertIn("ADD cmd/pushd/main.go", output.getvalue())

    def test_dockerfile_ignore_replaces_context_rules(self):
        override = self.root / "Dockerfile.dockerignore"
        override.write_text("go.mod\n")
        with redirect_stderr(StringIO()) as output:
            self.assertEqual(check(self.root), 1)
        self.assertIn(f"COPY go.mod missing or excluded by {override}", output.getvalue())
        self.assertNotIn("COPY cmd/pushd", output.getvalue())
        override.write_text("")
        self.assertEqual(check(self.root), 0)


if __name__ == "__main__":
    unittest.main()
