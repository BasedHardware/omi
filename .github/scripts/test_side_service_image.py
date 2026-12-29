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


def inputs(seal):
    path = ROOT / ".github/workflows" / ("gcp_diarizer.yml" if seal else "gcp_backend.yml")
    workflow = yaml.safe_load(path.read_text())
    fields = workflow[True]["workflow_dispatch"]["inputs"]
    values = {key: str(field.get("default", "")).lower() for key, field in fields.items()}
    values.update(environment="prod", release_version=BINDING)
    if seal:
        values.update(mode=gate.SEAL, service="batch-pipeline-worker", branch=NEW)
    else:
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
    def test_workflows(self):
        # The record-seal mode retired with its Deployment; only the messaging lane is dispatchable.
        roll = gate.parse(inputs(False))
        workflow = yaml.safe_load((ROOT / roll.workflow).read_text())
        mode = gate.MESSAGING
        self.assertIn(mode, workflow[True]["workflow_dispatch"]["inputs"]["mode"]["options"])
        job = workflow["jobs"][mode]
        self.assertEqual(job["environment"], "prod")
        self.assertEqual(job["steps"][0]["with"]["ref"], "${{ github.workflow_sha }}")
        self.assertEqual(job["steps"][1]["uses"], "./.github/actions/side-service-image")
        self.assertEqual(job["steps"][1]["with"]["project_id"], "${{ vars.RUNTIME_GCP_PROJECT_ID }}")
        self.assertFalse(workflow["concurrency"]["cancel-in-progress"])
        self.assertIn("deploy-backend-cloud-run-prod", workflow["concurrency"]["group"])
        seal = yaml.safe_load((ROOT / gate.parse(inputs(True)).workflow).read_text())
        self.assertNotIn(gate.SEAL, seal["jobs"])
        self.assertNotIn(gate.SEAL, seal[True]["workflow_dispatch"]["inputs"]["mode"]["options"])

    def test_reject_mixed_or_unpinned_inputs(self):
        for seal in (True, False):
            base = inputs(seal)
            for change in (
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
                    gate.parse({**base, **change})

    def test_disabled_before_release_or_credentials(self):
        with patch.dict(os.environ, ENABLED=""), patch.object(gate, "command") as run:
            with self.assertRaisesRegex(ValueError, "disabled"):
                gate.admit(gate.parse(inputs(True)))
            run.assert_not_called()

    def test_both_eligibility_proofs_and_exact_forward_run(self):
        roll = replace(gate.parse(inputs(True)), run_id="123")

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
        wrong = dict(path=".github/workflows/gcp_backend.yml", run_attempt=1)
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
            path=roll.workflow, run_attempt=1, event="workflow_dispatch", head_branch="main",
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

    def test_seal_requires_floor_before_either_image(self):
        roll = gate.parse(inputs(True))
        with patch.object(Path, "is_file", return_value=False), patch.object(gate.proof, "resolve") as resolve:
            with self.assertRaisesRegex(gate.proof.Refused, "floor_missing"):
                gate.qualify(roll)
            resolve.assert_not_called()

    def test_seal_forward_probes_only_target_and_rollback_probes_neither(self):
        good = dict(contract=2, cases=gate.proof.EXPECTED_CASES, static=gate.proof.EXPECTED_STATIC)
        probe = Path(".github/scripts/producer_proof_contract_probe.py")
        forward = replace(gate.parse(inputs(True)), run_id="0")

        def fails_if_old(image, _probe):
            # The image being replaced predates the stricter check; the target is compliant.
            return {} if image == forward.prior else good

        with (
            patch.object(gate.proof, "resolve", side_effect=[{"revision": OLD}, {"revision": NEW}]) as resolve,
            patch.object(gate.proof, "probe_image", side_effect=fails_if_old) as check,
        ):
            gate.qualify(forward)
        self.assertEqual(resolve.call_args_list, [call(forward.prior), call(forward.target)])
        self.assertEqual(check.call_args_list, [call(forward.target, probe)])

        with (
            patch.object(gate.proof, "resolve", side_effect=[{"revision": OLD}, {"revision": NEW}]),
            patch.object(gate.proof, "probe_image", return_value={}) as check,
        ):
            with self.assertRaisesRegex(gate.proof.Refused, "contract_mismatch"):
                gate.qualify(forward)
        self.assertEqual(check.call_args_list, [call(forward.target, probe)])

        inverse = replace(gate.parse(inputs(True)), run_id="123")
        with (
            patch.object(gate.proof, "resolve", side_effect=[{"revision": OLD}, {"revision": NEW}]) as resolve,
            patch.object(gate.proof, "probe_image") as check,
        ):
            gate.qualify(inverse)
        self.assertEqual(resolve.call_args_list, [call(inverse.prior), call(inverse.target)])
        check.assert_not_called()

        with patch.object(gate.proof, "resolve", return_value={"revision": OLD}):
            with self.assertRaisesRegex(ValueError, "revision"):
                gate.qualify(inverse)

    def test_batch_provenance_and_role_qualification(self):
        with patch.object(gate.proof, "resolve", return_value={"revision": NEW}):
            with self.assertRaisesRegex(ValueError, "revision"):
                gate.qualify(gate.parse(inputs(True)))
        roll = gate.parse(inputs(False))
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
        self.roll = gate.parse(inputs(False))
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


class Seal(Fixture):
    def setUp(self):
        super().setUp()
        self.roll = gate.parse(inputs(True))
        self.objects = {}
        for name in (writer.worker.TARGET, writer.SEAL):
            obj = fixtures.deployment(name)
            obj["metadata"]["generation"] = 5
            obj["metadata"]["annotations"] = {"deployment.kubernetes.io/revision": "3"}
            obj["spec"]["replicas"] = 1
            obj["status"] = dict(
                observedGeneration=5, replicas=1, updatedReplicas=1, readyReplicas=1, availableReplicas=1
            )
            container = writer.worker.pod_spec(obj)["containers"][0]
            if name == writer.SEAL:
                obj["spec"]["strategy"] = dict(type="RollingUpdate", rollingUpdate=dict(maxSurge=0, maxUnavailable=1))
                container.update(
                    name="seal",
                    command=["python", "scripts/record_seal_worker.py"],
                    readinessProbe={"httpGet": {"path": "/metrics"}},
                )
            else:
                container["image"] = self.roll.target
            self.objects[name] = obj
        self.writes = []
        self.draining = False
        self.bad_digest = False
        self.enterContext(patch.object(writer, "kubectl", self.api))
        self.wait = self.enterContext(patch.object(writer.subprocess, "run"))

    def api(self, action, resource, *args):
        if resource == "hpa":
            return {"items": [fixtures.hpa(name) for name in self.objects]}
        if resource == "pods":
            name = args[1].split("=")[1]
            c = writer.worker.pod_spec(self.objects[name])["containers"][0]
            info = dict(name=c["name"], ready=True, state={"running": {}}, imageID=c["image"])
            if self.bad_digest and name == writer.SEAL and self.writes:
                info["imageID"] = self.roll.prior
            status = dict(phase="Running", conditions=[dict(type="Ready", status="True")], containerStatuses=[info])
            return {"items": [dict(metadata={"deletionTimestamp": self.draining}, status=status)]}
        obj = copy.deepcopy(self.objects[args[0]])
        if action == "get":
            return obj
        self.assertEqual((action, resource, args[0]), ("patch", "deployment", writer.SEAL))
        ops = json.loads(args[args.index("-p") + 1])
        self.assertEqual(
            [op["value"] for op in ops[:3]],
            [obj["metadata"]["uid"], "17", writer.worker.pod_spec(obj)["containers"][0]["image"]],
        )
        updated = writer.worker.expected_spec(obj, ops)
        if "--dry-run=server" not in args:
            self.writes.append(ops)
            annotations = updated["metadata"]["annotations"]
            key = "deployment.kubernetes.io/revision"
            annotations[key] = str(int(annotations[key]) + 1)
            updated["metadata"]["generation"] += 2  # including a concurrent HPA scale
            updated["status"]["observedGeneration"] += 2
            self.objects[writer.SEAL] = updated
        return updated

    def test_seal_follows_drained_batch_and_restores_unhealthy_roll(self):
        writer.seal_roll(self.roll, False)
        self.assertFalse(self.writes)
        self.bad_digest = True
        with self.assertRaisesRegex(ValueError, "digest"):
            writer.seal_roll(self.roll, True)
        self.assertIn("--timeout=1200s", self.wait.call_args.args[0])
        inverse = replace(self.roll, run_id="123")
        writer.seal_roll(inverse, False)
        writer.seal_roll(inverse, True)
        self.assertEqual([ops[-1]["value"] for ops in self.writes], [self.roll.target, self.roll.prior])
        self.assertNotIn("do-not-print-this", gate.receipt_path().read_text())

    def test_inverse_refuses_later_roll_even_at_same_pin(self):
        writer.seal_roll(self.roll, False)
        writer.seal_roll(self.roll, True)
        self.objects[writer.SEAL]["metadata"]["annotations"]["deployment.kubernetes.io/revision"] = "6"
        with self.assertRaisesRegex(ValueError, "receipt"):
            writer.seal_roll(replace(self.roll, run_id="123"), False)
        self.assertEqual(len(self.writes), 1)

    def test_block_draining_or_wrong_batch_and_bad_strategy(self):
        self.draining = True
        with self.assertRaisesRegex(ValueError, "Unready"):
            writer.seal_roll(self.roll, False)
        self.draining = False
        primary = writer.worker.pod_spec(self.objects[writer.worker.TARGET])["containers"][0]
        primary["image"] = self.roll.prior
        with self.assertRaisesRegex(ValueError, "Primary"):
            writer.seal_roll(self.roll, False)
        primary["image"] = self.roll.target
        self.objects[writer.SEAL]["spec"]["strategy"]["rollingUpdate"]["maxSurge"] = 1
        with self.assertRaisesRegex(ValueError, "drain"):
            writer.seal_roll(self.roll, False)
        self.assertFalse(self.writes)


if __name__ == "__main__":
    unittest.main()
