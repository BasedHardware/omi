"""Merge groups build the images they change (#31317, #31616 merged green and failed the release build)."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

import merge_image_builds as images

ROOT = images.ROOT
REGISTRY = json.loads((ROOT / "backend/runtime_images.json").read_text(encoding="utf-8"))
WORKFLOWS = ROOT / ".github/workflows"
WORKFLOW = yaml.load((WORKFLOWS / "backend-go-checks.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
BASE = "mirror.gcr.io/library/python:public"


def built(*names):
    with mock.patch.dict("os.environ", PUBLIC_PYTHON_BASE=BASE), mock.patch("builtins.print"):
        return images.commands(list(names), REGISTRY)


class Plan(unittest.TestCase):
    ALL_GO = sorted(images.go_dockerfiles())

    def test_shared_go_inputs_build_every_go_image(self):
        for path in ("backend-go/internal/a/b.go", "backend-go/cmd/internal/x/y.go", "backend-go/go.mod", "backend-go/go.sum"):
            with self.subTest(path=path):
                self.assertEqual(self.ALL_GO, images.plan([path]))

    def test_a_command_builds_only_the_images_that_contain_it(self):
        self.assertEqual(["backend-go/Dockerfile.apid"], images.plan(["backend-go/cmd/apid/main.go"]))
        self.assertEqual(["backend-go/Dockerfile"], images.plan(["backend-go/cmd/pushd/main.go"]))

    def test_every_go_command_a_dockerfile_copies_selects_it(self):
        for name, text in images.go_dockerfiles().items():
            for command in {word.split("/cmd/")[-1].split("cmd/")[-1] for word in text.split() if "cmd/" in word}:
                with self.subTest(dockerfile=name, command=command):
                    self.assertIn(name, images.plan([f"backend-go/cmd/{command}/main.go"]))

    def test_ignore_files_build_the_images_of_their_context(self):
        self.assertEqual([name for name in self.ALL_GO if name != images.ROOT_CONTEXT_GO], images.plan(["backend-go/.dockerignore"]))
        self.assertEqual([images.ROOT_CONTEXT_GO, images.ALL_PYTHON], images.plan([".dockerignore"]))

    def test_a_dockerfile_builds_itself(self):
        for name in (*self.ALL_GO, "backend/Dockerfile.roles", "plugins/Dockerfile"):
            self.assertEqual([name], images.plan([name]))

    def test_changes_no_image_compiles_build_nothing(self):
        self.assertEqual([], images.plan(["backend-go/internal/a/b_test.go", "backend-go/internal/a/testdata/x.json",
                                          "backend-go/docs/a.md", "backend/main.py", "app/lib/main.dart"]))

    def test_the_command_line_reads_nul_separated_paths(self):
        done = subprocess.run(["python3", images.__file__, "plan"], input=b"backend-go/cmd/apid/a b.go\0docs/x.md\0",
                              capture_output=True, check=True)
        self.assertEqual(["backend-go/Dockerfile.apid"], json.loads(done.stdout))

    def test_every_edge_build_input_builds_the_edge_image(self):
        for path in ("src/main.rs", "Cargo.toml", "Cargo.lock", "rust-toolchain.toml", "Dockerfile"):
            with self.subTest(path=path):
                self.assertEqual(["backend/edge/Dockerfile"], images.plan([f"backend/edge/{path}"]))
        self.assertEqual([images.ROOT_CONTEXT_GO, "backend/edge/Dockerfile"], images.plan([images.SILERO_MODEL]))
        self.assertEqual([], images.plan(["backend/edge_notes.md"]))

    def test_every_path_the_edge_dockerfile_copies_selects_it(self):
        lines = (ROOT / images.EDGE_DOCKERFILE).read_text(encoding="utf-8").splitlines()
        sources = [line.split()[1] for line in lines if line.startswith("COPY ") and "--from=" not in line]
        self.assertTrue(sources)
        for source in sources:
            path = source + "any-file" if source.endswith("/") else source
            with self.subTest(path=path):
                self.assertIn(images.EDGE_DOCKERFILE, images.plan([path]))


class Discovery(unittest.TestCase):
    """The scope job plans from a sparse checkout, where a Dockerfile may exist only in HEAD."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        # A Git hook exports GIT_DIR, which would point these commands at the real repository.
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        self.script = self.root / ".github/scripts/merge_image_builds.py"
        self.script.parent.mkdir(parents=True)
        shutil.copy(images.__file__, self.script)
        (self.root / "backend-go").mkdir()
        (self.root / "backend-go/go.mod").write_text("module fixture\n", encoding="utf-8")

    def add_dockerfiles(self):
        for name, text in images.go_dockerfiles().items():
            (self.root / name).write_text(text, encoding="utf-8")

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
                        *args], cwd=self.root, env=self.env, check=True, capture_output=True)

    def commit(self):
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "fixture")

    def plan(self, path):
        return subprocess.run(["python3", str(self.script), "plan"], input=path.encode(), env=self.env, capture_output=True)

    def assert_plans_go_images(self):
        every = ["backend-go/Dockerfile", "backend-go/Dockerfile.apid", "backend-go/Dockerfile.gatewayd",
                 "backend-go/Dockerfile.listend"]
        for path, expected in (("backend-go/internal/a/b.go", every), ("backend-go/go.mod", every),
                               ("backend-go/cmd/apid/main.go", ["backend-go/Dockerfile.apid"]),
                               ("backend-go/cmd/pushd/main.go", ["backend-go/Dockerfile"])):
            with self.subTest(path=path):
                done = self.plan(path)
                self.assertEqual(0, done.returncode, done.stderr)
                self.assertEqual(expected, json.loads(done.stdout))

    def test_a_sparse_checkout_without_dockerfiles_still_plans_every_go_image(self):
        self.add_dockerfiles()
        self.commit()
        self.git("sparse-checkout", "set", "--no-cone", "/.github/")
        self.assertEqual([], list(self.root.glob("backend-go/Dockerfile*")))
        self.assert_plans_go_images()

    def test_a_tree_without_git_is_read_from_disk(self):
        self.add_dockerfiles()
        self.assert_plans_go_images()

    def assert_plan_fails(self):
        done = self.plan("backend-go/go.mod")
        self.assertNotEqual(0, done.returncode)
        self.assertEqual(b"", done.stdout)
        return done.stderr.decode()

    def test_finding_no_go_dockerfile_fails(self):
        self.assertIn("no backend-go/Dockerfile* found", self.assert_plan_fails())
        self.commit()
        self.assertIn("no backend-go/Dockerfile* found", self.assert_plan_fails())

    def test_a_git_error_fails_instead_of_reading_the_disk(self):
        self.add_dockerfiles()
        self.git("init", "-q")  # HEAD has no commit yet.
        self.assertIn("CalledProcessError", self.assert_plan_fails())


class Commands(unittest.TestCase):
    def test_nothing_is_pushed_or_loaded(self):
        for command in built(*images.plan([".dockerignore", "backend-go/go.mod"])):
            self.assertIn("type=cacheonly", command)
            self.assertNotIn("--push", command)

    def test_go_images_use_the_release_build_context(self):
        contexts = {command[-2]: command[-1] for command in built(*images.go_dockerfiles())}
        release = (WORKFLOWS / "gcp_backend.yml").read_text(encoding="utf-8")
        for name in ("backend-go/Dockerfile", "backend-go/Dockerfile.apid", "backend-go/Dockerfile.listend"):
            self.assertIn(f"--file {name} {contexts[name]}\n", release)

    def test_roles_build_every_target_on_the_public_base(self):
        commands = built("backend/Dockerfile.roles")
        targets = {command[command.index("--target") + 1] for command in commands}
        self.assertEqual({image["target"] for image in REGISTRY["images"] if image["dockerfile"] == "backend/Dockerfile.roles"}, targets)
        for command in commands:
            self.assertIn(f"PYTHON_BASE_IMAGE={BASE}", command)
            self.assertIn(f"{images.PRIVATE_PYTHON_BASE}=docker-image://{BASE}", command)

    def test_the_root_ignore_file_builds_every_cpu_image_and_no_gpu_image(self):
        names = {command[command.index("--file") + 1] for command in built(images.ALL_PYTHON)}
        expected = {image["dockerfile"] for image in REGISTRY["images"] if image.get("pull_request_smoke")}
        self.assertEqual(expected | {"backend/edge/Dockerfile"}, names)
        self.assertNotIn("backend/parakeet/Dockerfile", names)

    def test_gpu_and_deleted_dockerfiles_are_skipped(self):
        self.assertEqual([], built("backend/parakeet/Dockerfile", "backend-go/Dockerfile.deleted"))


class Build(unittest.TestCase):
    def attempt(self, *codes):
        run = mock.Mock(side_effect=[mock.Mock(returncode=code) for code in codes])
        with mock.patch("builtins.print"):
            return images.build(["docker"], run=run, sleep=lambda _: None), run.call_count

    def test_a_transient_failure_is_retried_and_a_real_one_fails(self):
        self.assertEqual((True, 2), self.attempt(1, 0))
        self.assertEqual((False, 3), self.attempt(1, 1, 1))

    def test_every_image_is_tried_before_the_job_fails(self):
        with mock.patch.object(images, "build", side_effect=[False, True]) as build, mock.patch("builtins.print"):
            self.assertEqual(1, images.main(["build", "backend-go/Dockerfile", "backend-go/Dockerfile.apid"]))
        self.assertEqual(2, build.call_count)


class Workflow(unittest.TestCase):
    def test_only_merge_groups_build_and_the_python_base_matches_role_images(self):
        job = WORKFLOW["jobs"]["images"]
        self.assertEqual("github.event_name == 'merge_group' && needs.port-task-tests.outputs.images != '[]'", job["if"])
        self.assertNotIn("permissions", job)
        role = yaml.load((WORKFLOWS / "role_images.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        self.assertEqual(role["env"]["PUBLIC_PYTHON_BASE"], job["steps"][-1]["env"]["PUBLIC_PYTHON_BASE"])


if __name__ == "__main__":
    unittest.main()
