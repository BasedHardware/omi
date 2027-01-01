"""Merge groups build the images they change (#31317, #31616 merged green and failed the release build)."""

import json
import subprocess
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
