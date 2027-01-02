"""Offline deployment fixtures for both directions. No cloud credentials or cluster required."""

import copy
import json
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, call, patch

import yaml

import side_service_image as gate
import test_worker_image_only as fixtures

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend/scripts"))
# Only the interactive messaging CLI needs google-auth.
with patch.dict(sys.modules, {"google.oauth2.credentials": Mock(), "google.auth.transport.requests": Mock()}):
    import side_service_roll as writer

OLD, NEW = "a" * 40, "b" * 40
BINDING = f"{OLD},sha256:{'1'*64},sha256:{'2'*64},5,0"


def inputs():
    workflow = yaml.safe_load((ROOT / gate.WORKFLOW).read_text())
    fields = workflow[True]["workflow_dispatch"]["inputs"]
    values = {key: str(field.get("default", "")).lower() for key, field in fields.items()}
    values.update(environment="prod", release_version=BINDING)
    values.update(mode=gate.MESSAGING, requested_by="deployer", release_sha=NEW)
    return values


class Fixture(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            patch.dict(
                os.environ,
                RUNNER_TEMP=self.enterContext(tempfile.TemporaryDirectory()),
                GITHUB_RUN_ID="123",
                ENABLED="true",
            )
        )


class Contract(Fixture):
    def test_workflow(self):
        workflow = yaml.safe_load((ROOT / gate.WORKFLOW).read_text())
        self.assertIn(gate.MESSAGING, workflow[True]["workflow_dispatch"]["inputs"]["mode"]["options"])
        job = workflow["jobs"][gate.MESSAGING]
        self.assertEqual(job["environment"], "prod")
        self.assertEqual(job["steps"][0]["with"]["ref"], "${{ github.workflow_sha }}")
        self.assertEqual(job["steps"][1]["uses"], "./.github/actions/side-service-image")
        self.assertEqual(job["steps"][1]["with"]["project_id"], "${{ vars.RUNTIME_GCP_PROJECT_ID }}")
        self.assertFalse(workflow["concurrency"]["cancel-in-progress"])
        self.assertIn("deploy-backend-cloud-run-prod", workflow["concurrency"]["group"])

    def test_reject_mixed_or_unpinned_inputs(self):
        for change in (
            dict(mode="record-seal-image-only"),
            dict(environment="development"),
            dict(break_glass_lock="true"),
            dict(skip_eligibility_proof="true"),
            dict(service_images="injected"),
            dict(release_version=BINDING + ",other"),
            dict(release_version=BINDING.replace("sha256:", "")),
            dict(release_version=BINDING.replace(",5,", ",0,")),
            dict(service="diarizer"),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                gate.parse({**inputs(), **change})

    def test_disabled_before_release_or_credentials(self):
        with patch.dict(os.environ, ENABLED=""), patch.object(gate, "command") as run:
            with self.assertRaisesRegex(ValueError, "disabled"):
                gate.admit(gate.parse(inputs()))
            run.assert_not_called()

    def test_both_eligibility_proofs_and_exact_forward_run(self):
        roll = replace(gate.parse(inputs()), run_id="123")

        def proof(sha):
            return {
                "workflow_runs": [
                    dict(
                        name="Release Eligibility",
                        path=gate.release.RELEASE_WORKFLOW_PATH,
                        event="push",
                        status="completed",
                        conclusion="success",
                        head_sha=sha,
                        head_branch="main",
                        head_repository={"full_name": gate.REPO},
                    )
                ]
            }

        with patch.object(gate, "command"), patch.object(gate, "api", side_effect=[proof(OLD), proof(OLD)]):
            with self.assertRaises(gate.release.ReleaseAdmissionError):
                gate.admit(roll)
        wrong = dict(path=".github/workflows/gcp_diarizer.yml", run_attempt=1)
        with patch.object(gate, "command"), patch.object(gate, "api", side_effect=[proof(OLD), proof(NEW), wrong]):
            with self.assertRaisesRegex(ValueError, "Untrusted"):
                gate.admit(roll)

        action = yaml.safe_load((ROOT / ".github/actions/side-service-image/action.yml").read_text())
        readiness = next(
            step for step in action["runs"]["steps"] if step.get("uses", "").endswith("/firestore-readiness")
        )
        self.assertTrue(action["inputs"]["project_id"]["required"])
        self.assertEqual(readiness["with"]["project_id"], "${{ inputs.project_id }}")
        self.assertEqual(readiness["with"]["source_sha"], "${{ steps.admission.outputs.destination_sha }}")
        forward = dict(
            path=gate.WORKFLOW, run_attempt=1, event="workflow_dispatch", head_branch="main",
            head_repository={"full_name": gate.REPO}, status="completed",
        )
        for run_id, expected in (("0", NEW), ("123", OLD)):
            output = Path(os.environ["RUNNER_TEMP"]) / f"output-{run_id}"
            with (
                patch.dict(os.environ, GITHUB_OUTPUT=str(output)),
                patch.object(gate, "command"),
                patch.object(gate, "api", side_effect=[proof(OLD), proof(NEW), forward]),
                patch.object(gate, "artifact", return_value={}),
            ):
                gate.admit(replace(roll, run_id=run_id))
            self.assertIn(f"destination_sha={expected}", output.read_text().splitlines())

    def test_role_qualification(self):
        roll = gate.parse(inputs())
        entry = dict(
            name="backend-workers",
            tag=f"{gate.WORKERS}:{NEW[:12]}",
            ref=roll.target,
            probe={"ok": True},
            entrypoints=["utils.messaging.maintenance"],
        )
        manifest = dict(sha=NEW, images=[entry])
        self.assertTrue(gate.qualified_role(manifest, NEW, roll.target))
        self.assertFalse(gate.qualified_role(manifest, NEW, roll.prior))
        entry["probe"]["ok"] = False
        self.assertFalse(gate.qualified_role(manifest, NEW, roll.target))


class Job(Fixture):
    def setUp(self):
        super().setUp()
        self.roll = gate.parse(inputs())
        self.job = writer.messaging.desired_job(self.roll.prior)
        self.job.update(
            uid="uid",
            etag="etag",
            generation="5",
            observedGeneration="5",
            terminalCondition={"state": "CONDITION_SUCCEEDED"},
            annotations={"owner": "keep"},
        )
        self.validations = []
        self.writes = []
        self.drift = None

    def api(self, path, body=None):
        if path == writer.JOB:
            return copy.deepcopy(self.job)
        self.assertEqual(body["etag"], self.job["etag"])
        result = copy.deepcopy(body)
        if path == writer.JOB + "?validateOnly=true":
            self.validations.append(result)
            if len(self.validations) == self.drift:
                result["annotations"].clear()
            return {"metadata": {"@type": writer.cloud.JOB_TYPE, **result}}
        self.assertEqual(path, writer.JOB + "?validateOnly=false")
        self.writes.append(result)
        gen = str(int(self.job["generation"]) + 1)
        self.job.update(result, generation=gen, observedGeneration=gen, etag="etag" + gen)
        return {
            "name": "projects/based-hardware/locations/us-central1/operations/update",
            "done": True,
            "response": {"@type": writer.cloud.JOB_TYPE, **self.job},
        }

    def test_exact_documents_image_only_and_inverse(self):
        original = writer.configuration(self.job)
        expected = copy.deepcopy(original)
        expected["template"]["template"]["containers"][0]["image"] = self.roll.target
        writer.job_roll(self.roll, False, self.api)
        self.assertEqual(self.validations, [{**doc, "etag": "etag"} for doc in (original, expected)])
        self.assertFalse(self.writes)
        writer.job_roll(self.roll, True, self.api)
        self.assertEqual(writer.configuration(self.job), expected)
        inverse = replace(self.roll, run_id="123")
        writer.job_roll(inverse, False, self.api)
        writer.job_roll(inverse, True, self.api)
        self.assertEqual(writer.configuration(self.job), original)
        self.assertEqual(len(self.writes), 2)

    def test_validation_drift_on_either_side_blocks_write(self):
        for self.drift in (1, 2):
            self.validations.clear()
            with self.assertRaisesRegex(ValueError, "projection"):
                writer.job_roll(self.roll, False, self.api)
        self.assertFalse(self.writes)

    def test_generation_receipt_and_live_drift(self):
        writer.job_roll(self.roll, False, self.api)
        self.job["annotations"].clear()
        with self.assertRaisesRegex(ValueError, "receipt"):
            writer.job_roll(self.roll, True, self.api)
        self.job["generation"] = "6"
        with self.assertRaisesRegex(ValueError, "generation"):
            writer.job_roll(self.roll, True, self.api)
        self.assertFalse(self.writes)


if __name__ == "__main__":
    unittest.main()
