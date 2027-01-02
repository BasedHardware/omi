"""Production images must build from digest-pinned bases and verify the CUDA package they install."""
from pathlib import Path
import re
import sys
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend/scripts"))
from role_images import DEFAULT_PYTHON_BASE  # noqa: E402

PYTHON_DOCKERFILES = (
    "backend/Dockerfile", "backend/Dockerfile.roles", "backend/Dockerfile.desktop_backend",
    "backend/pusher/Dockerfile", "plugins/Dockerfile", "backend/modal/Dockerfile", "backend/diarizer/Dockerfile",
    "backend/modal/Dockerfile.notifications_job", "backend/modal/Dockerfile.day3_reengagement_email_job",
    "backend/modal/Dockerfile.x_connector_sync_job", "backend/modal/Dockerfile.frame_request_retention_job",
    "backend/modal/Dockerfile.finops_unit_cost_job",
)
# Every deploy build of those Dockerfiles that names the file literally; gcp_diarizer.yml picks it in the script.
# An old commit's Dockerfile still names the movable tag, so the workflow passes the digest itself.
BUILDS = {
    (".github/actions/deploy-backend-stack/action.yml", "backend/Dockerfile"): 2,
    (".github/workflows/desktop_backend_auto_dev.yml", "backend/Dockerfile.desktop_backend"): 1,
    (".github/workflows/desktop_backend_prod.yml", "backend/Dockerfile.desktop_backend"): 1,
    (".github/workflows/gcp_backend.yml", "backend/Dockerfile"): 1,
    (".github/workflows/gcp_backend_pusher.yml", "backend/Dockerfile"): 1,
    (".github/workflows/gcp_backend_pusher.yml", "backend/pusher/Dockerfile"): 1,
    (".github/workflows/gcp_backend_pusher_auto_deploy.yml", "backend/pusher/Dockerfile"): 1,
    (".github/workflows/gcp_day3_reengagement_email_job.yml", "backend/modal/Dockerfile.day3_reengagement_email_job"): 1,
    (".github/workflows/gcp_day3_reengagement_email_job_auto_dev.yml",
     "backend/modal/Dockerfile.day3_reengagement_email_job"): 1,
    (".github/workflows/gcp_finops_unit_cost_job.yml", "backend/modal/Dockerfile.finops_unit_cost_job"): 1,
    (".github/workflows/gcp_frame_request_retention_job.yml", "backend/modal/Dockerfile.frame_request_retention_job"): 1,
    (".github/workflows/gcp_llm_gateway.yml", "backend/Dockerfile"): 1,
    (".github/workflows/gcp_models.yml", "backend/modal/Dockerfile"): 1,
    (".github/workflows/gcp_notifications_job.yml", "backend/modal/Dockerfile.notifications_job"): 2,
    (".github/workflows/gcp_plugins.yml", "plugins/Dockerfile"): 2,
    (".github/workflows/gcp_x_connector_sync_job.yml", "backend/modal/Dockerfile.x_connector_sync_job"): 1,
}


def bases(text: str) -> set[str]:
    """External images a Dockerfile builds from, with ARG defaults expanded."""
    arguments = dict(re.findall(r"^ARG (\w+)=(\S+)$", text, re.M))
    stages = set(re.findall(r"^FROM \S+ AS (\S+)$", text, re.M))
    return {re.sub(r"\$\{(\w+)\}", lambda m: arguments[m.group(1)], base)
            for base in re.findall(r"^FROM (\S+)", text, re.M) if base not in stages}


def python_builds(path: Path) -> list[tuple[str, list[str]]]:
    """(Dockerfile, PYTHON_BASE_IMAGE build-args) of every build step in a workflow or composite action."""
    doc = yaml.safe_load(path.read_text())
    jobs = [doc["runs"]] if "runs" in doc else doc["jobs"].values()
    found = []
    for step in (step for job in jobs for step in job.get("steps") or []):
        commands = []
        if step.get("uses", "").startswith("docker/build-push-action@"):
            commands.append((step["with"]["file"], step["with"].get("build-args", "")))
        for line in re.sub(r"\\\n", " ", step.get("run", "")).split("\n"):
            named = re.search(r"\bdocker build\b.*\s-f\s+\"?([^\s\"]+)", line)
            if named:
                commands.append((named.group(1), line))
        for file, arguments in commands:
            for name in PYTHON_DOCKERFILES:
                if file == name or file.endswith("/" + name):
                    images = re.findall(r"\bPYTHON_BASE_IMAGE=([^\s\"]+)", arguments)
                    default = (doc.get("env") or {}).get("PYTHON_BASE_IMAGE", "")
                    found.append((name, [default if image == "$PYTHON_BASE_IMAGE" else image for image in images]))
    return found


class DockerBasePinTests(unittest.TestCase):
    def test_bases_are_pinned_by_digest(self):
        self.assertRegex(DEFAULT_PYTHON_BASE, r"@sha256:[0-9a-f]{64}$")
        for name in PYTHON_DOCKERFILES:
            self.assertEqual(bases((ROOT / name).read_text()), {DEFAULT_PYTHON_BASE}, name)
        (nemo,) = bases((ROOT / "backend/parakeet/Dockerfile").read_text())
        self.assertRegex(nemo, r"^nvcr\.io/nvidia/nemo:\S+@sha256:[0-9a-f]{64}$")

    def test_deploy_workflows_build_on_the_same_python_base(self):
        for name in ("gcp_backend", "gcp_llm_gateway", "gcp_plugins", "gcp_models", "gcp_diarizer"):
            text = (ROOT / f".github/workflows/{name}.yml").read_text()
            named = set(re.findall(r"gcr\.io/based-hardware-dev/python:[^\s\")]+", text))
            self.assertEqual(named, {DEFAULT_PYTHON_BASE}, name)

    def test_every_deploy_build_passes_the_pinned_python_base(self):
        found = {}
        for path in (*sorted((ROOT / ".github/workflows").glob("gcp_*.yml")),
                     *sorted((ROOT / ".github/workflows").glob("desktop_backend_*.yml")),
                     *sorted((ROOT / ".github/actions").glob("*/action.yml"))):
            where = str(path.relative_to(ROOT))
            for name, images in python_builds(path):
                self.assertEqual(images, [DEFAULT_PYTHON_BASE], f"{where}: build of {name}")
                found[where, name] = found.get((where, name), 0) + 1
        self.assertEqual(found, BUILDS)

    def test_cuda_package_is_verified_before_it_is_installed(self):
        for name in ("backend/modal/Dockerfile", "backend/diarizer/Dockerfile"):
            text = (ROOT / name).read_text()
            package = re.search(r"wget https://developer\.download\.nvidia\.com/\S+/(\S+\.deb)", text)
            check = re.search(r'echo "[0-9a-f]{64}  (\S+)" \| sha256sum -c - && \\\n', text)
            self.assertTrue(package and check, name)
            self.assertEqual(package.group(1), check.group(1))
            self.assertLess(package.end(), check.start())
            self.assertLess(check.start(), text.index(f"dpkg -i {package.group(1)}"))


if __name__ == "__main__":
    unittest.main()
