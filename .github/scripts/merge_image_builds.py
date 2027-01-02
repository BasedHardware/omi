"""Build, and never push, the Docker images a merge group's changes affect.

  plan  < NUL-separated changed paths      prints the Dockerfiles to build as JSON
  build DOCKERFILE...                      builds each one; exits 1 if any fails

A Go image compiles its packages, so Go source, go.mod and the ignore file select
it as well as its Dockerfile. The Rust edge image compiles backend/edge/, so any
path there selects it. Python images only copy source, which their own
checks cover: their Dockerfile or the root .dockerignore selects them, and
backend/runtime_images.json says which ones a public runner can build.
"""

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GO = "backend-go/"
# listend copies a model from backend/, so its context is the repository root.
ROOT_CONTEXT_GO = "backend-go/Dockerfile.listend"
ROOT_IGNORE = ".dockerignore"
EDGE = "backend/edge/"
EDGE_DOCKERFILE = EDGE + "Dockerfile"
# Dockerfile.listend and the edge Dockerfile both copy it.
SILERO_MODEL = "backend/utils/stt/assets/silero_vad.onnx"
# Expanded from the registry when building: the scope job does not check backend/ out.
ALL_PYTHON = "python-images"
PRIVATE_PYTHON_BASE = (
    "gcr.io/based-hardware-dev/python:3.11-slim-forky"
    "@sha256:c03d17c563e917ae01d419ee176cafcd15768b5b2c08f114707018401d8f97c7"
)
RETRY_DELAYS_SECONDS = (20, 60)


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, check=True, stdout=subprocess.PIPE, encoding="utf-8").stdout


def go_dockerfiles():
    """Every Go Dockerfile's text, by path.

    Read from HEAD: they are on disk in the scope job's sparse checkout only because
    cone mode adds the files beside backend-go/docs, which its path list does not say.
    Only a tree that is not a Git checkout is read from disk; a Git error is fatal.
    """
    if (ROOT / ".git").exists():
        names = git("ls-tree", "-z", "--name-only", "HEAD", "--", GO).split("\0")
        found = {name: git("show", f"HEAD:{name}") for name in names if name.startswith(GO + "Dockerfile")}
    else:
        found = {f"{GO}{path.name}": path.read_text(encoding="utf-8") for path in (ROOT / GO).glob("Dockerfile*")}
    if not found:
        # An empty plan would skip every Go image build while the gate passes.
        raise SystemExit(f"::error::no {GO}Dockerfile* found under {ROOT}; refusing to plan without Go images")
    return found


def go_images_for(path, dockerfiles):
    if path in dockerfiles:
        return {path}
    if path == ROOT_IGNORE or path == SILERO_MODEL:
        return {ROOT_CONTEXT_GO}
    if path == GO + ".dockerignore":
        return set(dockerfiles) - {ROOT_CONTEXT_GO}
    if path in (GO + "go.mod", GO + "go.sum"):
        return set(dockerfiles)
    if path.endswith("_test.go") or "/testdata/" in path:
        return set()
    if path.startswith((GO + "internal/", GO + "cmd/internal/")):
        return set(dockerfiles)
    command = re.match(re.escape(GO) + r"(cmd/[^/]+)/", path)
    if command:
        return {name for name, text in dockerfiles.items() if re.search(rf"{re.escape(command[1])}(?![\w-])", text)}
    return set()


def plan(paths):
    dockerfiles = go_dockerfiles()
    selected = set()
    for path in paths:
        selected |= go_images_for(path, dockerfiles)
        if path == ROOT_IGNORE:
            selected.add(ALL_PYTHON)
        elif path == SILERO_MODEL or path.startswith(EDGE):
            selected.add(EDGE_DOCKERFILE)
        elif path.startswith(("backend/", "plugins/")) and Path(path).name.startswith("Dockerfile"):
            selected.add(path)
    return sorted(selected)


def commands(names, registry):
    """The docker build command of every selected image a public runner can build."""
    python = {}
    for image in registry["images"]:
        if image.get("pull_request_smoke"):
            python.setdefault(image["dockerfile"], []).append((image["build_context"], image.get("target")))
    for image in registry["native_images"].values():
        python.setdefault(image["dockerfile"], []).append((image["build_context"], None))
    if ALL_PYTHON in names:
        names = sorted(set(names) - {ALL_PYTHON} | set(python))
    built = []
    for name in names:
        if name.startswith(GO):
            builds = [("." if name == ROOT_CONTEXT_GO else "backend-go", None)]
        else:
            builds = python.get(name, [])
        if not builds or not (ROOT / name).is_file():
            print(f"::notice::{name} is deleted or not buildable on a public runner; its deploy workflow builds it")
            continue
        for context, target in builds:
            command = ["docker", "buildx", "build", "--platform", "linux/amd64", "--output", "type=cacheonly"]
            if not name.startswith(GO):
                # Queue runs hold no GCP credential; stand in the public base role_images.yml uses.
                command += [
                    "--build-arg",
                    f"PYTHON_BASE_IMAGE={os.environ['PUBLIC_PYTHON_BASE']}",
                    "--build-context",
                    f"{PRIVATE_PYTHON_BASE}=docker-image://{os.environ['PUBLIC_PYTHON_BASE']}",
                ]
            if target:
                command += ["--target", target]
            built.append(command + ["--file", name, context])
    return built


def build(command, run=subprocess.run, sleep=time.sleep):
    # Finished layers stay cached, so a retry resumes at the download that failed.
    for delay in (*RETRY_DELAYS_SECONDS, None):
        print("+ " + " ".join(command), flush=True)
        if run(command, cwd=ROOT, check=False).returncode == 0:
            return True
        if delay is not None:
            print(f"::warning::image build failed; retrying in {delay}s", flush=True)
            sleep(delay)
    return False


def main(argv):
    if argv == ["plan"]:
        print(json.dumps(plan([os.fsdecode(path) for path in sys.stdin.buffer.read().split(b"\0") if path])))
        return 0
    if argv[:1] != ["build"] or len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    registry = json.loads((ROOT / "backend/runtime_images.json").read_text(encoding="utf-8"))
    # Build every image before failing, so one run reports them all.
    failed = [command for command in commands(argv[1:], registry) if not build(command)]
    for command in failed:
        print(f"::error::image build failed: {' '.join(command)}")
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
