"""Offline API fixtures for the batch env-only rehearsal."""

import contextlib
import copy
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import test_worker_image_only as fixtures
import worker_env_fixture_inverse as inverse
import worker_env_only as worker


class Cluster:
    def __init__(self):
        self.objects = {target: fixtures.hpa(target.split("/")[1]) for target in worker.HPAS}
        self.patch_calls = []
        for target, (_, kind, container_name) in worker.TARGETS.items():
            name = target.split("/")[1]
            obj = fixtures.deployment(name) if kind == "Deployment" else fixtures.cronjob(name)
            worker.pod_spec(obj)["containers"][0]["name"] = container_name
            self.objects[target] = obj
        self.denied = set()
        self.mutate = set()
        self.canaries = []

    def execute(self, args):
        if tuple(args) == worker.PB_LIST:
            return {"items": copy.deepcopy(self.canaries)}
        method, target = args[:2]
        obj = copy.deepcopy(self.objects[target])
        if method == "get":
            return obj
        self.patch_calls.append(target)
        if method != "patch" or args[2:5] != ["--type=json", "--dry-run=server", "--patch-file"]:
            raise AssertionError(args)
        if target in self.denied:
            raise ValueError("forbidden")
        for op in json.loads(Path(args[5]).read_text()):
            *parents, field = op["path"].split("/")[1:]
            parent = obj
            for key in parents:
                parent = parent[int(key)] if isinstance(parent, list) else parent[key]
            if op["op"] == "test":
                if parent[field] != op["value"]:
                    raise ValueError("CAS failed")
            elif op["op"] == "add" and field == "-":
                parent.append(op["value"])
            elif op["op"] == "remove":
                del parent[int(field)]
            else:
                raise AssertionError(op["op"])
        if target in self.mutate:
            worker.pod_spec(obj)["serviceAccountName"] = "unexpected"
        return obj


class RehearsalTest(unittest.TestCase):
    def setUp(self):
        self.cluster = Cluster()
        mock = patch.object(worker, "execute", side_effect=self.cluster.execute)
        mock.start()
        self.addCleanup(mock.stop)
        self.baseline, _ = worker.snapshot()

    def rehearsal(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            result = worker.rehearse(self.baseline)
        raw = out.getvalue()
        self.assertNotIn("do-not-print-this", raw)
        return result, json.loads(raw)

    def test_forward_and_round_trip_patches_leave_live_objects_unchanged(self):
        original = copy.deepcopy(self.cluster.objects)
        result, receipt = self.rehearsal()
        self.assertEqual(result, 0)
        self.assertEqual(self.cluster.patch_calls, [target for target in worker.TARGETS for _ in range(2)])
        self.assertEqual(self.cluster.objects, original)
        for target, evidence in receipt["workloads"].items():
            self.assertTrue(evidence["forward"]["admitted"])
            self.assertEqual(evidence["round_trip"]["spec_sha256"], worker.digest(original[target]["spec"]))
            self.assertNotEqual(evidence["forward"]["spec_sha256"], evidence["round_trip"]["spec_sha256"])

    def test_denials_and_unrelated_admission_changes_fail_closed(self):
        self.cluster.denied = {"deployments.apps/prod-omi-batch-pipeline-worker-t4"}
        self.cluster.mutate = {"deployments.apps/prod-omi-batch-pipeline-worker"}
        result, receipt = self.rehearsal()
        self.assertEqual(result, 1)
        for direction in ("forward", "round_trip"):
            self.assertEqual(receipt["workloads"][next(iter(self.cluster.denied))][direction]["reason"], "forbidden")
            self.assertFalse(receipt["workloads"][next(iter(self.cluster.mutate))][direction]["admitted"])

    def test_image_and_uid_drift_abort_before_patch(self):
        target = "deployments.apps/prod-omi-batch-pipeline-worker-t4"
        workload = self.cluster.objects[target]
        original = copy.deepcopy(workload)
        worker.pod_spec(workload)["containers"][0]["image"] = fixtures.THIRD
        with self.assertRaisesRegex(ValueError, "baseline differs"):
            self.rehearsal()
        self.cluster.objects[target] = original
        original["metadata"]["uid"] = "new-uid"
        with self.assertRaisesRegex(ValueError, "baseline differs"):
            self.rehearsal()
        self.assertFalse(self.cluster.patch_calls)

    def test_hpa_scale_is_allowed_but_bounds_drift_is_rejected(self):
        self.cluster.objects["deployments.apps/prod-omi-batch-pipeline-worker"]["spec"]["replicas"] = 10
        self.assertEqual(self.rehearsal()[0], 0)
        self.cluster.objects[worker.HPAS[0]]["spec"]["maxReplicas"] += 1
        self.cluster.patch_calls.clear()
        with self.assertRaisesRegex(ValueError, "baseline differs"):
            self.rehearsal()
        self.assertFalse(self.cluster.patch_calls)

    def test_active_phrase_boost_canary_refuses_before_any_patch(self):
        # SCA-9157: Helm copies the primary's live env onto <target>-pb; this rehearsal never covers it.
        canary = fixtures.deployment(fixtures.worker.PB_TARGET)
        canary["spec"]["replicas"] = 1
        self.cluster.canaries = [canary]
        with self.assertRaisesRegex(ValueError, "active phrase-boost canary"):
            self.rehearsal()
        self.assertFalse(self.cluster.patch_calls)
        canary["spec"]["replicas"] = 0
        self.assertEqual(self.rehearsal()[0], 0)

    def test_extra_target_is_rejected_at_api_boundary(self):
        with self.assertRaisesRegex(ValueError, "unexpected patch target"):
            worker.preview("deployments.apps/unrelated", [])
        self.assertFalse(self.cluster.patch_calls)


class FixtureInverseTest(unittest.TestCase):
    def setUp(self):
        self.cluster = Cluster()
        namespace_uid = "11111111-1111-1111-1111-111111111111"
        self.cluster.objects = {
            inverse.NAMESPACE_TARGET: {
                "metadata": {"name": inverse.NAMESPACE, "uid": namespace_uid},
                "status": {"phase": "Active"},
            },
            inverse.QUOTA_TARGET: {
                "metadata": {"name": inverse.QUOTA_TARGET.split("/")[1], "namespace": inverse.NAMESPACE,
                             "uid": "quota-uid"},
                "spec": {"hard": inverse.QUOTA},
                "status": {"hard": inverse.QUOTA, "used": inverse.QUOTA},
            },
        }
        self.baseline = {"namespace_uid": namespace_uid, "policy_receipt": "https://example.test/approved",
                         "workloads": {}}
        for index, (target, (_, kind, container_name, _)) in enumerate(inverse.TARGETS.items(), 2):
            name = target.split("/")[1]
            obj = fixtures.deployment(name) if kind == "Deployment" else fixtures.cronjob(name)
            obj["metadata"].update(namespace=inverse.NAMESPACE, uid=f"{namespace_uid[:-1]}{index}")
            obj["spec"].update({"replicas": 0} if kind == "Deployment" else {"suspend": True})
            pod = worker.pod_spec(obj)
            pod["automountServiceAccountToken"] = False
            pod["containers"][0].update(name=container_name, env=copy.deepcopy(inverse.SEEDED_ENV))
            self.cluster.objects[target] = obj
            self.baseline["workloads"][target] = {"uid": obj["metadata"]["uid"],
                                                  "seeded_spec_sha256": worker.digest(obj["spec"])}
        runner = patch.object(inverse.subprocess, "run", side_effect=self.run_kubectl)
        self.kubectl_mock = runner.start()
        self.addCleanup(runner.stop)

    def run_kubectl(self, command, **kwargs):
        self.assertEqual(command[:len(inverse.KUBECTL)], inverse.KUBECTL)
        args = command[len(inverse.KUBECTL):]
        if args[0] == "patch" and args[1] in self.cluster.denied:
            return subprocess.CompletedProcess(command, 1, "", "Error from server (Forbidden): private input")
        return subprocess.CompletedProcess(command, 0, json.dumps(self.cluster.execute(args)), "")

    def rehearsal(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = inverse.rehearse(self.baseline)
        self.assertNotIn("private input", output.getvalue())
        return result, json.loads(output.getvalue())

    def test_both_inverses_are_dry_runs_and_seeds_are_rechecked(self):
        original = copy.deepcopy(self.cluster.objects)
        code, receipt = self.rehearsal()
        self.assertEqual(code, 0)
        self.assertEqual(self.cluster.patch_calls, list(inverse.TARGETS))
        self.assertEqual(self.cluster.objects, original)
        self.assertTrue(receipt["isolation_rechecked"])
        for target, result in receipt["workloads"].items():
            worker.pod_spec(original[target])["containers"][0]["env"] = inverse.RESTORED_ENV
            self.assertEqual(result["restored_spec_sha256"], worker.digest(original[target]["spec"]))
            self.assertTrue(result["seeded_spec_rechecked"])

    def test_drift_in_either_seed_prevents_both_patches(self):
        cronjob = list(inverse.TARGETS)[1]
        self.cluster.objects[cronjob]["spec"]["suspend"] = False
        with self.assertRaisesRegex(ValueError, "differs from approved"):
            self.rehearsal()
        self.assertFalse(self.cluster.patch_calls)

    def test_denial_and_unrelated_admission_change_fail_closed(self):
        deployment, cronjob = inverse.TARGETS
        self.cluster.denied = {cronjob}
        self.cluster.mutate = {deployment}
        code, receipt = self.rehearsal()
        self.assertEqual(code, 1)
        self.assertIn(f"patch {cronjob}: forbidden", receipt["workloads"][cronjob]["reason"])
        self.assertIn("outside the inverse patch", receipt["workloads"][deployment]["reason"])

    def test_rejects_missing_quota_and_nonfixture_calls(self):
        self.cluster.objects[inverse.QUOTA_TARGET]["status"] = {"hard": {}}
        with self.assertRaisesRegex(ValueError, "quotas are not active"):
            self.rehearsal()
        self.kubectl_mock.reset_mock()
        for verb, target, path in (
            ("get", "secrets/name", None),
            ("patch", next(iter(worker.TARGETS)), "patch.json"),
            ("patch", next(iter(inverse.TARGETS)), None),
            ("delete", next(iter(inverse.TARGETS)), None),
        ):
            with self.assertRaisesRegex(ValueError, "only named fixture reads"):
                inverse.request(verb, target, path)
        self.kubectl_mock.assert_not_called()


class WorkflowGuardTest(unittest.TestCase):
    def test_process_boundary_rejects_live_and_off_scope_operations(self):
        target = next(iter(worker.TARGETS))
        with patch.object(worker.subprocess, "run") as run:
            for args in (
                ["patch", target, "--type=json", "--patch-file", "fixture", "-o", "json"],
                ["patch", target, "--type=json", "--dry-run=client", "--patch-file", "fixture", "-o", "json"],
                ["get", "secrets", "-o", "json"],
            ):
                with self.assertRaisesRegex(ValueError, "only named reads"):
                    worker.execute(args)
            run.assert_not_called()

    def test_env_mode_dispatch_gate(self):
        fixtures.WorkflowTests.setUpClass()
        workflow = fixtures.WorkflowTests.workflow
        job = workflow["jobs"]["worker-env-rehearsal"]
        self.assertEqual(job["environment"], "prod")
        gate = job["steps"][0]["run"]
        valid = {
            "GITHUB_REF": "refs/heads/main", "SOURCE_REF": "main", "DEPLOY_ENVIRONMENT": "prod",
            "SERVICE": "batch-pipeline-worker", "BASELINE": "{}", "DEPTH_OPERATION": "plan",
            "IMAGE_INPUTS": "", "DEPTH_INPUTS": "", "PRESERVE_LIVE": "false",
            "IMAGE_DRY_RUN": "false", "BREAK_GLASS_LOCK": "false",
        }
        self.assertEqual(subprocess.run(["bash", "-c", gate], env=valid, capture_output=True).returncode, 0)
        for key, value in (
            ("GITHUB_REF", "refs/heads/topic"), ("SOURCE_REF", "topic"), ("DEPLOY_ENVIRONMENT", "development"),
            ("SERVICE", "diarizer"), ("BASELINE", ""), ("IMAGE_INPUTS", "digest"), ("DEPTH_INPUTS", "3"),
            ("DEPTH_OPERATION", "apply"), ("PRESERVE_LIVE", "true"), ("IMAGE_DRY_RUN", "true"),
            ("BREAK_GLASS_LOCK", "true"),
        ):
            with self.subTest(key=key):
                result = subprocess.run(["bash", "-c", gate], env=dict(valid, **{key: value}), capture_output=True)
                self.assertNotEqual(result.returncode, 0)

    def test_receipt_step_closes_summary_and_preserves_failure_status(self):
        fixtures.WorkflowTests.setUpClass()
        steps = fixtures.WorkflowTests.workflow["jobs"]["worker-env-rehearsal"]["steps"]
        for step in steps[-2:]:
            with self.subTest(step=step["name"]):
                self.check_receipt(step["run"])

    def check_receipt(self, script):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runner = root / "python3"
            runner.write_text('#!/bin/sh\nprintf \'%s\\n\' \'{"receipt":true}\'\nexit "$REHEARSAL_STATUS"\n')
            runner.chmod(0o700)
            for expected in (0, 1):
                summary = root / f"summary-{expected}.md"
                env = dict(
                    os.environ, PATH=f"{directory}:{os.environ['PATH']}", BASELINE="{}",
                    RUNNER_TEMP=directory, GITHUB_STEP_SUMMARY=str(summary), GITHUB_WORKFLOW_SHA="sha",
                    GITHUB_RUN_ID="1", GITHUB_RUN_ATTEMPT="1", REHEARSAL_STATUS=str(expected),
                )
                result = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertEqual(result.stderr, "")
                self.assertTrue(summary.read_text().endswith('```json\n{"receipt":true}\n```\n'))


if __name__ == "__main__":
    unittest.main()
