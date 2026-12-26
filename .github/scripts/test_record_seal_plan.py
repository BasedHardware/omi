"""Offline exercise of the plan-only job, including command arguments and API responses."""

import contextlib
import copy
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

import yaml

import record_seal_plan as plan
import test_worker_image_only as fixtures
import worker_image_only as worker

SOURCE = "a" * 40
TREE = "b" * 40
URL = "https://release.invalid/verify"
WORKFLOW = Path(__file__).parents[1] / "workflows/gcp_diarizer.yml"


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.workflow = yaml.safe_load(WORKFLOW.read_text())
        fixture = fixtures.DormantT4Tests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.cluster = fixture.cluster
        for target, container in plan.TARGETS.items():
            if target.startswith("CronJob"):
                obj = fixtures.cronjob(target.split("/")[1])
                obj["metadata"]["generation"] = 4
                obj["spec"]["suspend"] = False
                worker.pod_spec(obj)["containers"][0]["name"] = container
                self.cluster.siblings.append(obj)
        self.objects = {obj["kind"] + "/" + obj["metadata"]["name"]: obj for obj in self.cluster.siblings[1:]}
        self.baseline = {
            "targets": {key: {**{k: obj["metadata"][k] for k in ("uid", "resourceVersion", "generation")},
                              "image": fixtures.OLD} for key, obj in self.objects.items()},
            "inventory_sha256": worker.digest(worker.snapshot(self.cluster)[1]),
        }
        fields = self.workflow[True]["workflow_dispatch"]["inputs"]
        self.inputs = {k: str(v.get("default", "")).lower() for k, v in fields.items()}
        # The reviewed candidate deliberately differs from the primary and the three prior images.
        self.inputs.update(mode=plan.MODE, service=plan.SERVICE, environment="prod", worker_dry_run="true",
                           branch=SOURCE, image_digest=fixtures.THIRD.split("@")[1],
                           worker_live_baseline=json.dumps(self.baseline))
        self.event = Path(self.enterContext(tempfile.TemporaryDirectory())) / "event"
        self.enterContext(patch.dict(os.environ, GITHUB_EVENT_PATH=str(self.event), GITHUB_REF="refs/heads/main",
                                     GITHUB_REPOSITORY="BasedHardware/omi", GITHUB_RUN_ID="20", GITHUB_RUN_ATTEMPT="1",
                                     GITHUB_SHA="d" * 40, WORKER_IMAGE_ONLY_DRY_RUN="1"))
        self.output = self.event.with_name("output")
        os.environ["GITHUB_OUTPUT"] = str(self.output)
        os.environ["CONTROL_BINDING"] = worker.digest([worker.digest(plan.parse(self.inputs)), "writer_lock", "service_lease"])
        self.commands = []
        self.previews = []
        self.scopes = []
        self.change_decision = lambda decision: None
        self.change_result = lambda obj: None
        self.reject = None
        self.enterContext(patch("subprocess.run", side_effect=self.command))
        connection = self.enterContext(patch("http.client.HTTPSConnection")).return_value
        connection.request.side_effect = self.request
        self.response = connection.getresponse.return_value
        self.response.status = 200

    def request(self, verb, path, headers):
        self.assertEqual((verb, path), ("GET", "/verify"))
        scope = json.loads(headers["X-Release-Scope"])
        self.scopes.append(scope)
        data = {"scope": scope}
        for key in ("writer_lock", "service_lease"):
            data[key] = dict(held=True, id=key, expires=int(time.time()) + 900)
        self.change_decision(data)
        self.response.read.return_value = json.dumps(data).encode()

    def command(self, argv, **kwargs):
        self.commands.append(argv)
        if self.reject in argv:
            return subprocess.CompletedProcess(argv, 1, "", "do-not-print-this")
        if argv[0] == "kubectl":
            self.assertEqual(argv[1:3], ["-n", "prod-omi-backend"])
            args = argv[3:-1]
            if args[:2] == ["get", "cronjob"]:
                obj = copy.deepcopy(self.objects["CronJob/" + args[2]])
            else:
                obj = self.cluster(*args)
            if args[0] == "patch":
                self.previews.append(args)
                self.change_result(obj)
            out = json.dumps(obj)
        elif argv[0] == "gh":
            out = json.dumps([{"verificationResult": {"signature": {"certificate": {"runInvocationURI": "run/1"}}}}])
        elif argv[0] == "docker":
            out = json.dumps({"org.opencontainers.image.revision": SOURCE, "omi.release.tree": TREE})
        else:
            self.assertEqual(argv[0], "git")
            out = {"cat-file": "commit", "rev-parse": TREE, "merge-base": ""}[argv[1]]
        return subprocess.CompletedProcess(argv, 0, out, "")

    def invoke(self, ok=False, operation="plan", endpoint=URL):
        self.event.write_text(json.dumps({"inputs": self.inputs}))
        os.environ["RELEASE_CONTROL_URL"] = endpoint
        with patch("sys.argv", ["script", operation]), contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            code = plan.main()
        self.assertEqual(code, 0 if ok else 1, err.getvalue())
        self.assertNotIn("do-not-print-this", out.getvalue() + err.getvalue())
        self.assertEqual(self.cluster.writes, 0)
        if ok and operation == "plan":
            return json.loads(out.getvalue())
        self.assertEqual(out.getvalue(), "")

    def test_pinned_build_and_six_server_previews(self):
        self.invoke(ok=True, operation="check")
        self.assertFalse(self.commands)
        self.assertEqual(self.output.read_text().strip(), "binding=" + os.environ["CONTROL_BINDING"])
        receipt = self.invoke(ok=True)
        self.assertEqual(receipt["standalone_inverse"], "blocked")
        self.assertEqual(receipt["image"], fixtures.THIRD)
        self.assertEqual(len(self.scopes), 9)
        self.assertEqual(len({s["nonce"] for s in self.scopes}), 9)
        self.assertTrue(all(s["plan"] == receipt["plan_sha256"] for s in self.scopes))
        self.assertEqual(self.commands[0][:4], ["gh", "attestation", "verify", "oci://" + fixtures.THIRD])
        self.assertIn("refs/heads/main", self.commands[0])
        self.assertIn("--deny-self-hosted-runners", self.commands[0])
        for guard in plan.GUARDS:
            self.assertIn(["git", "merge-base", "--is-ancestor", guard, SOURCE], self.commands)
        self.assertEqual(len(self.previews), 6)
        for i, target in enumerate(plan.TARGETS):
            kind, name = target.split("/")
            a, b = self.previews[2*i:2*i+2]
            for args in (a, b):
                self.assertEqual(args[:6], ["patch", kind.lower(), name, "--type=json", "--dry-run=server", "-p"])
                self.assertEqual(args[7:], ["-o", "json"])
            forward, combined = json.loads(a[6]), json.loads(b[6])
            self.assertEqual(combined[:-2], forward)
            self.assertEqual([x["op"] for x in forward], ["test"] * 6 + ["replace"])
            self.assertEqual([x["path"] for x in forward[:4]], [
                "/metadata/uid", "/metadata/resourceVersion", "/metadata/generation",
                "/spec/suspend" if kind == "CronJob" else "/spec/replicas"])
            self.assertTrue(forward[-1]["path"].endswith("/containers/0/image"))
            self.assertEqual(forward[-1]["value"], fixtures.THIRD)
            self.assertEqual(combined[-2], dict(forward[-1], op="test"))
            self.assertEqual(combined[-1], dict(forward[-1], value=fixtures.OLD))

    def test_workflow_isolation(self):
        jobs = self.workflow["jobs"]
        job = jobs[plan.MODE]
        self.assertEqual(job["if"], "inputs.mode == 'record-seal-cronjob-plan' && github.ref == 'refs/heads/main'")
        self.assertEqual(job["env"], {"WORKER_IMAGE_ONLY_DRY_RUN": "1"})
        self.assertEqual(job["environment"], "prod")
        self.assertEqual(job["steps"][0]["with"]["ref"], "${{ github.workflow_sha }}")
        self.assertEqual(job["permissions"], {"contents": "read", "attestations": "read", "id-token": "write"})
        for name in ("deploy", "batch-worker-provenance"):
            self.assertIn("inputs.mode != 'record-seal-cronjob-plan' &&", jobs[name]["if"])
        for step in job["steps"]:
            self.assertNotRegex(step.get("run", ""), r"apply|push|deploy|rollout|dispatch|kubectl|helm")
        self.assertEqual(job["steps"][1]["run"], "python3 .github/scripts/record_seal_plan.py check")
        self.assertIn("record_seal_plan.py plan", job["steps"][-1]["run"])

    def test_no_mutation_switch_or_wrong_scope(self):
        for key, value in (("mode", "standard"), ("environment", "development"), ("service", "diarizer"),
                           ("worker_dry_run", "false"), ("preserve_live_worker", "true"), ("break_glass_lock", "true"),
                           ("t4_operation", "apply"), ("depth_operation", "apply"), ("branch", "main"),
                           ("image_digest", "latest"), ("image_digest", fixtures.OLD.split("@")[1]),
                           ("worker_rollback_receipt", "{}"), ("worker_live_baseline", '{"x":1,"x":2}')):
            with self.subTest(key=key), patch.dict(self.inputs, {key: value}):
                self.invoke()
        self.invoke(operation="apply")
        with patch.dict(os.environ, WORKER_IMAGE_ONLY_DRY_RUN="0"):
            self.invoke()
        self.assertFalse(self.commands)

    def test_bad_baseline_and_unauthorized_targets(self):
        for change in ("missing", "extra", "patch", "generation", "image"):
            data = copy.deepcopy(self.baseline)
            targets = data["targets"]
            if change == "missing":
                targets.popitem()
            elif change == "extra":
                targets["Deployment/" + worker.TARGET] = targets[next(iter(targets))]
            else:
                targets[next(iter(targets))][change] = {"patch": [], "generation": True, "image": "foreign:latest"}[change]
            self.inputs["worker_live_baseline"] = json.dumps(data)
            self.invoke()
        self.assertFalse(self.commands)

    def test_missing_stale_or_wrong_controls(self):
        self.invoke(endpoint="")
        self.invoke(endpoint="http://release.invalid/")
        for key in ("writer_lock", "service_lease"):
            for change in (dict(held=False), dict(expires=1), dict(id="")):
                self.change_decision = lambda d: d[key].update(change)
                self.invoke()
            self.change_decision = lambda d: d.pop(key)
            self.invoke()
        self.change_decision = lambda d: d["scope"].update(nonce="old")
        self.invoke()
        self.response.status = 302
        self.invoke()
        self.assertFalse(self.commands)

    def test_control_changed_during_auth(self):
        self.invoke(ok=True, operation="check")
        self.change_decision = lambda d: d["service_lease"].update(id="new")
        self.invoke()
        self.assertFalse(self.commands)

    def test_control_changed_between_previews(self):
        self.change_decision = lambda d: d["writer_lock"].update(id="new") if len(self.scopes) > 2 else None
        self.invoke()
        self.assertEqual(len(self.previews), 1)

    def test_unproven_digest_source_or_guard(self):
        for self.reject in ("gh", "docker", "origin/main", *plan.GUARDS):
            self.invoke()
        self.reject = None
        self.inputs["branch"] = "f" * 40
        os.environ["CONTROL_BINDING"] = worker.digest([worker.digest(plan.parse(self.inputs)), "writer_lock", "service_lease"])
        self.invoke()
        self.assertFalse(self.previews)

    def test_drift_and_t4_dormancy(self):
        t4 = self.cluster.siblings[1]
        cron = self.cluster.siblings[2]
        for obj, values in ((cron["metadata"], {"resourceVersion": "18"}), (cron["metadata"], {"generation": 9}),
                            (cron["metadata"], {"uid": "other"}), (cron["spec"], {"suspend": True}),
                            (worker.pod_spec(cron)["containers"][0], {"name": "wrong"}),
                            (worker.pod_spec(cron)["containers"][0], {"image": fixtures.NEW}),
                            (t4["spec"], {"replicas": 1}), (t4["status"], {"observedGeneration": 1}),
                            (t4["status"], {"terminatingReplicas": 1}),
                            (worker.pod_spec(self.cluster.target)["containers"][0], {"image": fixtures.OLD})):
            with self.subTest(change=values), patch.dict(obj, values):
                self.invoke()
        self.cluster.pods.append({})
        self.invoke()
        self.cluster.pods.clear()
        self.cluster.hpas.append(fixtures.hpa(worker.T4_TARGET))
        self.invoke()
        self.assertFalse(self.previews)

    def test_refusal_and_admission_drift_never_publish_success(self):
        self.reject = "patch"
        self.invoke()
        self.reject = None
        self.cluster.annotate = "dry-run"
        self.invoke()
        self.cluster.annotate = None
        self.previews.clear()
        self.change_result = lambda o: o["spec"].update(schedule="changed") if len(self.previews) == 2 else None
        self.invoke()
        self.assertEqual(len(self.previews), 2)
        self.previews.clear()
        self.change_result = lambda o: self.cluster.pods.append({}) if len(self.previews) == 6 else None
        self.invoke()
        self.assertEqual(len(self.previews), 6)


if __name__ == "__main__":
    unittest.main()
