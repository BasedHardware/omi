"""Offline contracts for the protected listend workflow and OCI verifier."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent.parent
SHA = "a" * 40
RELAY = "gcr.io/based-hardware/listend@sha256:" + "b" * 64
RECEIVER = "gcr.io/based-hardware/backend@sha256:" + "c" * 64
MANIFEST = "application/vnd.oci.image.manifest.v1+json"
INDEX = "application/vnd.oci.image.index.v1+json"
AMD64_DIGEST = "sha256:" + "d" * 64


class ListendAdmissionTest(unittest.TestCase):
    def setUp(self):
        self.device = tempfile.TemporaryDirectory()
        self.addCleanup(self.device.cleanup)
        self.event = Path(self.device.name) / "event.json"
        self.inputs = dict(
            mode="listend-dark-apply", environment="prod", branch="main", expected_sha=SHA,
            listend_source_sha=SHA, listend_image=RELAY, listend_receiver_image=RECEIVER,
        )

    def admit(self, inputs=None, **env_overrides):
        self.event.write_text(json.dumps({"inputs": self.inputs | (inputs or {})}))
        return subprocess.run(
            ["bash", SCRIPTS / "admit-listend-dark.sh"],
            env=os.environ | dict(
                GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_REF="refs/heads/main",
                GITHUB_RUN_ATTEMPT="1", GITHUB_SHA=SHA, GITHUB_WORKFLOW_SHA=SHA,
                GITHUB_EVENT_PATH=str(self.event),
            ) | env_overrides,
            capture_output=True, text=True, check=False,
        )

    def test_admits_exact_dark_apply_and_install_bound_rollback(self):
        self.assertEqual(self.admit().returncode, 0)
        rollback = dict(
            mode="listend-dark-rollback", listend_install_run="12345",
            listend_source_sha="", listend_image="", listend_receiver_image="",
        )
        self.assertEqual(self.admit(rollback).returncode, 0)
        self.assertNotEqual(self.admit(rollback | {"listend_install_run": ""}).returncode, 0)
        self.assertNotEqual(self.admit(rollback | {"listend_image": RELAY}).returncode, 0)

    def test_live_edge_requires_lock_revision_and_pinned_relay_only(self):
        for mode in ("listend-edge-one", "listend-edge-zero", "listend-image"):
            request = dict(mode=mode, helm_revision="16", listend_receiver_image="", break_glass_lock="false")
            arm = "deadbeef-dead-beef-dead-beefdeadbeef:17:1800000000:" + "a" * 32 + ":" + "b" * 64
            if mode == "listend-edge-one":
                request.update(helm_revision="", listend_guard=arm)
            elif mode == "listend-edge-zero":
                request.update(listend_guard=arm + ":123:" + SHA)
            self.assertEqual(self.admit(request).returncode, 0)
            for bad in ("stale", arm + "\n", "" if mode != "listend-image" else arm):
                self.assertNotEqual(self.admit(request | dict(listend_guard=bad)).returncode, 0)
            for bad in (dict(break_glass_lock="true"), dict(environment="development"), dict(helm_revision="16" if mode == "listend-edge-one" else ""),
                        dict(helm_revision="-1"), dict(helm_revision="3\n"), dict(listend_source_sha=""),
                        dict(listend_image=RECEIVER), dict(listend_receiver_image=RECEIVER),
                        dict(listend_install_run="3"), dict(mode="listend-edge-two"), dict(edgePercent="1"),
                        dict(image_tag="latest"), dict(expected_sha="b" * 40)):
                with self.subTest(bad=bad):
                    self.assertNotEqual(self.admit(request | bad).returncode, 0)

    def test_denies_before_credentials(self):
        for inputs in (
            {"branch": "test"}, {"environment": "development"}, {"expected_sha": ""},
            {"listend_source_sha": ""}, {"listend_image": RELAY.split("@")[0] + ":latest"},
            {"listend_image": RECEIVER}, {"listend_receiver_image": RELAY},
            {"chart": "backend/charts/backend-listen"}, {"namespace": "default"},
            {"cloud_run_service": "backend"}, {"external_weight": "1"}, {"replicaCount": "1"},
            {"mode": "deploy"}, {"listend_guard": "unrelated"}, {"helm_revision": "2"}, {"break_glass_lock": "true"},
            {"listen_edge_image_digest": "sha256:" + "e" * 64}, {"image_reference": RECEIVER},
        ):
            with self.subTest(inputs=inputs):
                self.assertNotEqual(self.admit(inputs).returncode, 0)
        for env in (
            {"GITHUB_REF": "refs/heads/test"}, {"GITHUB_EVENT_NAME": "push"},
            {"GITHUB_RUN_ATTEMPT": "2"}, {"GITHUB_WORKFLOW_SHA": "e" * 40},
        ):
            with self.subTest(env=env):
                self.assertNotEqual(self.admit(**env).returncode, 0)

    def test_prod_job_requires_credentialless_admission(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/gcp_backend_listen_helm.yml").read_text())
        self.assertIn("deploy-gke-backend-prod", workflow["concurrency"]["group"])
        self.assertFalse(workflow["concurrency"]["cancel-in-progress"])
        jobs = workflow["jobs"]
        live, dark, publish = jobs["apply-listend-dark"]["steps"][-3:]
        self.assertEqual(publish["if"], "inputs.mode == 'listend-edge-one'")
        self.assertEqual(publish["with"]["if-no-files-found"], "error")
        self.assertEqual(live["env"]["LISTEND_GUARD"], "${{ inputs.listend_guard }}")
        self.assertEqual(live["if"], "startsWith(inputs.mode, 'listend-edge-') || inputs.mode == 'listend-image'")
        self.assertIn("verify-listend-image.sh", live["run"])
        self.assertIn("listend_edge.py", live["run"])
        self.assertEqual(dark["if"], "startsWith(inputs.mode, 'listend-dark-')")
        preflight = jobs["admit-listend-dark"]
        self.assertEqual(preflight["permissions"], {"contents": "read"})
        self.assertNotIn("environment", preflight)
        self.assertIn("admit-listend-dark.sh", preflight["steps"][-1]["run"])
        self.assertEqual(jobs["apply-listend-dark"]["needs"], "admit-listend-dark")
        self.assertEqual(jobs["apply-listend-dark"]["environment"], "prod")
        self.assertIn("!startsWith(inputs.mode, 'listend-')", jobs["helm-upgrade"]["if"])
        self.assertIn("inputs.mode == 'deploy'", jobs["deploy-neg-coverage-exporter"]["if"])


class ListendImageTest(unittest.TestCase):
    def verify(self, manifest, config, config_ref):
        with tempfile.TemporaryDirectory() as tmp:
            docker = Path(tmp) / "docker"
            docker.write_text(
                '#!/bin/bash\n'
                'set -eu\n'
                '[[ "$1 $2 $3" == "buildx imagetools inspect" ]]\n'
                'if [[ "$4" == --raw ]]; then\n'
                '  [[ "$5" == "$ROOT_IMAGE" ]]\n'
                '  printf "%s" "$RAW_MANIFEST"\n'
                'else\n'
                '  [[ "$4" == "$CONFIG_REF" && "$5 $6" == "--format {{json .Image}}" ]]\n'
                '  printf "%s" "$IMAGE_CONFIG"\n'
                'fi\n'
            )
            docker.chmod(0o755)
            return subprocess.run(
                ["bash", SCRIPTS / "verify-listend-image.sh", RELAY, SHA],
                env=os.environ | {
                    "PATH": f"{tmp}:{os.environ['PATH']}", "RAW_MANIFEST": json.dumps(manifest),
                    "IMAGE_CONFIG": json.dumps(config), "ROOT_IMAGE": RELAY, "CONFIG_REF": config_ref,
                },
                capture_output=True, text=True, check=False,
            )

    @staticmethod
    def config(arch="amd64", sha=SHA):
        return dict(os="linux", architecture=arch, config={"Labels": {"org.opencontainers.image.revision": sha}})

    def test_accepts_single_manifest_and_index_with_attestation(self):
        amd64 = dict(mediaType=MANIFEST, platform={"os": "linux", "architecture": "amd64"}, digest=AMD64_DIGEST)
        attestation = dict(mediaType=MANIFEST, platform={"os": "unknown", "architecture": "unknown"})
        index = dict(mediaType=INDEX, manifests=[attestation, amd64])
        config_ref = RELAY.split("@")[0] + "@" + AMD64_DIGEST
        result = self.verify(index, self.config(), config_ref)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(AMD64_DIGEST, result.stdout)
        self.assertEqual(self.verify(dict(mediaType=MANIFEST), self.config(), RELAY).returncode, 0)
        self.assertNotEqual(self.verify(index, self.config(arch="arm64"), config_ref).returncode, 0)
        self.assertNotEqual(self.verify(index, self.config(sha="e" * 40), config_ref).returncode, 0)
        for entries in ([attestation], [amd64, amd64]):
            self.assertNotEqual(
                self.verify(dict(mediaType=INDEX, manifests=entries), self.config(), config_ref).returncode, 0,
            )


class ListendRollbackTest(unittest.TestCase):
    def rollback(self, *, install_run="12345", revision=1, live_replicas=0):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            helm = directory / "helm"
            kubectl = directory / "kubectl"
            helm.write_text(
                '#!/bin/bash\n'
                'set -eu\n'
                '[[ "$2" == prod-omi-listend && "$3" == --namespace && "$4" == prod-omi-backend ]]\n'
                'case "$1" in\n'
                '  status) printf "%s" "$HELM_STATUS" ;;\n'
                '  uninstall) touch "$UNINSTALLED" ;;\n'
                '  *) exit 1 ;;\n'
                'esac\n'
            )
            kubectl.write_text(
                '#!/bin/bash\n'
                'set -eu\n'
                '[[ "$*" == "--namespace prod-omi-backend get deployment/prod-omi-listend -o json" ]]\n'
                'printf "%s" "$DEPLOYMENT"\n'
            )
            helm.chmod(0o755)
            kubectl.chmod(0o755)
            uninstalled = directory / "uninstalled"
            result = subprocess.run(
                ["bash", SCRIPTS / "run-listend-dark-helm.sh", "listend-dark-rollback", "", "", "", install_run],
                env=os.environ | {
                    "PATH": f"{tmp}:{os.environ['PATH']}",
                    "GITHUB_STEP_SUMMARY": str(directory / "summary"),
                    "UNINSTALLED": str(uninstalled),
                    "HELM_STATUS": json.dumps({
                        "version": revision, "info": {"description": "SCA-8046 dark install run=12345",
                                                       "status": "deployed"},
                    }),
                    "DEPLOYMENT": json.dumps({"spec": {"replicas": 0}, "status": {"replicas": live_replicas}}),
                },
                capture_output=True, text=True, check=False,
            )
            return result.returncode, uninstalled.exists()

    def test_only_undoes_the_original_dark_install(self):
        self.assertEqual(self.rollback(), (0, True))
        for denied in ({"install_run": "67890"}, {"revision": 2}, {"live_replicas": 1}):
            with self.subTest(denied=denied):
                code, uninstalled = self.rollback(**denied)
                self.assertNotEqual(code, 0)
                self.assertFalse(uninstalled)


if __name__ == "__main__":
    unittest.main()
