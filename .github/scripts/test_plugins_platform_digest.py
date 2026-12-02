"""Exercise the production staging step with offline registry and Cloud Run responses."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


REPO = Path(__file__).resolve().parents[2]
REPOSITORY = "gcr.io/based-hardware/plugins"
INDEX = "sha256:b7a45e02da7da6085867bd1ce3d563fab5450b01438bf6bfe8b45f8a0ee52608"
CHILD = "sha256:612be7e7b1bb3182cdecd6963562a1bc597f005b35e506bcdefaf293f571e06e"
SOURCE = "a1d6219b5cc75e6707b82c3f725ad26e554d6c87"
WORKFLOW = "5a093802d6f003f0fe488f7051f87073205e1889"
CANDIDATE = "plugins-a1d6219b5cc7-46823697790-1"
IMAGE_MEDIA_TYPE = "application/vnd.oci.image.manifest.v1+json"
AMD64 = {"os": "linux", "architecture": "amd64"}
ARM64 = {"os": "linux", "architecture": "arm64"}
STUB = """#!/usr/bin/env python3
import json
import os
from pathlib import Path
import sys

args = sys.argv[1:]
command = Path(sys.argv[0]).name
with open(os.environ["CALLS"], "a") as calls:
    print(json.dumps([command, *args]), file=calls)
if command == "docker":
    assert args[:3] == ["buildx", "imagetools", "inspect"], args
    if args[3] == "--raw":
        print(os.environ["REGISTRY_MANIFEST"])
    else:
        assert args[3:5] == ["--format", "{{json .Image}}"], args
        print(os.environ["IMAGE_CONFIG"])
elif args[:3] == ["run", "revisions", "describe"]:
    print(os.environ["REVISION_JSON"])
elif args[:3] == ["run", "services", "describe"]:
    print(os.environ["SERVICE_JSON"])
else:
    assert args[:2] == ["run", "deploy"], args
"""


class PluginsStageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        workflow = yaml.safe_load((REPO / ".github/workflows/gcp_plugins.yml").read_text())
        cls.stage = next(
            step["run"] for step in workflow["jobs"]["deploy"]["steps"]
            if step.get("name") == "Stage and verify production Cloud Run revision"
        )

    def setUp(self):
        self.child = {"mediaType": IMAGE_MEDIA_TYPE, "digest": CHILD, "platform": AMD64}
        attestation = {
            "mediaType": IMAGE_MEDIA_TYPE,
            "digest": "sha256:" + "a" * 64,
            "platform": {"os": "unknown", "architecture": "unknown"},
            "annotations": {"vnd.docker.reference.type": "attestation-manifest"},
        }
        self.manifest = {
            "schemaVersion": 2,
            "mediaType": "application/vnd.oci.image.index.v1+json",
            "manifests": [self.child, attestation],
        }
        self.config = AMD64
        self.revision = {
            "metadata": {"labels": {"commit-sha": SOURCE, "workflow-sha": WORKFLOW}},
            "status": {
                "imageDigest": f"{REPOSITORY}@{CHILD}",
                "conditions": [{"type": "Ready", "status": "True"}],
            },
        }
        self.traffic = [{"revisionName": "plugins-00090-ks9", "percent": 100}]

    def run_stage(self, pushed_digest=INDEX):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            stub = directory / "docker"
            stub.write_text(STUB)
            stub.chmod(0o755)
            (directory / "gcloud").symlink_to(stub)
            summary = directory / "summary"
            calls = directory / "calls"
            env = {
                **os.environ,
                "PATH": f"{tmp}:{os.environ['PATH']}",
                "IMAGE": f"{REPOSITORY}@{pushed_digest}",
                "GITHUB_STEP_SUMMARY": str(summary),
                "CALLS": str(calls),
                "SOURCE_SHA": SOURCE,
                "WORKFLOW_SHA": WORKFLOW,
                "GITHUB_RUN_ID": "46823697790",
                "GITHUB_RUN_ATTEMPT": "1",
                "GCP_PROJECT_ID": "based-hardware",
                "REGION": "us-central1",
                "SERVICE": "plugins",
                "REGISTRY_MANIFEST": json.dumps(self.manifest),
                "IMAGE_CONFIG": json.dumps(self.config),
                "REVISION_JSON": json.dumps(self.revision),
                "SERVICE_JSON": json.dumps({"status": {"traffic": self.traffic}}),
            }
            result = subprocess.run(
                ["bash", "-eo", "pipefail", "-c", self.stage], cwd=REPO, env=env, capture_output=True, text=True,
            )
            self.calls = [json.loads(line) for line in calls.read_text().splitlines()]
            self.summary = summary.read_text() if summary.exists() else ""
            return result

    def test_index_resolves_reported_child_but_deploys_pinned_index(self):
        result = self.run_stage()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls[0], ["docker", "buildx", "imagetools", "inspect", "--raw", f"{REPOSITORY}@{INDEX}"])
        self.assertEqual(self.calls[1][-1], f"{REPOSITORY}@{CHILD}")
        deploy = self.calls[2]
        self.assertEqual(deploy[:4], ["gcloud", "run", "deploy", "plugins"])
        self.assertEqual(deploy[deploy.index("--image") + 1], f"{REPOSITORY}@{INDEX}")
        self.assertIn("--no-traffic", deploy)
        self.assertIn(f"Pushed registry digest (index or direct manifest): {INDEX}", self.summary)
        self.assertIn(f"Verified Cloud Run platform digest: {CHILD}", self.summary)

    def test_direct_oci_and_docker_manifests_allow_bare_digest(self):
        self.revision["status"]["imageDigest"] = CHILD
        for media_type in (IMAGE_MEDIA_TYPE, "application/vnd.docker.distribution.manifest.v2+json"):
            with self.subTest(media_type=media_type):
                self.manifest = {"schemaVersion": 2, "mediaType": media_type}
                result = self.run_stage(CHILD)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"Verified Cloud Run platform digest: {CHILD}", self.summary)

    def test_index_digest_and_unrelated_revision_digests_fail(self):
        for observed in (INDEX, "sha256:" + "c" * 64, f"gcr.io/other/plugins@{CHILD}"):
            with self.subTest(observed=observed):
                self.revision["status"]["imageDigest"] = observed
                result = self.run_stage()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Cloud Run image digest mismatch", result.stderr)
                self.assertEqual(self.summary, "")

    def test_ambiguous_or_wrong_platform_index_fails_before_deploy(self):
        for descriptors in ([self.child, self.child], [{**self.child, "platform": ARM64}]):
            with self.subTest(descriptors=descriptors):
                self.manifest["manifests"] = descriptors
                result = self.run_stage()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("exactly one runnable linux/amd64 child", result.stderr)
                self.assertEqual([call[0] for call in self.calls], ["docker"])

    def test_wrong_image_config_platform_fails_before_deploy(self):
        self.config = ARM64
        for manifest in (self.manifest, {"schemaVersion": 2, "mediaType": IMAGE_MEDIA_TYPE}):
            with self.subTest(manifest=manifest):
                self.manifest = manifest
                result = self.run_stage()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("runnable image config must declare linux/amd64", result.stderr)
                self.assertEqual([call[0] for call in self.calls], ["docker", "docker"])

    def test_candidate_traffic_still_fails(self):
        self.traffic = [{"revisionName": CANDIDATE, "percent": 100}]
        result = self.run_stage()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.summary, "")


if __name__ == "__main__":
    unittest.main()
