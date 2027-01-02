#!/usr/bin/env python3
"""Mutation tests for the rollback-first Cloud Run-only production boundary."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
from itertools import takewhile
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
import re
import tempfile
import textwrap
import time
import unittest
from unittest.mock import MagicMock, patch

import yaml

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / ".github" / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / ".github" / "scripts"))
from workflow_composite_contract import backend_deploy_contract_text
import app_icon_containment_probe as icon_probe

ICON_SOURCE = "a" * 40
ICON_REVISION = "backend-aaaaaaa-123-1"
ICON_INCUMBENT = "backend-bbbbbbb-123-1"
ICON_TAG = "icon-" + hashlib.sha256(ICON_REVISION.encode()).hexdigest()[:24]
BACKEND_HOST = "backend-prod-uc.a.run.app"
ICON_HOST = f"{ICON_TAG}---{BACKEND_HOST}"


def icon_candidate_documents():
    revision = {
        "metadata": {"name": ICON_REVISION, "labels": {"serving.knative.dev/service": "backend"}},
        "spec": {"containers": [{"env": [{"name": "OMI_BACKEND_RELEASE_SHA", "value": ICON_SOURCE}]}]},
        "status": {"conditions": [{"type": "Ready", "status": "True"}]},
    }
    traffic = [
        {"revisionName": ICON_INCUMBENT, "percent": 100},
        {"revisionName": ICON_REVISION, "tag": ICON_TAG},
    ]
    service = {
        "metadata": {"name": "backend", "generation": 5, "resourceVersion": "101"},
        "spec": {"traffic": traffic},
        "status": {"observedGeneration": 5, "url": f"https://{BACKEND_HOST}", "traffic": copy.deepcopy(traffic)},
    }
    service["status"]["traffic"][1]["url"] = f"https://{ICON_HOST}"
    return revision, service


UPDATES_SOURCE = (ROOT / "backend/routers/updates.py").read_text(encoding="utf-8")

MODULE_PATH = ROOT / ".github/scripts/check-gcp-backend-production-boundary.py"
SPEC = importlib.util.spec_from_file_location("check_gcp_backend_production_boundary", MODULE_PATH)
assert SPEC and SPEC.loader
CHECKER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CHECKER)


class WorkerdSummaryCohortTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        workflow = yaml.load((ROOT / CHECKER.WORKFLOW).read_text(), Loader=yaml.BaseLoader)
        self.job = workflow["jobs"]["workerd-summary-cohort"]
        self.inputs = {k: v.get("default", "") for k, v in workflow["on"]["workflow_dispatch"]["inputs"].items()}
        self.inputs.update(environment="prod", requested_by="Release", mode="workerd-summary-cohort",
                           release_version="2026-01-01T00:00:00Z", workerd_digest="sha256:" + "a" * 64)
        db = {"name": "prod-omi-workerd-runtime", "key": "DATABASE_URL"}
        self.db = {"name": "DATABASE_URL", "valueFrom": {"secretKeyRef": db}}
        self.container = {
            "name": "workerd", "image": "gcr.io/based-hardware/workerd@" + self.inputs["workerd_digest"],
            "env": [self.db, {"name": "OTHER", "value": "private"}], "ports": [{}],
            "readinessProbe": {}, "lifecycle": {}, "volumeMounts": [{}],
        }
        self.pod = {"serviceAccountName": "prod-omi-workerd", "automountServiceAccountToken": False,
                    "containers": [self.container], "volumes": [{"name": "summary-cohort", "downwardAPI": {}}]}
        self.status = {"observedGeneration": 1, "updatedReplicas": 2, "replicas": 2, "readyReplicas": 2}
        self.row = dict(cutoff="2026-01-01T00:18:01.45Z", kind="external_upload", revision="a" * 40,
                        eligible=1, on_time=1, late=0, pending=0, terminal=0, unobserved=0,
                        committed_attempts=1, committed_retries=0, delivery_seconds_p50_p90=[2, 2],
                        deletion_check_passed=True)

    def execute(self, *, attempt="1", logs=None, wait="0"):
        deployment = {"metadata": {"generation": 1}, "status": self.status,
                      "spec": {"replicas": 2, "template": {"spec": self.pod}}}
        (self.root / "event").write_text(json.dumps({"inputs": self.inputs}))
        (self.root / "summary").write_text("")
        (self.root / "calls").write_text("")
        env = dict(PATH=os.environ["PATH"], GITHUB_EVENT_PATH="event", GITHUB_STEP_SUMMARY="summary",
                   START=self.inputs["release_version"], DIGEST=self.inputs["workerd_digest"],
                   GITHUB_RUN_ATTEMPT=attempt, DEPLOYMENT=json.dumps(deployment), WAIT=wait,
                   LOGS=json.dumps([self.row]) if logs is None else logs)
        stub = """
        kubectl() {
            [[ "$1 $2" == '-n prod-omi-backend' ]] || return 1
            shift 2
            case "$*" in
              'get deployment/prod-omi-workerd -o json') echo get >> calls; echo "$DEPLOYMENT";;
              'create -f -') cat > job; test -s job || return 1; echo create >> calls;;
              'wait --for=condition=complete job/workerd-cohort-1767225600 --timeout=130s') echo wait >> calls; return "$WAIT";;
              'logs job/workerd-cohort-1767225600 -c workerd') echo logs >> calls; echo "$LOGS";;
              *) echo unexpected >> calls; return 1;;
            esac
        }
        """
        runs = [s["run"] for s in self.job["steps"] if "run" in s]
        result = subprocess.run(["bash", "-ec", stub + "\n".join(runs)], cwd=self.root, env=env,
                                capture_output=True, text=True, timeout=5)
        self.summary = (self.root / "summary").read_text()
        self.calls = (self.root / "calls").read_text().split()
        self.assertNotIn("private", self.summary + result.stdout + result.stderr)
        if result.returncode:
            self.assertEqual(self.summary, "")
        return result.returncode

    def test_prod_only_original_attempt(self):
        self.assertEqual(self.job["environment"], "prod")
        self.assertEqual(self.job["if"].split(" && "), [
            "github.event_name == 'workflow_dispatch'", "github.repository == 'BasedHardware/omi'",
            "github.ref == 'refs/heads/main'", "inputs.mode == 'workerd-summary-cohort'",
            "inputs.environment == 'prod'", "!inputs.break_glass_lock", "!inputs.skip_eligibility_proof"])
        self.assertEqual(self.job["env"], {"START": "${{ inputs.release_version }}", "DIGEST": "${{ inputs.workerd_digest }}"})
        self.assertEqual([s.get("uses") for s in self.job["steps"]],
                         [None, "google-github-actions/auth@9f7340860df7cdfaba9f643d21e26ff0024a5e77", "google-github-actions/get-gke-credentials@3da1e46a907576cefaa90c484278bb5b259dd395", None])
        self.assertEqual(self.job["steps"][2]["with"]["project_id"], "${{ vars.GCP_PROJECT_ID }}")
        self.assertNotEqual(self.execute(attempt="2"), 0)
        self.assertFalse(self.calls)
        for change in (dict(environment="development"), dict(break_glass_lock="true"), dict(service_images="override"),
                       dict(release_version="2999-01-01T00:00:00Z"), dict(release_version="bad; echo private"),
                       dict(release_version="2026-02-30T00:00:00Z"), dict(workerd_digest="latest")):
            with self.subTest(change=change), patch.dict(self.inputs, change):
                self.assertNotEqual(self.execute(), 0)
                self.assertFalse(self.calls)

    def test_one_runtime_job_and_only_validated_aggregates(self):
        self.assertEqual(self.execute(), 0)
        self.assertEqual(self.calls, ["get", "create", "wait", "logs"])
        self.assertEqual(json.loads(self.summary), [self.row])
        job = json.loads((self.root / "job").read_text())
        self.assertEqual(job["metadata"], {"name": "workerd-cohort-1767225600"})
        self.assertEqual(job["spec"]["backoffLimit"], 0)
        self.assertEqual(job["spec"]["activeDeadlineSeconds"], 120)
        self.assertEqual(job["spec"]["template"], {"spec": {
            "restartPolicy": "Never", "serviceAccountName": "prod-omi-workerd", "automountServiceAccountToken": False,
            "containers": [{"name": "workerd", "image": self.container["image"], "env": [self.db],
                            "args": ["summary-cohort", self.inputs["release_version"]]}]}})
        with patch.dict(self.pod, {"automountServiceAccountToken": True}):
            self.assertEqual(self.execute(), 0)
            sealed_job = json.loads((self.root / "job").read_text())
            self.assertIs(sealed_job["spec"]["template"]["spec"]["automountServiceAccountToken"], False)
        for logs in ("[]", "private", json.dumps([dict(self.row, uid="private")]),
                     json.dumps([dict(self.row, revision="private")]), json.dumps([self.row]) * 2):
            self.assertNotEqual(self.execute(logs=logs), 0)
        self.assertNotEqual(self.execute(wait="1"), 0)
        self.assertEqual(self.calls, ["get", "create", "wait"])

    def test_requires_deletion_check_on_every_row(self):
        legacy = self.row.copy()
        del legacy["deletion_check_passed"]
        for rows in ([legacy], [self.row, legacy]):
            self.assertNotEqual(self.execute(logs=json.dumps(rows)), 0)
        for marker in (False, None, 1, "true"):
            with self.subTest(marker=marker):
                rows = [self.row, dict(self.row, deletion_check_passed=marker)]
                self.assertNotEqual(self.execute(logs=json.dumps(rows)), 0)

    @unittest.skipUnless(shutil.which("helm"), "requires Helm for the real Deployment template")
    def test_serving_chart_requires_enabled_measurement(self):
        chart = ROOT / "backend-go/deploy/workerd"
        intake = dict(enabled=True, loadBalancerIP="172.16.160.90", tlsSecret="fixture-tls", edgeSecret="fixture-edge",
                      bucket="based-hardware-batch-pipeline-staging", namespace="batch_pipeline_prod",
                      computeAudience="https://fixture.example", computeSubject="123456", privacySubject="654321",
                      summaryQueue="projects/based-hardware/locations/us-central1/queues/enrichment",
                      summaryHandler="https://fixture.example/summary",
                      summaryInvoker="fixture@based-hardware.iam.gserviceaccount.com")
        for values, allowed in ((intake, True), (dict(intake, summaryCohort=False), False), ({}, False)):
            with self.subTest(intake=bool(values), allowed=allowed):
                rendered = subprocess.run(
                    ["helm", "template", "prod-omi-workerd", str(chart), "--namespace", "prod-omi-backend",
                     "-f", str(chart / "values-prod.yaml"), "-f", "-", "--show-only", "templates/deployment.yaml"],
                    input=json.dumps({"image": {"digest": self.inputs["workerd_digest"]}, "intake": values}),
                    text=True, capture_output=True, check=True, timeout=5)
                self.pod = yaml.safe_load(rendered.stdout)["spec"]["template"]["spec"]
                self.assertEqual(self.execute() == 0, allowed)
                self.assertEqual(self.calls, ["get", "create", "wait", "logs"] if allowed else ["get"])

    def test_refuse_unready_or_unexpected_runtime(self):
        for target, change in (
            (self.status, dict(updatedReplicas=1)), (self.container, dict(image="different")),
            (self.container, dict(command=["other"])), (self.container, dict(env=[])),
            (self.pod, dict(serviceAccountName="migrator")), (self.pod, dict(automountServiceAccountToken="true")), (self.pod, dict(volumes=[])),
            (self.pod, dict(containers=[self.container, {}])), (self.pod, dict(initContainers=[{}])),
        ):
            with self.subTest(change=change), patch.dict(target, change):
                self.assertNotEqual(self.execute(), 0)
                self.assertEqual(self.calls, ["get"])


class GcpBackendProductionBoundaryTests(unittest.TestCase):
    def test_app_icon_probe_sends_one_request_and_only_accepts_typed_424(self) -> None:
        cases = (
            (424, b'{"detail":{"code":"icon_generation_disabled"}}', "icon_generation_disabled"),
            (424, b'{"detail":{"code":"untrusted detail"}}', "unexpected_response"),
            (424, b'["unexpected JSON shape"]', "unexpected_response"),
            (424, b"x" * 4097, "unexpected_response"),
            (307, b"redirect", "unexpected_status"),
            (200, b"image response", "unexpected_status"),
            (500, b"upstream body", "unexpected_status"),
        )
        with tempfile.TemporaryDirectory() as directory:
            token_file = Path(directory) / "token"
            token_file.write_text("test-token", encoding="ascii")
            for status, body, outcome in cases:
                with self.subTest(status=status, outcome=outcome):
                    with patch("app_icon_containment_probe.http.client.HTTPSConnection") as https:
                        connection = https.return_value
                        response = MagicMock(status=status)
                        response.read.return_value = body
                        connection.getresponse.return_value.__enter__.return_value = response

                        self.assertEqual(icon_probe.probe(token_file, ICON_HOST), (status, outcome))
                        https.assert_called_once_with(ICON_HOST, timeout=15)
                        connection.request.assert_called_once()
                        self.assertEqual(connection.request.call_args.args, ("POST", "/v1/app/generate-icon"))
                        self.assertEqual(
                            connection.request.call_args.kwargs["headers"]["Authorization"], "Bearer test-token"
                        )
                        connection.close.assert_called_once()
                        if status != 424:
                            response.read.assert_not_called()

    def test_app_icon_probe_does_not_retry_transport_failure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            token_file = Path(directory) / "token"
            token_file.write_text("test-token", encoding="ascii")
            with patch("app_icon_containment_probe.http.client.HTTPSConnection") as https:
                connection = https.return_value
                connection.getresponse.side_effect = TimeoutError("untrusted transport detail")

                self.assertEqual(icon_probe.probe(token_file, ICON_HOST), (None, "response_unavailable"))
                connection.request.assert_called_once()
                connection.getresponse.assert_called_once()
                connection.close.assert_called_once()

    def test_app_icon_probe_requires_admitted_revision_and_converged_tag_before_sending(self) -> None:
        for case in ("source", "service", "missing_tag", "wrong_target", "shared_url", "foreign_url",
                     "unknown_generation", "public_traffic", "desired_tag", "duplicate_tag", "latest_target"):
            with self.subTest(case=case):
                revision, service = icon_candidate_documents()
                target = service["status"]["traffic"][1]
                if case == "source":
                    revision["spec"]["containers"][0]["env"][0]["value"] = "b" * 40
                elif case == "service":
                    revision["metadata"]["labels"]["serving.knative.dev/service"] = "backend-integration"
                elif case == "missing_tag":
                    service["status"]["traffic"].pop()
                elif case == "wrong_target":
                    target["revisionName"] = ICON_INCUMBENT
                elif case == "shared_url":
                    target["url"] = f"https://{BACKEND_HOST}"
                elif case == "foreign_url":
                    target["url"] = f"https://{ICON_HOST}@example.invalid"
                elif case == "unknown_generation":
                    service["status"].pop("observedGeneration")
                elif case == "public_traffic":
                    service["status"]["traffic"][0]["percent"] = 90
                    target["percent"] = 10
                elif case == "desired_tag":
                    service["spec"]["traffic"][1]["revisionName"] = ICON_INCUMBENT
                elif case == "duplicate_tag":
                    service["status"]["traffic"].append(copy.deepcopy(target))
                elif case == "latest_target":
                    target["latestRevision"] = True

                with (
                    patch.object(icon_probe, "describe", side_effect=[revision, service]),
                    patch.object(icon_probe.subprocess, "run") as mint,
                    patch.object(icon_probe, "probe") as request,
                ):
                    self.assertEqual(
                        icon_probe.run_probe(Path("token"), ICON_REVISION, ICON_SOURCE),
                        (None, "candidate_identity_unverified"),
                    )
                    mint.assert_not_called()
                    request.assert_not_called()

    def test_app_icon_probe_credits_typed_424_only_with_unchanged_candidate_binding(self) -> None:
        for case in ("stable", "missing", "retargeted", "resource_version_changed"):
            with self.subTest(case=case):
                revision, service = icon_candidate_documents()
                operator_readback = copy.deepcopy(service)
                if case == "missing":
                    operator_readback["status"]["traffic"].pop()
                elif case == "retargeted":
                    operator_readback["status"]["traffic"][1]["revisionName"] = ICON_INCUMBENT
                elif case == "resource_version_changed":
                    operator_readback["metadata"]["resourceVersion"] = "102"

                token = Path("token")
                with (
                    patch.object(icon_probe, "describe", side_effect=[revision, service, operator_readback]) as read,
                    patch.object(icon_probe.subprocess, "run") as mint,
                    patch.object(icon_probe, "probe", return_value=(424, "icon_generation_disabled")) as request,
                ):
                    outcome = "icon_generation_disabled" if case == "stable" else "candidate_identity_unverified"
                    self.assertEqual(icon_probe.run_probe(token, ICON_REVISION, ICON_SOURCE), (424, outcome))
                    self.assertEqual([call.args[:2] for call in read.call_args_list], [
                        ("revisions", ICON_REVISION), ("services", "backend"), ("services", "backend"),
                    ])
                    mint.assert_called_once()
                    self.assertEqual(mint.call_args.args[0][-6:], [
                        "--secret-project", "based-hardware", "--firebase-project", "based-hardware",
                        "--token-output", str(token),
                    ])
                    request.assert_called_once_with(token, ICON_HOST)

    def test_app_icon_probe_refuses_unbound_dispatch(self) -> None:
        with patch.object(icon_probe, "describe") as read:
            self.assertEqual(
                icon_probe.run_probe(Path("token"), "", ICON_SOURCE), (None, "candidate_input_invalid")
            )
            self.assertEqual(
                icon_probe.run_probe(Path("token"), ICON_REVISION, ""), (None, "candidate_input_invalid")
            )
            read.assert_not_called()

    def test_all_service_production_smoke_requires_completed_http_401(self) -> None:
        composite = (ROOT / CHECKER.DEPLOY_BACKEND_STACK_ACTION).read_text(encoding="utf-8")
        smoke = composite.split(f"- name: {CHECKER.PROD_SMOKE}\n", 1)[1].split("\n    - name: ", 1)[0]
        script = textwrap.dedent(smoke.split("\n      run: |\n", 1)[1])
        cases = {
            "unauthorized": ("401", 0, 0, ["POST"]),
            "timeout_after_headers": ("401", 28, 28, []),
            "unexpected_response": ("403", 0, 1, []),
        }
        for scenario, (http_status, curl_exit, smoke_exit, expected_calls) in cases.items():
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                curl = root / "curl"
                curl.write_text(
                    '#!/bin/sh\ncase " $* " in *" --connect-timeout 5 --max-time 10 "*) ;; *) exit 2 ;; esac\n'
                    'printf "%s" "$FIXTURE_HTTP_STATUS"\nexit "$FIXTURE_CURL_EXIT"\n',
                    encoding="utf-8",
                )
                curl.chmod(0o700)
                (root / "firebase_release_probe_token.py").write_text(
                    "import sys\nfrom pathlib import Path\nPath(sys.argv[-1]).touch()\n",
                    encoding="utf-8",
                )
                (root / "transcription_capability_probe.py").write_text(
                    textwrap.dedent("""\
                        import os
                        from pathlib import Path
                        import sys

                        root = Path(os.environ["RUNNER_TEMP"])
                        token_file = root / "firebase-production-serving-token"
                        assert token_file.exists()
                        assert sys.argv[1:] == [
                            "--candidate-api-url", "https://api.omi.me",
                            "--bearer-token-file", str(token_file), "--json-only",
                        ]
                        with (root / "calls").open("a") as stream:
                            stream.write("POST\\n")
                        """),
                    encoding="utf-8",
                )
                env = {
                    **os.environ,
                    "PATH": f"{root}:{os.environ['PATH']}",
                    "RUNNER_TEMP": directory,
                    "DEPLOY_CONTROL_SCRIPTS": directory,
                    "PROBE_SECRET_PROJECT": "fixture",
                    "FIREBASE_AUTH_PROJECT_ID": "fixture",
                    "SMOKE_CLOUD_RUN_SERVICE": "all",
                    "FIXTURE_HTTP_STATUS": http_status,
                    "FIXTURE_CURL_EXIT": str(curl_exit),
                }
                result = subprocess.run(["bash", "-c", script], env=env, text=True, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, smoke_exit, result.stderr)
                calls = root / "calls"
                self.assertEqual(calls.read_text().splitlines() if calls.exists() else [], expected_calls)
                self.assertFalse((root / "firebase-production-serving-token").exists())

        rollback = composite.split("    - name: Restore Cloud Run traffic snapshot after failed promotion")[-1]
        rollback_condition = rollback.split("\n      shell:", 1)[0]
        self.assertIn("inputs.deploy_profile == 'manual' && (failure() || cancelled())", rollback_condition)
        self.assertIn(CHECKER.ROLLBACK_CONDITION, rollback_condition)

    def test_selected_production_smoke_retries_only_before_an_http_response(self) -> None:
        composite = (ROOT / CHECKER.DEPLOY_BACKEND_STACK_ACTION).read_text(encoding="utf-8")
        smoke = composite.split(f"- name: {CHECKER.PROD_SMOKE}\n", 1)[1].split("\n    - name: ", 1)[0]
        self.assertIn(
            "SMOKE_DEADLINE_SECONDS: ${{ inputs.cloud_run_service == 'backend' && "
            "inputs.selected_split_binding != '' && '30' || '65' }}",
            smoke,
        )
        run_block = smoke.split("\n      run: |\n", 1)[1]
        # Stop at the end of the YAML block, before any step-level comments.
        run_lines = takewhile(lambda line: not line.strip() or line.startswith("        "), run_block.splitlines(True))
        script = textwrap.dedent("".join(run_lines))
        cases = {
            "pass": (0, 1),
            "transport_then_pass": (0, 2),
            "persistent_transport": (1, 2),
            "hard_failure": (1, 1),
            "body_timeout": (1, 1),
            "reservation_rejected": (1, 0),
            "deadline": (1, 0),
            "cancel_during_delay": (143, 1),
        }
        for scenario, (exit_code, attempts) in cases.items():
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                curl = root / "curl"
                curl.write_text(
                    '#!/bin/sh\ncase " $* " in *" --connect-timeout 5 --max-time 10 "*) ;; *) exit 2 ;; esac\n'
                    'if [ "$SCENARIO" = reservation_rejected ]; then printf 403; else printf 401; fi\n',
                    encoding="utf-8",
                )
                curl.chmod(0o700)
                (root / "firebase_release_probe_token.py").write_text(
                    "import sys\nfrom pathlib import Path\nPath(sys.argv[-1]).touch()\n",
                    encoding="utf-8",
                )
                (root / "transcription_capability_probe.py").write_text(
                    textwrap.dedent("""\
                        import os
                        import json
                        from pathlib import Path
                        import sys
                        import time

                        scenario = os.environ["SCENARIO"]
                        assert sys.argv[-4:] == ["--timeout-seconds", "30", "--no-redirects", "--json-only"]
                        calls = Path(os.environ["RUNNER_TEMP"]) / "calls"
                        with calls.open("a") as stream:
                            stream.write("POST\\n")
                        attempts = len(calls.read_text().splitlines())
                        if scenario == "deadline":
                            time.sleep(20)
                        passed = scenario == "pass" or (scenario == "transport_then_pass" and attempts == 2)
                        details = {"error_kind": "network_error"}
                        if scenario == "hard_failure":
                            details = {"http_status": 200, "phrase_match": False}
                        if scenario == "body_timeout":
                            details["http_status"] = 200
                        print(json.dumps({"status": "PASS" if passed else "FAIL", "checks": [{"details": details}]}))
                        sys.exit(0 if passed else 1)
                        """),
                    encoding="utf-8",
                )
                env = {
                    **os.environ,
                    "PATH": f"{root}:{os.environ['PATH']}",
                    "RUNNER_TEMP": directory,
                    "DEPLOY_CONTROL_SCRIPTS": directory,
                    "PROBE_SECRET_PROJECT": "fixture",
                    "FIREBASE_AUTH_PROJECT_ID": "fixture",
                    "SMOKE_CLOUD_RUN_SERVICE": "backend",
                    "SMOKE_DEADLINE_SECONDS": "1" if scenario == "deadline" else "30",
                    "SCENARIO": scenario,
                }
                command = ["bash", "-c", script]
                if scenario == "cancel_during_delay":
                    log = root / "smoke.log"
                    with log.open("w") as stdout, subprocess.Popen(command, env=env, stdout=stdout) as process:
                        wait_until = time.monotonic() + 4
                        while "Retrying transcription smoke in 5 seconds" not in log.read_text():
                            self.assertLess(time.monotonic(), wait_until, "retry delay never started")
                            time.sleep(0.02)
                        process.terminate()
                        self.assertEqual(process.wait(timeout=2), exit_code)
                    output = log.read_text()
                else:
                    result = subprocess.run(command, env=env, text=True, capture_output=True, timeout=10)
                    self.assertEqual(result.returncode, exit_code, result.stderr)
                    if scenario == "deadline":
                        self.assertIn("exceeded the 1-second deadline", result.stderr)
                    output = result.stdout
                reports = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
                self.assertEqual([report["attempt"] for report in reports], list(range(1, attempts + 1)))
                calls = root / "calls"
                expected_calls = 1 if scenario == "deadline" else attempts
                self.assertEqual(len(calls.read_text().splitlines()) if calls.exists() else 0, expected_calls)
                self.assertFalse((root / "firebase-production-serving-token").exists())

        rollback = composite.split("    - name: Restore Cloud Run traffic snapshot after failed promotion")[-1]
        self.assertIn("steps.smoke-promoted-production-serving-api.outcome == 'cancelled'", rollback)

    def stage_contract(self, root: Path) -> None:
        workflow_path = root / CHECKER.WORKFLOW
        composite_path = root / CHECKER.DEPLOY_BACKEND_STACK_ACTION
        workflow_path.parent.mkdir(parents=True, exist_ok=True)
        composite_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / CHECKER.WORKFLOW, workflow_path)
        shutil.copy2(ROOT / CHECKER.DEPLOY_BACKEND_STACK_ACTION, composite_path)

    def mutate_contract(self, root: Path, expected: str, replacement: str) -> None:
        workflow_path = root / CHECKER.WORKFLOW
        composite_path = root / CHECKER.DEPLOY_BACKEND_STACK_ACTION
        workflow = workflow_path.read_text(encoding="utf-8")
        composite = composite_path.read_text(encoding="utf-8")
        contract = backend_deploy_contract_text(workflow, root, CHECKER.DEPLOY_BACKEND_STACK_ACTION)
        self.assertIn(expected, contract)
        if expected in workflow:
            workflow_path.write_text(workflow.replace(expected, replacement, 1), encoding="utf-8")
        else:
            composite_path.write_text(composite.replace(expected, replacement, 1), encoding="utf-8")

    def test_current_workflow_preserves_the_rollback_first_cloud_run_only_boundary(self) -> None:
        self.assertEqual(CHECKER.validate(ROOT), [])

    def test_production_reservation_smoke_uses_a_schema_valid_inert_tag(self) -> None:
        workflow = (ROOT / CHECKER.WORKFLOW).read_text(encoding="utf-8")
        contract = backend_deploy_contract_text(workflow, ROOT, CHECKER.DEPLOY_BACKEND_STACK_ACTION)
        smoke = contract[contract.index(CHECKER.PROD_SMOKE) :]
        match = re.search(r'''--data '\{"tag":"(?P<tag>[^"]+)"\}'\)''', smoke)
        if match is None:
            self.fail("production reservation smoke must send an exact tag body")

        schema = re.search(
            r'class BetaCandidatePromotionRequest\(BaseModel\):.*?tag: str = Field\(pattern=r"(?P<pattern>[^"]+)"\)',
            UPDATES_SOURCE,
            re.DOTALL,
        )
        if schema is None:
            self.fail("Beta candidate tag schema must remain statically inspectable")
        self.assertRegex(match.group("tag"), re.compile(schema.group("pattern")))

        reserve = UPDATES_SOURCE[
            UPDATES_SOURCE.index("async def reserve_beta_candidate_endpoint(") : UPDATES_SOURCE.index(
                '@router.put("/v2/desktop/beta/admission")'
            )
        ]
        self.assertIn("if not _has_beta_promotion_authorization(authorization):", reserve)
        self.assertIn('raise HTTPException(status_code=401, detail="Unauthorized")', reserve)

    def test_rejects_production_boundary_regressions(self) -> None:
        mutations = {
            "defaults_to_all": ("default: 'cloud-run-only'", "default: 'all'"),
            "permits_prod_all": (CHECKER.PROD_ALL_REJECTION, "if false; then"),
            "reintroduces_tagged_url": (
                "inputs.deploy_profile == 'manual' && inputs.environment == 'development'",
                "inputs.deploy_profile == 'manual' && inputs.environment == 'prod'",
            ),
            "moves_smoke_before_serving_verification": (CHECKER.PROD_SMOKE, "Smoke production candidate API"),
            "omits_schema_valid_unauthenticated_smoke": (
                "schema-valid inert tag reaches the authorization wall",
                "unexpected response",
            ),
            "uses_invalid_empty_reservation_body": (
                '--data \'{"tag":"v0.0.0+1-macos"}\'',
                "--data '{}')",
            ),
            "omits_smoke_rollback": (CHECKER.ROLLBACK_CONDITION, "false"),
            "leaks_smoke_token_to_output": (
                "trap 'rm -f \"$token_file\"' EXIT",
                "trap 'rm -f \"$token_file\"' EXIT\n          echo firebase-production-serving-token >> \"$GITHUB_OUTPUT\"",
            ),
        }
        for name, (expected, replacement) in mutations.items():
            with self.subTest(mutation=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self.stage_contract(root)
                self.mutate_contract(root, expected, replacement)
                self.assertTrue(CHECKER.validate(root))

    def test_commented_composite_reference_does_not_expand_contract(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.stage_contract(root)
            workflow_path = root / CHECKER.WORKFLOW
            composite_path = root / CHECKER.DEPLOY_BACKEND_STACK_ACTION
            workflow_path.write_text(
                workflow_path.read_text(encoding="utf-8").replace(
                    "        uses: ./.github/actions/deploy-backend-stack",
                    "        # uses: ./.github/actions/deploy-backend-stack",
                ),
                encoding="utf-8",
            )
            composite_path.write_text(
                composite_path.read_text(encoding="utf-8").replace(
                    CHECKER.PROD_ALL_REJECTION,
                    "if false; then",
                ),
                encoding="utf-8",
            )
            self.assertTrue(CHECKER.validate(root))


if __name__ == "__main__":
    unittest.main()
