#!/usr/bin/env python3
"""Check the live-admission image-only control path against a guarded cluster fake."""

import copy
from io import StringIO
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
import unittest.mock
from unittest.mock import patch

import pusher_canary_inverse as inverse_script
import pusher_image_only as control
import pusher_image_only_detect as detect
import pusher_image_rehearsal as helper
from pusher_release_receipt import config_fingerprint

SOURCE = "3" * 40
WORKFLOW_SHA = "a" * 40
CANARY_WORKFLOW_SHA = "d" * 40
REPO, DIGEST = ("gcr.io/based-hardware/pusher", "sha256:" + "b" * 64)
CANDIDATE = f"{REPO}@{DIGEST}"
BASELINE = f"{REPO}@sha256:" + "a" * 64
OTHER_BASELINE = f"{REPO}@sha256:" + "c" * 64
PREVIEW_RUN = 41
CANARY_RUN = 42
REAL_VERIFY_READY = control.verify_ready
REAL_STATUS_REPORT = control.deploy_status_report
OLD_RECEIPT_TIME = "2020-01-01T00:00:00Z"


SERVING_PODS = {"prod-omi-pusher-candidate-one", "prod-omi-pusher-candidate-two"}


def prometheus_result(query, end, *, errors=0, p95=0.1, empty=False, missing_pod=None, missing_latency=None, lifetimes=None, missing_bucket=None):
    guard = control.request_guard
    pods = sorted(SERVING_PODS)
    selector = guard.selector_for(SERVING_PODS)
    http = guard.http_query(selector)
    latency = guard.success_count_query(selector)
    if 'pod=~"prod-omi-pusher-candidate-[a-z0-9]+"' in query:
        selector = guard.candidate_selector("candidate")
        window = f"{{{selector}}}[15m]"
        lifetimes = lifetimes or dict.fromkeys(SERVING_PODS, range(60))
        pods = sorted(lifetimes)
        matrices = {
            "up": [{}],
            guard.METRIC: [{"status_class": status} for status in guard.STATUS_CLASSES],
            f"{guard.LATENCY}_count": [{}],
            f"{guard.LATENCY}_bucket": [{"le": "0.1"}, {"le": "+Inf"}],
        }
        for metric, labels in matrices.items():
            if query == metric + window:
                rows = [
                    {"metric": {"pod": pod, **label}, "values": [[end - 895 + 15 * i, "1"] for i in lifetimes[pod]]}
                    for pod in pods for label in labels
                    if not (pod == missing_bucket and label.get("le") == "0.1")
                ]
                return {"status": "success", "data": {"resultType": "matrix", "result": rows}}
        pods = [pod for pod in pods if len(lifetimes[pod]) >= 2]
        http = f"sum by (pod, status_class) (increase({guard.METRIC}{window}))"
        latency = f"sum by (pod) (increase({guard.LATENCY}_count{window}))"
    if query == http:
        values = [] if empty else [
            ({"pod": pod, "status_class": status}, {"1xx": 1500, "5xx": errors / 2}.get(status, 0))
            for pod in pods if pod != missing_pod
            for status in sorted(guard.STATUS_CLASSES)
        ]
    elif query == guard.scrape_query(selector):
        values = [({"pod": pod}, 5) for pod in pods]
    elif query == latency:
        values = [({"pod": pod}, 1500) for pod in pods if pod != missing_latency]
    elif query == guard.p95_query(selector):
        values = [({}, p95)]
    else:
        raise AssertionError(f"Unexpected query: {query}")
    return {
        "status": "success",
        "data": {
            "resultType": "vector",
            "result": [{"metric": labels, "value": [end, str(value)]} for labels, value in values],
        },
    }


def resolve(obj, path):
    current = obj
    for part in path.strip("/").split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        current = current[int(part)] if isinstance(current, list) else current[part]
    return current


def assign(obj, path, value):
    parts = path.strip("/").replace("~1", "/").replace("~0", "~").split("/")
    parent = obj
    for part in parts[:-1]:
        parent = parent[int(part)] if isinstance(parent, list) else parent[part]
    key = parts[-1]
    if isinstance(parent, list):
        parent[int(key)] = value
    else:
        parent[key] = value


class FakeLive:
    """The production surface pusher_image_only reads, with a guarded patch."""

    command = ("kubectl",)

    def __init__(self, image=BASELINE):
        self.target = {
            "apiVersion": "apps/v1",
            "kind": "Deployment",
            "metadata": {
                "name": control.TARGET,
                "namespace": control.NAMESPACE,
                "uid": "deploy-uid",
                "resourceVersion": "11",
                "generation": 3,
            },
            "spec": {
                "replicas": 3,
                "template": {
                    "metadata": {"labels": {}},
                    "spec": {
                        "containers": [
                            {"name": "sidecar", "image": "gcr.io/based-hardware/sidecar@sha256:" + "c" * 64},
                            {"name": "pusher", "image": image},
                        ],
                        "env": [
                            {"name": "X", "valueFrom": {"configMapKeyRef": {"name": "prod-omi-backend-config", "key": "Y"}}},
                            {"name": "S", "valueFrom": {"secretKeyRef": {"name": "backend-secrets", "key": "S"}}},
                        ],
                    }
                },
            },
            "status": {"updatedReplicas": 3},
        }
        self.namespace = {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": control.NAMESPACE, "uid": "ns-uid", "resourceVersion": "4"}}
        self.admission = {
            resource: {"items": [{"apiVersion": "x", "kind": "Y", "metadata": {"name": f"policy-{index}"}}]}
            for index, resource in enumerate(sorted(helper.ADMISSION | {"mutatingadmissionpolicies.admissionregistration.k8s.io", "mutatingadmissionpolicybindings.admissionregistration.k8s.io"}))
        }
        self.config_map = {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {"name": "prod-omi-backend-config", "uid": "configmap-uid", "resourceVersion": "1"},
            "data": {"STT_SERVICE_MODELS": "dg-nova-3,modulate-velma-2,parakeet"},
        }
        self.secret_versions = {"backend-secrets": ["secret-uid", "2"]}
        self.requests = []
        self.pod_hash = "candidate"
        self.candidate_pods = []
        self.admit = None
        self.policy_resource_version = "5"

    # Membership object surface ------------------------------------------------
    def deployment(self, name=control.TARGET):
        return copy.deepcopy(self.target)

    def identity(self):
        return {"username": "omi-ci-deployer-prod@based-hardware.iam.gserviceaccount.com"}

    def server(self):
        return "https://prod-cluster.example"

    def api_version(self):
        return "v1.32.1"

    def admission_resources(self):
        return set(self.admission)

    def secret_version(self, name, *, namespace, optional=False):
        self.requests.append((True, [{"op": "secret-version", "value": name}]))
        return self.secret_versions.get(name)

    def get(self, resource, name=None, *, namespace=None, optional=False):
        if resource == "deployment.apps":
            return copy.deepcopy(self.target) if name in (None, control.TARGET) else None
        if resource == "namespace":
            return copy.deepcopy(self.namespace)
        if resource == "configmap":
            return copy.deepcopy(self.config_map) if name == "prod-omi-backend-config" else None
        if resource == "replicasets.apps":
            template = copy.deepcopy(self.target["spec"]["template"])
            template["metadata"] = {"labels": {"pod-template-hash": self.pod_hash}}
            return {"items": [{
                "metadata": {"uid": "new", "resourceVersion": "1", "ownerReferences": [
                    {"controller": True, "kind": "Deployment", "uid": "deploy-uid"},
                ]},
                "spec": {"template": template},
            }]}
        if resource == "pods":
            return {"items": self.candidate_pods}
        if resource in self.admission:
            return {
                "metadata": {},
                "items": [
                    {
                        **item,
                        "metadata": {**item["metadata"], "uid": f"{item['metadata']['name']}-uid", "resourceVersion": self.policy_resource_version},
                    }
                    for item in self.admission[resource]["items"]
                ],
            }
        if optional:
            return None
        raise AssertionError(f"unexpected read {resource}/{name}")

    def call(self, *args, reason="kubernetes_read_failed", stdin=None):
        if args[0] != "patch":
            raise AssertionError(f"unexpected call {args}")
        ops = json.loads(stdin)
        name = args[1]
        dry = "--dry-run=server" in args
        self.requests.append((dry, copy.deepcopy(ops)))
        if self.admit is not None:
            override = self.admit(self.target, ops, dry)
            if override is not None:
                return override
        changed = copy.deepcopy(self.target)
        for op in ops:
            if op["op"] == "test":
                if resolve(changed, op["path"]) != op["value"]:
                    raise helper.Refused(reason)
            elif op["op"] == "replace":
                assign(changed, op["path"], op["value"])
        if not dry:
            # A committed write moves resourceVersion, so a later guarded patch must re-read it.
            changed["metadata"]["resourceVersion"] = str(int(changed["metadata"]["resourceVersion"]) + 1)
            self.target = changed
        return copy.deepcopy(changed)


def live_patches(fake):
    return [ops for dry, ops in fake.requests if not dry and ops and ops[0]["op"] == "test"]


def packet_for(mode):
    packet = {
        "schema": 2,
        "mode": mode,
        "source_sha": SOURCE,
        "prior_image": BASELINE,
        "candidate_image": CANDIDATE,
        "qualification_run_id": 10,
    }
    if mode in {"canary", "promote"}:
        packet["reviewed_preview"] = {"run_id": PREVIEW_RUN}
        packet["canary"] = {"run_id": CANARY_RUN}
    if mode == "rollback":
        packet["promotion"] = {"run_id": 100}
    return packet


def run_metadata(run_id, *, workflow=control.PROMOTION_WORKFLOW, event="workflow_dispatch", head_sha=WORKFLOW_SHA, **overrides):
    """GitHub `GET /actions/runs/{id}` shape, trimmed to the fields the verifier reads."""
    return {
        "id": run_id,
        "workflow_id": 18,
        "path": f".github/workflows/{workflow}",
        "event": event,
        "head_branch": "main",
        "head_sha": head_sha,
        "run_attempt": 1,
        "head_repository": {"full_name": control.REPO},
        "status": "completed",
        "conclusion": "success",
    } | overrides


def run_metadata_for_lookup(run_id, workflow, *, expected_sha=None, event="workflow_dispatch", **kwargs):
    return run_metadata(run_id, workflow=workflow, head_sha=expected_sha or WORKFLOW_SHA, event=event)


def approvals(*entries):
    """GitHub `GET /actions/runs/{id}/approvals` shape."""
    return [
        {"state": state, "comment": "", "environments": [{"name": environment}], "user": {"login": login}}
        for state, environment, login in entries
    ]


class VerifyReadyTest(unittest.TestCase):
    def setUp(self):
        self.deployment = FakeLive(CANDIDATE).deployment()
        self.deployment["spec"]["replicas"] = 2
        self.deployment["status"].update(
            observedGeneration=3, replicas=2, updatedReplicas=2, readyReplicas=2, availableReplicas=2,
        )
        owner = {"controller": True, "kind": "Deployment", "uid": "deploy-uid"}
        sets = [
            {
                "metadata": {"uid": uid, "resourceVersion": "1", "ownerReferences": [owner]},
                "spec": {"template": FakeLive(image).deployment()["spec"]["template"]},
            }
            for uid, image in (("new", CANDIDATE), ("old", BASELINE))
        ]
        self.pods = [self.pod("one"), self.pod("two")]
        self.cluster = {"replicasets.apps": {"items": sets}, "pods": {"items": self.pods}}

    def get(self, resource, *, namespace):
        return self.cluster[resource]

    def pod(self, name, uid="new"):
        return {
            "metadata": {
                "name": name, "uid": name,
                "ownerReferences": [{"controller": True, "kind": "ReplicaSet", "uid": uid}],
            },
            "spec": self.deployment["spec"]["template"]["spec"],
            "status": {
                "phase": "Running",
                "containerStatuses": [{"name": "pusher", "imageID": CANDIDATE, "ready": True}],
            },
        }

    def test_hpa_scale_down_passes_even_when_drain_required(self):
        terminating = self.pod("three")
        terminating["metadata"]["deletionTimestamp"] = "2026-12-16T10:23:31Z"
        terminating["status"]["phase"] = "Succeeded"
        self.pods.append(terminating)
        for strict in (False, True):
            with self.subTest(require_drained=strict):
                identity = control.verify_ready(self, self.deployment, CANDIDATE, require_drained=strict)
                self.assertEqual([pod["name"] for pod in identity["pods"]], ["one", "two"])

    def test_terminating_old_pod_still_requires_drain(self):
        terminating = self.pod("three", "old")
        terminating["metadata"]["deletionTimestamp"] = "2026-12-16T10:23:31Z"
        self.pods.append(terminating)
        control.verify_ready(self, self.deployment, CANDIDATE)
        with self.assertRaisesRegex(helper.Refused, control.OLD_PODS_DRAINING):
            control.verify_ready(self, self.deployment, CANDIDATE, require_drained=True)

    def test_active_old_pod_refuses(self):
        self.pods.append(self.pod("three", "old"))
        with self.assertRaisesRegex(helper.Refused, "pusher_replica_replacement_incomplete"):
            control.verify_ready(self, self.deployment, CANDIDATE)

    def test_pending_active_new_pod_refuses(self):
        self.pods[0]["status"]["phase"] = "Pending"
        with self.assertRaisesRegex(helper.Refused, "pusher_replica_replacement_incomplete"):
            control.verify_ready(self, self.deployment, CANDIDATE)


class ImageOnlyTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeLive()
        self.live = control.ReadOnlyCluster(self.fake)
        self.marker_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.marker = self.marker_dir / "write-attempted"
        self.writer = control.LiveWriter(self.fake, self.marker)
        self.packet = packet_for("preview")
        self.latest = self.enterContext(patch.object(control, "latest_serving_receipt", return_value={
            "run_id": 99,
            "artifact_id": 199,
            "artifact_created_at": OLD_RECEIPT_TIME,
            "source_sha": "2" * 40,
            "mode": "promote",
            "serving_image": BASELINE,
            "serving_deployment_uid": "deploy-uid",
            "namespace_uid": self.fake.namespace["metadata"]["uid"],
            "serving_template_sha256": control.template_sha256(self.fake.target),
        }))
        self.command = self.enterContext(patch.object(control, "run", return_value=""))
        self.enterContext(patch.object(control, "check_qualification", return_value={"qualified": True}))
        self.enterContext(patch.object(control, "verify_canary_cleanup"))
        self.enterContext(patch.object(control, "check_capacity"))
        self.preview = self.enterContext(patch.object(control, "check_reviewed_preview", return_value={"live_baseline": ["deploy-uid", "11"]}))
        self.canary = self.enterContext(
            patch.object(
                control,
                "check_canary",
                side_effect=lambda *args: args[1].update(canary_run_id=CANARY_RUN, canary_inverse_receipt="PASS") or {"artifacts": True},
            )
        )
        self.environment = self.enterContext(
            patch.object(
                control,
                "check_effective_environment",
                side_effect=lambda _live, _artifacts, _before, result: result.update(effective_environment="equal"),
            )
        )
        self.ready = self.enterContext(
            patch.object(
                control,
                "verify_ready",
                side_effect=lambda _live, deployment, image, **_kwargs: {
                    "deployment_uid": "deploy-uid",
                    "generation": deployment["metadata"]["generation"],
                    "replicaset_uid": "new",
                    "ready_replicas": len(SERVING_PODS),
                    "image": image,
                    "pod_template_hash": "incumbent" if image == BASELINE else "candidate",
                    "deployment_template_sha256": control.template_sha256(deployment),
                    "pods": [{"name": pod} for pod in sorted(SERVING_PODS)],
                    "pod_created_at": dict.fromkeys(SERVING_PODS, OLD_RECEIPT_TIME),
                },
            )
        )
        self.status_report = self.enterContext(patch.object(control, "deploy_status_report"))
        self.wall_time = 1_800_000_000
        self.enterContext(patch.object(control.time, "time", side_effect=lambda: self.wall_time))

        def advance(seconds):
            self.wall_time += seconds

        self.enterContext(patch.object(control.time, "sleep", side_effect=advance))
        self.prometheus_query = self.enterContext(patch.object(
            control.request_guard.Prometheus, "query", side_effect=prometheus_result,
        ))

    def result(self, mode):
        return {"mode": mode, "workflow_sha": WORKFLOW_SHA, "run_id": 100, **control.evidence_binding(self.packet)}

    def promote_packet(self):
        return packet_for("promote")

    def rollback_evidence(self, promotion):
        receipt = promotion | {"schema": 2, "status": "PASS", "stage": "complete"}
        self.enterContext(patch.object(control, "read_json", return_value=receipt))
        self.enterContext(patch.object(
            control, "workflow_run_metadata", side_effect=run_metadata_for_lookup,
        ))
        self.enterContext(patch.object(control, "run_approvals", return_value=["release"]))
        self.command.return_value = promotion["prior_image"].split("@")[1]
        return receipt

    def refuse(self, *, inverse_dry_run=True, reverse_live=False):
        def admit(_old, ops, dry):
            reverse = ops[3]["value"] == CANDIDATE and ops[4]["value"] == BASELINE
            if reverse and dry and inverse_dry_run:
                raise helper.Refused("server_dry_run_rejected")
            if reverse and not dry and reverse_live:
                raise helper.Refused("live_patch_unconfirmed_reconcile_before_retry")
            return None

        self.fake.admit = admit

    def test_preview_dry_runs_forward_and_baseline_self_and_requires_both_fixes(self):
        result = self.result("preview")
        control.execute("preview", self.packet, self.live, result)
        self.assertEqual([call.args[0][3] for call in self.command.call_args_list], list(control.REQUIRED_FIXES))
        self.assertEqual(result["forward_server_dry_run"], "PASS")
        self.assertEqual(result["live_baseline_server_dry_run"], "PASS")
        self.assertEqual(result["rollback_evidence"], "baseline_self_server_dry_run")
        self.assertEqual(self.fake.target, FakeLive().target)
        self.assertTrue(all(dry for dry, _ in self.fake.requests))
        self.assertIn("admission_sha256", result)
        self.assertIn("dependencies_sha256", result)

    def test_preview_path_cannot_reach_the_live_patch(self):
        self.assertFalse(hasattr(control.ReadOnlyCluster, "patch_image"))
        self.assertFalse(hasattr(control.ReadOnlyCluster, "apply_image"))
        with self.assertRaisesRegex(helper.Refused, "preview_write_refused"):
            self.live.call("patch", "deployment.apps", control.TARGET, "--dry-run=none", stdin="[]")
        with self.assertRaisesRegex(helper.Refused, "invalid_execution_binding"):
            control.execute("preview", self.packet, self.live, self.result("preview"), writer=self.writer)
        self.assertTrue(all(dry for dry, _ in self.fake.requests))

    def test_dependency_or_admission_drift_refuses_before_any_write(self):
        original = self.fake.get
        reads = {"admission": 0}

        def get(resource, name=None, **kwargs):
            value = original(resource, name, **kwargs)
            if resource in self.fake.admission:
                reads["admission"] += 1
                if reads["admission"] > 1:
                    value["items"][0]["metadata"]["name"] = "changed-policy"
            return value

        self.fake.get = get
        with self.assertRaisesRegex(helper.Refused, "state_changed_while_verifying"):
            control.execute("preview", self.packet, self.live, self.result("preview"))
        self.assertEqual(live_patches(self.fake), [])

    def test_promote_verifies_exact_live_inverse_then_rollback_restores_baseline(self):
        packet = self.promote_packet()
        forward = self.result("promote")
        control.execute("promote", packet, self.live, forward, writer=self.writer)
        self.assertEqual(forward["live_inverse_server_dry_run"], "PASS")
        self.assertEqual(forward["serving_image"], CANDIDATE)
        self.assertEqual(forward["effective_environment"], "equal")
        self.assertEqual(helper.current_image(self.fake.target), CANDIDATE)

        self.ready.reset_mock()
        promotion = self.rollback_evidence(forward)
        self.latest.return_value = promotion | {"artifact_id": 200}
        reverse = self.result("rollback") | {"run_id": 101}
        control.execute("rollback", packet_for("rollback"), self.live, reverse, writer=self.writer)
        self.assertEqual(reverse["live_inverse_server_dry_run"], "PASS")
        self.assertEqual(reverse["serving_image"], BASELINE)
        self.assertEqual(helper.comparable(self.fake.target)["spec"], helper.comparable(FakeLive().target)["spec"])
        patches = live_patches(self.fake)
        self.assertEqual([ops[-1]["value"] for ops in patches], [CANDIDATE, BASELINE])
        self.assertTrue(all([op["op"] for op in ops] == ["test"] * 4 + ["replace"] for ops in patches))

    def test_rollback_uses_successful_promotion_after_a_later_automatic_reverse(self):
        first = self.result("auto-promote")
        control.execute("auto-promote", packet_for("auto-promote"), self.live, first, writer=self.writer)
        self.latest.return_value = first | {"status": "PASS", "artifact_id": 200, "artifact_created_at": OLD_RECEIPT_TIME}

        second_image = f"{REPO}@sha256:" + "d" * 64
        second_packet = packet_for("auto-promote") | {
            "prior_image": CANDIDATE, "candidate_image": second_image, "source_sha": "4" * 40,
        }
        second = self.result("auto-promote") | control.evidence_binding(second_packet) | {"run_id": 101}
        control.execute("auto-promote", second_packet, self.live, second, writer=self.writer)
        self.assertEqual(second["serving_image"], second_image)
        self.assertEqual(second["incumbent_receipt"], {"run_id": 100, "artifact_id": 200})
        self.latest.return_value = second | {"status": "PASS", "artifact_id": 201, "artifact_created_at": OLD_RECEIPT_TIME}

        third_packet = packet_for("auto-promote") | {
            "prior_image": second_image, "candidate_image": OTHER_BASELINE, "source_sha": "5" * 40,
        }
        third = self.result("auto-promote") | control.evidence_binding(third_packet) | {"run_id": 102}
        original = self.fake.deployment()
        verify = control.verify_serving

        def fail_candidate(live, before, changed, image, result):
            if image == OTHER_BASELINE:
                raise helper.Refused("rollout_unconfirmed")
            return verify(live, before, changed, image, result)

        with patch.object(control, "verify_serving", side_effect=fail_candidate), self.assertRaises(control.Reversed):
            control.execute("auto-promote", third_packet, self.live, third, writer=self.writer)
        self.assertEqual(third["serving_image"], second_image)
        self.assertEqual(third["reverse_patch"], "succeeded")
        self.assertEqual(third["serving_template_sha256"], control.template_sha256(original))
        self.assertEqual(self.fake.deployment()["spec"], original["spec"])
        self.assertEqual([ops[-1]["value"] for ops in live_patches(self.fake)], [
            CANDIDATE, second_image, OTHER_BASELINE, second_image,
        ])
        self.preview.assert_not_called()
        self.canary.assert_not_called()

        self.latest.return_value = third | {"status": "REVERSED", "artifact_id": 202}
        self.rollback_evidence(second)
        rollback_packet = second_packet | {"mode": "rollback", "promotion": {"run_id": 101}}
        rollback = self.result("rollback") | {"run_id": 103}
        control.execute("rollback", rollback_packet, self.live, rollback, writer=self.writer)
        self.assertEqual(rollback["incumbent_receipt"], {"run_id": 102, "artifact_id": 202})
        self.assertEqual(rollback["promotion_run_id"], 101)
        self.assertEqual(rollback["serving_image"], CANDIDATE)
        self.assertEqual([ops[-1]["value"] for ops in live_patches(self.fake)], [
            CANDIDATE, second_image, OTHER_BASELINE, second_image, CANDIDATE,
        ])

    def automatic_main(self):
        env = {
            "IMAGE_ONLY_MODE": "auto-promote", "GITHUB_EVENT_NAME": "workflow_run",
            "GITHUB_WORKFLOW_SHA": WORKFLOW_SHA, "GITHUB_RUN_ID": "100",
            "KUBECONFIG": "fake-kubeconfig", "LIVE_CONTEXT": "prod", "PUSHER_IMAGE_ONLY_WRITE_MARKER": str(self.marker),
        }
        with (
            patch.dict(os.environ, env),
            patch.object(control, "Cluster", return_value=self.fake),
            patch.object(control, "workflow_run_metadata", return_value={"status": "in_progress"}),
            patch.object(control, "automatic_packet", return_value=packet_for("auto-promote")),
            patch("builtins.print") as stdout,
        ):
            code = control.main()
        return code, json.loads(stdout.call_args.args[0])

    def test_production_error_and_latency_trips_restore_and_print_the_pinned_digest(self):
        for dimension, regression in (
            ("request_errors", {"errors": 180}), ("p95_latency", {"p95": 0.5}),
        ):
            with self.subTest(dimension=dimension):
                self.fake.requests.clear()
                self.prometheus_query.reset_mock()

                def monitor(query, end):
                    is_candidate = control.image_of(self.fake.deployment(), control.TARGET) == CANDIDATE
                    return prometheus_result(query, end, **(regression if is_candidate else {}))

                self.prometheus_query.side_effect = monitor
                code, receipt = self.automatic_main()
                self.assertEqual(code, 1)
                self.assertEqual(receipt["status"], "REVERSED")
                self.assertEqual(receipt["stage"], "reversed_after_write")
                self.assertEqual(receipt["reason"], "PRODUCTION_REQUEST_GUARD_TRIP_REVERSED")
                self.assertEqual(receipt["request_guard"][dimension], "TRIP")
                self.assertEqual(receipt["reverse_patch"], "succeeded")
                self.assertEqual(receipt["serving_image"], BASELINE)
                self.assertEqual([ops[-1]["value"] for ops in live_patches(self.fake)], [CANDIDATE, BASELINE])
                self.assertEqual(self.fake.deployment()["spec"], FakeLive().deployment()["spec"])
                incumbent = receipt["request_guard"]["incumbent"]
                candidate = receipt["request_guard"]["candidate"]
                self.assertLess(incumbent["end"], candidate["start"])
                self.assertEqual(incumbent["end"] - incumbent["start"], candidate["end"] - candidate["start"])
                self.assertEqual(receipt["request_guard_metric"], control.request_guard.METRIC)

    def test_request_drain_deadline_tracks_pod_grace_period(self):
        self.ready.side_effect = helper.Refused(control.OLD_PODS_DRAINING)
        with patch.object(control.time, "monotonic", side_effect=lambda: self.wall_time):
            for grace in (360, 120):
                with self.subTest(grace=grace):
                    self.fake.target["spec"]["template"]["spec"]["terminationGracePeriodSeconds"] = grace
                    start = self.wall_time
                    with self.assertRaisesRegex(helper.Refused, control.OLD_PODS_DRAINING):
                        control.wait_for_request_drain(self.live, self.fake.deployment(), BASELINE)
                    self.assertEqual(self.wall_time - start, grace + 30)

    def test_verify_serving_accepts_hpa_scale_but_rejects_template_drift(self):
        before = control.state(self.live)
        patched = self.fake.deployment()
        self.fake.target["metadata"].update(generation=4, resourceVersion="12")
        self.fake.target["spec"]["replicas"] = 4
        identity = control.verify_serving(self.live, before, patched, BASELINE, {})
        self.assertEqual(identity["generation"], 4)

        self.fake.target["spec"]["template"]["spec"]["env"][0]["name"] = "DRIFT"
        with self.assertRaisesRegex(helper.Refused, "deployment_template_changed_after_patch"):
            control.verify_serving(self.live, before, patched, BASELINE, {})

    def test_candidate_sample_starts_after_terminating_incumbent_pods_drain(self):
        old_pods_drained = None
        original_ready = self.ready.side_effect

        def ready(live, deployment, image, **kwargs):
            nonlocal old_pods_drained
            if image == CANDIDATE and kwargs.get("require_drained") and old_pods_drained is None:
                old_pods_drained = self.wall_time + 5
                raise helper.Refused(control.OLD_PODS_DRAINING)
            return original_ready(live, deployment, image, **kwargs)

        self.ready.side_effect = ready
        code, receipt = self.automatic_main()
        self.assertEqual((code, receipt["status"]), (0, "PASS"))
        sample_start = receipt["request_guard"]["candidate"]["start"]
        self.assertGreater(sample_start, old_pods_drained)

    def test_missing_incumbent_telemetry_refuses_before_a_live_write(self):
        self.prometheus_query.side_effect = lambda query, end: prometheus_result(query, end, empty=True)
        code, receipt = self.automatic_main()
        self.assertEqual((code, receipt["status"], receipt["stage"]), (1, "REFUSED", "verify_incumbent_request_metrics"))
        self.assertEqual(receipt["reason"], "production_request_guard_no_rows")
        self.assertEqual(live_patches(self.fake), [])

    def test_pods_added_mid_window_do_not_block_automatic_promotion(self):
        original_ready = self.ready.side_effect
        incumbent_added_at = self.wall_time - control.request_guard.SETTLE_SECONDS - 300
        candidate_added_at = None

        def add_pod(live, deployment, image, **kwargs):
            nonlocal candidate_added_at
            identity = original_ready(live, deployment, image, **kwargs)
            if image == CANDIDATE and kwargs.get("require_drained") and candidate_added_at is None:
                candidate_added_at = self.wall_time + 300
            created_at = candidate_added_at if image == CANDIDATE else incumbent_added_at
            if created_at is not None and self.wall_time >= created_at:
                identity["pods"].append({"name": "pusher-added"})
                identity["pod_created_at"]["pusher-added"] = datetime.fromtimestamp(created_at, timezone.utc).isoformat()
                identity["ready_replicas"] += 1
            return identity

        self.ready.side_effect = add_pod
        code, receipt = self.automatic_main()
        self.assertEqual((code, receipt["status"]), (0, "PASS"))
        for side, created_at in (("incumbent", incumbent_added_at), ("candidate", candidate_added_at)):
            window = receipt["request_guard"][side]
            self.assertLess(window["start"], created_at)
            self.assertLess(created_at, window["end"])

    def test_candidate_template_mismatch_is_distinct_from_missing_metrics(self):
        self.fake.pod_hash = "changed"
        code, receipt = self.automatic_main()
        self.assertEqual((code, receipt["status"]), (1, "REVERSED"))
        self.assertEqual(receipt["post_write_failure"], "production_request_guard_cohort_or_template_mismatch")

    def test_node_drain_during_candidate_window_scores_departed_and_replacement_pods(self):
        # Run 49784367311: strict readiness passed before the drain, but
        # replicas were still being replaced when telemetry settled.
        one, two = sorted(SERVING_PODS)
        replacement = "prod-omi-pusher-candidate-three"
        lifetimes = {one: range(42), two: range(60), replacement: range(43, 60)}
        original_ready = self.ready.side_effect
        self.fake.target["spec"]["replicas"] = 2
        self.fake.candidate_pods = [self.candidate_pod(one), self.candidate_pod(two)]

        def ready(live, deployment, image, **kwargs):
            if image != CANDIDATE:
                return original_ready(live, deployment, image, **kwargs)
            if not kwargs.get("require_drained"):
                self.fake.target["status"].update(
                    observedGeneration=deployment["metadata"]["generation"],
                    replicas=2, updatedReplicas=2, readyReplicas=2, availableReplicas=2,
                )
            return REAL_VERIFY_READY(live, self.fake.deployment(), image, **kwargs)

        def drain(seconds):
            self.wall_time += seconds
            self.fake.target["status"].update(readyReplicas=1, availableReplicas=1)
            self.fake.candidate_pods = [self.candidate_pod(two), self.candidate_pod(replacement)]
            self.fake.candidate_pods[-1]["status"] = {"phase": "Pending"}

        self.enterContext(patch.object(control.time, "sleep", side_effect=drain))

        def monitor(query, end):
            if query.startswith("up{"):
                self.fake.target["metadata"].update(resourceVersion="31", generation=5)
                self.fake.target["spec"]["replicas"] = 4
            return prometheus_result(query, end, lifetimes=lifetimes)

        self.ready.side_effect = ready
        self.prometheus_query.side_effect = monitor
        code, receipt = self.automatic_main()
        self.assertEqual((code, receipt["status"]), (0, "PASS"))
        self.assertEqual(receipt["request_guard"]["candidate"]["cohort_pods"], 3)
        self.assertEqual(receipt["request_guard"]["candidate"]["pod_template_hash"], "candidate")
        self.assertEqual(receipt["request_guard"]["candidate"]["requests"], 4500)
        self.assertEqual(receipt["request_guard"]["candidate"]["latency_samples"], 4500)
        self.assertEqual(len(live_patches(self.fake)), 1)

    def candidate_pod(self, name):
        return {
            "metadata": {
                "name": name, "uid": name, "labels": {"pod-template-hash": "candidate"},
                "ownerReferences": [{"controller": True, "kind": "ReplicaSet", "uid": "new"}],
            },
            "spec": {"containers": [{"name": "pusher", "image": CANDIDATE}]},
            "status": {"phase": "Running", "containerStatuses": [{"name": "pusher", "imageID": CANDIDATE, "ready": True}]},
        }

    def test_foreign_runtime_image_after_window_reverses(self):
        pod = self.candidate_pod(sorted(SERVING_PODS)[0])
        pod["status"] = {"containerStatuses": [{"name": "pusher", "imageID": BASELINE}]}
        self.fake.candidate_pods = [pod]
        code, receipt = self.automatic_main()
        self.assertEqual((code, receipt["status"]), (1, "REVERSED"))
        self.assertEqual(receipt["post_write_failure"], "production_request_guard_foreign_image")

    def test_candidate_custody_refuses_uid_template_image_and_dependency_drift(self):
        before = control.state(self.live)
        changed = self.fake.deployment()
        for path, value in (
            ("/metadata/uid", "other"),
            ("/spec/template/spec/env/0/name", "DRIFT"),
            ("/spec/template/spec/containers/1/image", CANDIDATE),
        ):
            with self.subTest(path=path), patch.object(self.fake, "target", copy.deepcopy(changed)):
                assign(self.fake.target, path, value)
                with self.assertRaisesRegex(helper.Refused, "production_request_guard_deployment_changed"):
                    control.check_candidate_state(self.live, before, changed, BASELINE)
        self.fake.secret_versions["backend-secrets"] = ["secret-uid", "3"]
        with self.assertRaisesRegex(helper.Refused, "production_request_guard_deployment_changed"):
            control.check_candidate_state(self.live, before, changed, BASELINE)

    def test_candidate_window_excludes_pod_departed_before_start(self):
        _, two = sorted(SERVING_PODS)
        lifetimes = {two: range(60)}
        self.prometheus_query.side_effect = lambda query, end: prometheus_result(query, end, lifetimes=lifetimes)
        observation = control.request_guard.observe_candidate(0, "candidate", SERVING_PODS, {two})
        self.assertEqual(observation.cohort_pods, 1)
        self.assertEqual(observation.requests, 1500)

    def test_late_candidate_with_one_counter_sample_refuses_despite_healthy_peers(self):
        guard = control.request_guard
        late = "prod-omi-pusher-candidate-late"
        lifetimes = dict.fromkeys(SERVING_PODS, range(60)) | {late: range(59, 60)}

        def monitor(query, end):
            # Only the final scrape has counters. increase() omits this pod.
            if query.startswith("up{"):
                return prometheus_result(query, end, lifetimes=lifetimes | {late: scrapes})
            return prometheus_result(query, end, lifetimes=lifetimes)

        self.prometheus_query.side_effect = monitor
        for scrapes in (range(59, 60), range(58, 60)):
            with self.subTest(successes=len(scrapes)), self.assertRaises(guard.IncompletePodTelemetry):
                guard.observe_candidate(0, "candidate", SERVING_PODS, set(lifetimes))

    def test_managed_prometheus_first_counter_on_second_successful_scrape(self):
        # Run 49820194051, 14:49–15:04 UTC. Pod 4t66f had one failed
        # scrape, 27 successes and 26 aligned samples per counter.
        guard = control.request_guard
        late = "prod-omi-pusher-candidate-4t66f"
        lifetimes = dict.fromkeys(SERVING_PODS, range(60)) | {late: range(26)}
        end = 1797433440

        def monitor(query, at):
            response = prometheus_result(query, at, lifetimes=lifetimes)
            if response["data"]["resultType"] == "matrix":
                for row in response["data"]["result"]:
                    if row["metric"]["pod"] == late:
                        up = [[1797433024.262 + 15 * i, "1" if i else "0"] for i in range(28)]
                        row["values"] = up if query.startswith("up{") else up[1:gap] + up[gap + 1:]
            return response

        self.prometheus_query.side_effect = monitor
        for gap in (1, 12, 27):
            with self.subTest(missing=gap):
                args = (end - 900, "candidate", SERVING_PODS, set(lifetimes))
                if gap == 1:
                    observation = guard.observe_candidate(*args)
                    self.assertEqual((observation.cohort_pods, observation.requests), (3, 4500))
                else:
                    with self.assertRaises(guard.IncompletePodTelemetry):
                        guard.observe_candidate(*args)

    def test_initial_pod_cannot_lose_first_counter(self):
        guard = control.request_guard
        pod = next(iter(SERVING_PODS))
        times = list(range(5, 900, 15))
        row = {"metric": {"pod": pod}, "values": [[t, "1"] for t in times]}
        with self.assertRaises(guard.IncompletePodTelemetry):
            guard.candidate_scrapes([row], 0, {pod}, {pod}, {pod: times[1:]})

    def test_candidate_scrapes_require_stable_pods_and_continuous_cohort_coverage(self):
        guard = control.request_guard
        one, two = sorted(SERVING_PODS)

        def target(pod, span):
            return {"metric": {"pod": pod}, "values": [[5 + i * 15, "1"] for i in span]}

        departed = target(one, range(30))
        replacement = target(two, range(30, 60))
        def cohort(rows, survivors):
            counters = {row["metric"]["pod"]: [t for t, _ in row["values"]] for row in rows}
            return guard.candidate_scrapes(rows, 0, {one}, survivors, counters)

        self.assertEqual(cohort([departed, replacement], {two}), {one, two})
        for rows, survivors in (
            ([departed, replacement], {one, two}),
            ([target(two, range(60))], {one, two}),
            ([target(two, range(60)), target(one, range(59, 60))], {one, two}),
            ([replacement], {two}),
            ([departed, target(two, range(35, 60))], {two}),
            ([departed, target(two, range(30, 55))], {two}),
        ):
            with self.assertRaises(guard.IncompletePodTelemetry):
                cohort(rows, survivors)

    def test_request_diagnostic_omits_commands_and_sample_payloads(self):
        guard = control.request_guard
        identity = {"deployment_uid": "uid", "deployment_template_sha256": "sha", "pod_template_hash": "candidate",
                    "pods": [{"name": name} for name in SERVING_PODS]}
        for error, message in (
            (guard.IncompletePodTelemetry("missing bucket"), "IncompletePodTelemetry: missing bucket"),
            (subprocess.CalledProcessError(2, ["private"], stderr="private"), "CalledProcessError: monitoring command exited with status 2"),
            (ValueError("could not convert string to float: 'private'"), "ValueError: invalid numeric monitoring sample"),
        ):
            with self.subTest(error=type(error)), patch("sys.stderr", new_callable=StringIO) as err:
                self.prometheus_query.side_effect = error
                with self.assertRaisesRegex(helper.Refused, "production_request_guard_telemetry_unavailable"):
                    control.observe_requests(0, identity, survivors=SERVING_PODS)
                self.assertIn(message, err.getvalue())
                self.assertNotIn("private", err.getvalue())

    def test_next_automatic_promotion_accepts_verified_reverse_after_settlement(self):
        monitor = self.prometheus_query.side_effect

        def fail_candidate(query, end):
            if query.startswith("up{"):
                raise OSError("query failed")
            return monitor(query, end)

        self.prometheus_query.side_effect = fail_candidate
        code, receipt = self.automatic_main()
        self.assertEqual((code, receipt["status"]), (1, "REVERSED"))
        self.latest.return_value = receipt | {"artifact_id": 201, "artifact_created_at": OLD_RECEIPT_TIME}
        self.prometheus_query.side_effect = monitor
        packet = packet_for("auto-promote") | {"source_sha": "4" * 40, "candidate_image": OTHER_BASELINE}
        result = self.result("auto-promote") | control.evidence_binding(packet) | {"run_id": 101}
        control.execute("auto-promote", packet, self.live, result, writer=self.writer)
        self.assertEqual(result["incumbent_receipt"], {"run_id": 100, "artifact_id": 201})
        self.assertEqual(result["serving_image"], OTHER_BASELINE)

    def test_resource_version_race_is_distinct_from_receipt_mismatch(self):
        before = control.state(self.live)
        self.fake.target["metadata"]["resourceVersion"] = "12"
        with self.assertRaisesRegex(helper.Refused, "state_changed_while_verifying"):
            control.verify_incumbent(self.live, before, self.latest.return_value)

    def test_failed_incumbent_query_refuses_with_unavailable_reason(self):
        self.prometheus_query.side_effect = OSError("query failed")
        code, receipt = self.automatic_main()
        self.assertEqual((code, receipt["reason"]), (1, "production_request_guard_telemetry_unavailable"))
        self.assertEqual(live_patches(self.fake), [])

    def test_partial_incumbent_coverage_refuses_before_a_live_write(self):
        self.prometheus_query.side_effect = lambda query, end: prometheus_result(query, end, missing_pod="prod-omi-pusher-candidate-two")
        code, receipt = self.automatic_main()
        self.assertEqual((code, receipt["reason"]), (1, "production_request_guard_telemetry_unavailable"))
        self.assertEqual(live_patches(self.fake), [])

    def test_partial_candidate_coverage_restores_incumbent(self):
        for missing in ({"missing_pod": "prod-omi-pusher-candidate-two"},
                        {"missing_latency": "prod-omi-pusher-candidate-two"},
                        {"missing_bucket": "prod-omi-pusher-candidate-two"}):
            with self.subTest(missing=missing):
                self.fake.requests.clear()

                def monitor(query, end):
                    candidate = control.image_of(self.fake.deployment(), control.TARGET) == CANDIDATE
                    return prometheus_result(query, end, **(missing if candidate else {}))

                self.prometheus_query.side_effect = monitor
                code, receipt = self.automatic_main()
                self.assertEqual((code, receipt["status"]), (1, "REVERSED"))
                self.assertEqual(receipt["post_write_failure"], "production_request_guard_telemetry_unavailable")
                self.assertEqual(receipt["serving_image"], BASELINE)

    def test_missing_candidate_telemetry_restores_incumbent(self):
        def monitor(query, end):
            candidate = control.image_of(self.fake.deployment(), control.TARGET) == CANDIDATE
            return prometheus_result(query, end, empty=candidate)

        self.prometheus_query.side_effect = monitor
        code, receipt = self.automatic_main()
        self.assertEqual((code, receipt["status"]), (1, "REVERSED"))
        self.assertEqual(receipt["reason"], "PRODUCTION_REQUEST_GUARD_UNPROVEN_REVERSED")
        self.assertEqual(receipt["post_write_failure"], "production_request_guard_no_rows")
        self.assertEqual(receipt["request_guard"]["incumbent_image"], BASELINE)
        self.assertGreater(receipt["request_guard"]["incumbent"]["requests"], 0)
        self.assertEqual(receipt["serving_image"], BASELINE)

    def test_baseline_comparison_cannot_include_a_previous_deployment(self):
        self.latest.return_value["artifact_created_at"] = "2099-01-01T00:00:00Z"
        code, receipt = self.automatic_main()
        self.assertEqual((code, receipt["reason"]), (1, "production_request_guard_incumbent_window_not_ready"))
        self.assertEqual(live_patches(self.fake), [])

    def test_recent_verified_automatic_window_can_back_the_next_promotion(self):
        now = 1_800_000_000
        prior_window_start = now - control.request_guard.SETTLE_SECONDS - control.request_guard.WINDOW_SECONDS
        self.latest.return_value.update(
            status="PASS", mode="auto-promote", artifact_created_at="2099-01-01T00:00:00Z",
            request_guard={"verdict": "PASS", "candidate": {"start": prior_window_start}},
        )
        with patch.object(control.time, "time", return_value=now):
            code, receipt = self.automatic_main()
        self.assertEqual((code, receipt["status"]), (0, "PASS"))
        self.assertEqual(receipt["request_guard"]["incumbent"]["start"], prior_window_start)

    def test_rollback_refuses_if_promotion_evidence_or_live_custody_changed(self):
        forward = self.result("promote")
        control.execute("promote", self.promote_packet(), self.live, forward, writer=self.writer)
        self.fake.requests.clear()
        promotion = self.rollback_evidence(forward)
        latest = promotion | {"artifact_id": 200}
        self.latest.return_value = latest
        for field, value, reason in (
            ("run_id", 99, "protected_run_receipt_refused"),
            ("status", "REVERSED", "protected_run_receipt_refused"),
            ("mode", "preview", "protected_promotion_mismatch"),
            ("candidate_image", OTHER_BASELINE, "protected_promotion_mismatch"),
            ("dependencies_sha256", "f" * 64, "protected_promotion_state_changed"),
            ("serving_template_sha256", "f" * 64, "protected_promotion_state_changed"),
        ):
            with (
                self.subTest(field=field),
                patch.dict(promotion, {field: value}),
                self.assertRaisesRegex(helper.Refused, reason),
            ):
                control.execute("rollback", packet_for("rollback"), self.live, self.result("rollback"), writer=self.writer)
        for field, value in (
            ("serving_deployment_uid", "replacement-uid"),
            ("namespace_uid", "replacement-namespace"),
            ("serving_template_sha256", "f" * 64),
        ):
            with (
                self.subTest(field=field),
                patch.dict(latest, {field: value}),
                self.assertRaisesRegex(helper.Refused, "serving_receipt_live_mismatch"),
            ):
                control.execute("rollback", packet_for("rollback"), self.live, self.result("rollback"), writer=self.writer)
        self.assertFalse(any(ops and ops[0]["op"] == "test" for _, ops in self.fake.requests))

    def test_promote_and_canary_refuse_when_the_effective_environment_differs(self):
        self.environment.side_effect = helper.Refused("effective_environment_differs")
        for mode in ("canary", "promote"):
            with self.subTest(mode=mode):
                packet = packet_for(mode)
                with self.assertRaisesRegex(helper.Refused, "effective_environment_differs"):
                    control.execute(mode, packet, self.live, self.result(mode), writer=self.writer if mode == "promote" else None)
        self.assertEqual(live_patches(self.fake), [])

    def test_refused_inverse_makes_one_fresh_reverse_and_verifies_the_baseline(self):
        self.refuse()
        result = self.result("promote")
        with self.assertRaises(control.Reversed):
            control.execute("promote", self.promote_packet(), self.live, result, writer=self.writer)
        forward, reverse = live_patches(self.fake)
        self.assertEqual(forward[-1]["value"], CANDIDATE)
        # Fresh preconditions: same UID, the post-move resourceVersion, the pusher
        # container and the candidate image, then the one replace to the baseline.
        self.assertEqual(
            reverse,
            [
                {"op": "test", "path": "/metadata/uid", "value": "deploy-uid"},
                {"op": "test", "path": "/metadata/resourceVersion", "value": "12"},
                {"op": "test", "path": "/spec/template/spec/containers/1/name", "value": "pusher"},
                {"op": "test", "path": "/spec/template/spec/containers/1/image", "value": CANDIDATE},
                {"op": "replace", "path": "/spec/template/spec/containers/1/image", "value": BASELINE},
            ],
        )
        self.assertEqual(helper.current_image(self.fake.target), BASELINE)
        self.assertEqual(result["reason"], "REFUSED_INVERSE_REVERSED")
        self.assertEqual(result["reverse_patch"], "succeeded")
        self.assertEqual(result["live_inverse_server_dry_run"], "REFUSED")
        self.assertEqual(result["serving_image"], BASELINE)
        self.assertEqual(self.ready.call_args.args[2], BASELINE)
        self.status_report.assert_called_with(strict=True)

    def test_refused_reverse_holds_and_makes_no_further_patches(self):
        self.refuse(reverse_live=True)
        result = self.result("promote")
        with self.assertRaises(control.Hold):
            control.execute("promote", self.promote_packet(), self.live, result, writer=self.writer)
        self.assertEqual(result["reason"], "REFUSED_INVERSE")
        self.assertEqual(result["stage"], "hold")
        self.assertEqual(result["hold_stage"], "reverse_patch_failed")
        self.assertEqual(result["reverse_patch"], "rejected")
        self.assertEqual(result["serving_image_observed"], CANDIDATE)
        self.assertEqual((result["deployment_uid_before"], result["deployment_uid_observed"]), ("deploy-uid", "deploy-uid"))
        self.assertIn("--to-revision=<that verified revision>", result["manual_restore_path"])
        self.assertIn("never an unpinned undo", result["manual_restore_path"])
        self.assertEqual(helper.current_image(self.fake.target), CANDIDATE)
        # The forward patch and exactly one reverse attempt; nothing after it.
        self.assertEqual([ops[-1]["value"] for ops in live_patches(self.fake)], [CANDIDATE, BASELINE])
        self.assertEqual(len([dry for dry, ops in self.fake.requests if not dry]), 2)
        self.status_report.assert_called_once_with(strict=False)

    def test_unverified_reverse_serving_holds_without_another_patch(self):
        self.refuse()

        def ready(_live, deployment, image, **_kwargs):
            if live_patches(self.fake):
                raise helper.Refused("pusher_replica_replacement_incomplete")
            return {"deployment_uid": "deploy-uid", "generation": 3, "ready_replicas": 3}

        self.ready.side_effect = ready
        result = self.result("promote")
        with self.assertRaises(control.Hold):
            control.execute("promote", self.promote_packet(), self.live, result, writer=self.writer)
        self.assertEqual((result["reason"], result["hold_stage"]), ("REFUSED_INVERSE", "reverse_serving_unverified"))
        self.assertEqual(result["reverse_patch"], "succeeded")
        self.assertEqual(result["serving_image_observed"], BASELINE)
        self.assertEqual(len(live_patches(self.fake)), 2)

    def test_reverse_refuses_to_patch_when_the_object_changed_after_the_move(self):
        self.refuse()
        original = self.fake.call

        def call(*args, **kwargs):
            value = original(*args, **kwargs)
            if "--dry-run=none" in args:
                self.fake.target = copy.deepcopy(self.fake.target)
                self.fake.target["metadata"]["uid"] = "replaced-uid"
            return value

        self.fake.call = call
        result = self.result("promote")
        with self.assertRaises(control.Hold):
            control.execute("promote", self.promote_packet(), self.live, result, writer=self.writer)
        self.assertEqual((result["reason"], result["hold_stage"]), ("UNCERTAIN_AFTER_WRITE", "post_write_state_unexpected"))
        self.assertEqual(result["reverse_patch"], "rejected_on_preconditions")
        self.assertEqual((result["deployment_uid_before"], result["deployment_uid_observed"]), ("deploy-uid", "replaced-uid"))
        self.assertEqual(len(live_patches(self.fake)), 1)

    def fail_reads_after_write(self, *, failures):
        """Inject TimeoutExpired on the next `failures` Deployment reads after the live write."""
        original_get, original_call = self.fake.get, self.fake.call
        state = {"written": False, "left": failures}

        def call(*args, **kwargs):
            value = original_call(*args, **kwargs)
            state["written"] = state["written"] or "--dry-run=none" in args
            return value

        def get(resource, name=None, **kwargs):
            if resource == "deployment.apps" and state["written"] and state["left"]:
                state["left"] -= 1
                raise subprocess.TimeoutExpired(["kubectl", "get"], 30)
            return original_get(resource, name, **kwargs)

        self.fake.call, self.fake.get = call, get

    def test_timeout_at_the_post_write_read_recovers_with_the_one_reverse(self):
        self.fail_reads_after_write(failures=1)
        result = self.result("promote")
        with self.assertRaises(control.Reversed):
            control.execute("promote", self.promote_packet(), self.live, result, writer=self.writer)
        self.assertEqual(result["reason"], "UNCERTAIN_AFTER_WRITE_REVERSED")
        self.assertEqual(result["post_write_failure"], "unexpected_TimeoutExpired")
        self.assertEqual(result["reverse_patch"], "succeeded")
        self.assertEqual([ops[-1]["value"] for ops in live_patches(self.fake)], [CANDIDATE, BASELINE])
        self.assertEqual(helper.current_image(self.fake.target), BASELINE)

    def test_unreadable_state_after_the_write_holds_without_a_reverse(self):
        self.fail_reads_after_write(failures=10)
        result = self.result("promote")
        with self.assertRaises(control.Hold):
            control.execute("promote", self.promote_packet(), self.live, result, writer=self.writer)
        self.assertEqual((result["reason"], result["hold_stage"]), ("UNCERTAIN_AFTER_WRITE", "post_write_state_unread"))
        self.assertEqual((result["reverse_patch"], result["deployment_uid_observed"]), ("not_attempted", "unread"))
        self.assertEqual(len(live_patches(self.fake)), 1)

    def test_timeout_at_the_inverse_probe_recovers_with_the_one_reverse(self):
        def admit(_old, ops, dry):
            if dry and ops[3]["value"] == CANDIDATE and ops[4]["value"] == BASELINE:
                raise subprocess.TimeoutExpired(["kubectl", "patch"], 120)
            return None

        self.fake.admit = admit
        result = self.result("promote")
        with self.assertRaises(control.Reversed):
            control.execute("promote", self.promote_packet(), self.live, result, writer=self.writer)
        self.assertEqual(result["reason"], "UNCERTAIN_AFTER_WRITE_REVERSED")
        self.assertEqual(result["live_inverse_server_dry_run"], "UNPROVEN")
        self.assertEqual([ops[-1]["value"] for ops in live_patches(self.fake)], [CANDIDATE, BASELINE])

    def test_a_forward_patch_error_holds_when_the_write_did_not_land(self):
        def admit(_old, ops, dry):
            if not dry:
                raise subprocess.TimeoutExpired(["kubectl", "patch"], 120)
            return None

        self.fake.admit = admit
        result = self.result("promote")
        with self.assertRaises(control.Hold):
            control.execute("promote", self.promote_packet(), self.live, result, writer=self.writer)
        self.assertEqual((result["reason"], result["hold_stage"]), ("UNCERTAIN_AFTER_WRITE", "post_write_state_unexpected"))
        self.assertEqual(result["serving_image_observed"], BASELINE)
        self.assertEqual(len(live_patches(self.fake)), 1)

    def test_canary_verifies_the_recorded_inverse_and_never_writes(self):
        packet = packet_for("canary")
        result = self.result("canary")
        control.execute("canary", packet, self.live, result)
        self.assertEqual(result["canary_inverse_receipt"], "PASS")
        self.assertEqual(result["effective_environment"], "equal")
        self.preview.assert_called_once()
        self.assertEqual(helper.current_image(self.fake.target), BASELINE)
        self.assertTrue(all(dry for dry, _ in self.fake.requests))
        self.assertEqual(live_patches(self.fake), [])

    def test_read_only_modes_skip_the_deploy_status_gate(self):
        for mode in ("preview", "canary"):
            control.execute(mode, packet_for(mode), self.live, self.result(mode))
        self.status_report.assert_not_called()

    def test_success_paths_run_strict_deploy_status_gate_after_readiness(self):
        order = []
        ready = self.ready.side_effect
        self.ready.side_effect = lambda *args, **kwargs: order.append("ready") or ready(*args, **kwargs)
        self.status_report.side_effect = lambda **kwargs: order.append(("report", kwargs))
        forward = self.result("promote")
        control.execute("promote", self.promote_packet(), self.live, forward, writer=self.writer)
        self.assertEqual(order[-2:], ["ready", ("report", {"strict": True})])
        self.assertEqual(forward["deploy_status_report"], "PASS")

    def test_failing_deploy_status_report_fails_the_success_path(self):
        result = self.result("promote")
        self.status_report.side_effect = REAL_STATUS_REPORT
        with patch.object(control.subprocess, "run", return_value=SimpleNamespace(returncode=1)) as report:
            with self.assertRaises(control.Hold):
                control.execute("promote", self.promote_packet(), self.live, result, writer=self.writer)
        self.assertEqual(report.call_args_list[0].args[0], control.STATUS_REPORT)
        self.assertEqual(result["post_write_failure"], "deploy_status_report_failed")
        self.assertEqual((result["reason"], result["hold_stage"]), ("UNCERTAIN_AFTER_WRITE", "forward_serving_unverified"))
        self.assertNotIn("serving_image", result)
        # The single rollout wait is spent: no reverse after a failed forward verification.
        self.assertEqual(len(live_patches(self.fake)), 1)

    def test_failed_rollout_runs_diagnostic_report_and_stays_failed(self):
        def rollout(args, reason, **_kwargs):
            if reason == "rollout_unconfirmed":
                raise helper.Refused(reason)
            return ""

        self.command.side_effect = rollout
        result = self.result("promote")
        with self.assertRaises(control.Hold):
            control.execute("promote", self.promote_packet(), self.live, result, writer=self.writer)
        self.assertEqual(result["post_write_failure"], "rollout_unconfirmed")
        self.assertEqual(self.status_report.call_args_list, [unittest.mock.call(strict=False)] * 2)
        self.assertEqual(len(live_patches(self.fake)), 1)

    def replace_during_rollout(self, *, on_image):
        """A different Deployment object (new UID) appears while the rollout of `on_image` is awaited."""
        def rollout(args, reason, **_kwargs):
            if reason == "rollout_unconfirmed" and helper.current_image(self.fake.target) == on_image:
                self.fake.target = copy.deepcopy(self.fake.target)
                self.fake.target["metadata"]["uid"] = "replacement-uid"
            return ""

        self.command.side_effect = rollout

    def test_forward_serving_refuses_a_replacement_deployment(self):
        self.replace_during_rollout(on_image=CANDIDATE)
        result = self.result("promote")
        with self.assertRaises(control.Hold):
            control.execute("promote", self.promote_packet(), self.live, result, writer=self.writer)
        self.assertEqual(result["post_write_failure"], "deployment_replaced_after_patch")
        self.assertEqual((result["deployment_uid_observed"], result["patched_deployment_uid"]), ("replacement-uid", "deploy-uid"))
        self.assertNotIn("serving_image", result)
        self.assertEqual(len(live_patches(self.fake)), 1)

    def test_reverse_serving_refuses_a_replacement_deployment(self):
        self.refuse()
        self.replace_during_rollout(on_image=BASELINE)
        result = self.result("promote")
        with self.assertRaises(control.Hold):
            control.execute("promote", self.promote_packet(), self.live, result, writer=self.writer)
        self.assertEqual((result["reason"], result["hold_stage"]), ("REFUSED_INVERSE", "reverse_serving_unverified"))
        self.assertEqual(result["reverse_refusal"], "deployment_replaced_after_patch")
        self.assertEqual(result["reverse_patch"], "succeeded")
        self.assertEqual(result["deployment_uid_observed"], "replacement-uid")
        self.assertNotIn("serving_image", result)

    def test_success_binds_the_patched_deployment_uid(self):
        result = self.result("promote")
        control.execute("promote", self.promote_packet(), self.live, result, writer=self.writer)
        self.assertEqual(result["patched_deployment_uid"], "deploy-uid")
        self.assertEqual(result["serving_deployment_uid"], "deploy-uid")

    def test_serving_identity_with_another_uid_is_refused(self):
        ready = self.ready.side_effect
        self.ready.side_effect = lambda *args, **kwargs: ready(*args, **kwargs) | {"deployment_uid": "replacement-uid"}
        result = self.result("promote")
        with self.assertRaises(control.Hold):
            control.execute("promote", self.promote_packet(), self.live, result, writer=self.writer)
        self.assertEqual(result["post_write_failure"], "deployment_replaced_after_patch")

    def test_every_live_patch_is_preceded_by_a_durable_marker(self):
        self.refuse()
        seen = []
        original = self.fake.call

        def call(*args, **kwargs):
            if "--dry-run=none" in args:
                seen.append(self.marker.read_text(encoding="utf-8").count("\n"))
            return original(*args, **kwargs)

        self.fake.call = call
        with self.assertRaises(control.Reversed):
            control.execute("promote", self.promote_packet(), self.live, self.result("promote"), writer=self.writer)
        # One marker line already on disk before the forward patch, two before the reverse.
        self.assertEqual(seen, [1, 2])
        lines = [json.loads(line) for line in self.marker.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([line["desired"] for line in lines], [CANDIDATE, BASELINE])

    def test_an_unwritable_marker_refuses_before_any_live_patch(self):
        blocked = self.marker_dir / "not-a-directory"
        blocked.write_text("", encoding="utf-8")
        writer = control.LiveWriter(self.fake, blocked / "write-attempted")
        with self.assertRaisesRegex(helper.Refused, "write_marker_unavailable"):
            writer.patch_image(self.fake.deployment(), control.TARGET, BASELINE, CANDIDATE)
        self.assertEqual(live_patches(self.fake), [])

    def test_rollback_failure_after_its_write_holds(self):
        forward = self.result("promote")
        control.execute("promote", self.promote_packet(), self.live, forward, writer=self.writer)
        promotion = self.rollback_evidence(forward)
        self.latest.return_value = promotion | {"artifact_id": 200}
        self.fake.requests.clear()
        result = self.result("rollback")
        with patch.object(control, "verify_serving", side_effect=helper.Refused("rollout_unconfirmed")):
            with self.assertRaises(control.Hold):
                control.execute("rollback", packet_for("rollback"), self.live, result, writer=self.writer)
        self.assertEqual((result["reason"], result["hold_stage"]), ("UNCERTAIN_AFTER_WRITE", "rollback_unverified"))
        self.assertEqual(len(live_patches(self.fake)), 1)

    def test_even_a_matching_digest_requires_a_receipt(self):
        self.latest.side_effect = helper.Refused("serving_receipt_missing")
        with self.assertRaisesRegex(helper.Refused, "serving_receipt_missing"):
            control.execute("preview", self.packet, self.live, self.result("preview"))
        self.assertFalse(any(ops and ops[0]["op"] == "test" for _, ops in self.fake.requests))

    def test_live_mismatch_refuses_before_any_patch_even_with_newer_qualified_digest(self):
        self.latest.return_value["serving_image"] = OTHER_BASELINE
        with self.assertRaisesRegex(helper.Refused, "serving_receipt_live_mismatch"):
            control.execute("auto-promote", self.packet, self.live, self.result("auto-promote"), writer=self.writer)
        self.assertFalse(any(ops and ops[0]["op"] == "test" for _, ops in self.fake.requests))


def canary_dependencies(live):
    """What the canary producer records, for a canary that saw the same references as `live`."""
    digest = inverse_script.inventory_sha256(
        control.dependency_versions(control.ReadOnlyCluster(live), live.target), exclude=control.SHARED
    )
    full = "e" * 64  # The canary's own full inventory (isolated ConfigMap included), stable throughout.
    return {
        "names": [["configmap", f"prod-omi-backend-config-canary-{CANARY_RUN}"], ["secret", "backend-secrets"]],
        "runtime_config_map": f"prod-omi-backend-config-canary-{CANARY_RUN}",
        "prestart_sha256": full,
        "startup_sha256": full,
        "probe_sha256": full,
        "shared_sha256": digest,
        "stable": True,
    }


def canary_artifacts(live=None):
    live = live or FakeLive()
    dependencies = canary_dependencies(live)
    return {
        "evidence": {"status": "PASS", "fixture": "canonical"},
        "deployment_receipt": {
            "run_id": CANARY_RUN,
            "source_sha": SOURCE,
            "image": {"repository": REPO, "digest": DIGEST},
            "config_sha256": config_fingerprint(live.config_map, expected_name="prod-omi-backend-config"),
            "live_identity": {"deployment_uid": "canary-uid"},
        },
        "semantic_receipt": {"status": "PASS"},
        "inverse_receipt": {
            "schema": 1,
            "status": "PASS",
            "run_id": CANARY_RUN,
            "workflow_sha": CANARY_WORKFLOW_SHA,
            "source_sha": SOURCE,
            "mode": "canary_only",
            "candidate_image": CANDIDATE,
            "baseline_image": BASELINE,
            "dry_run": "server",
            "live_deployment": {
                "name": control.TARGET,
                "uid": "deploy-uid",
                "template_sha256": inverse_script.template_sha256(live.target),
            },
            "template_parity": {
                "live_deployment": control.TARGET,
                "canary_deployment": f"prod-omi-pusher-canary-{CANARY_RUN}",
                "excluded": list(inverse_script.PARITY_EXCLUDED),
                "normalized": list(inverse_script.PARITY_NORMALIZED),
                "classes": {name: "equal" for name in control.PARITY_CLASSES},
            },
            "deployment": {
                "namespace": control.NAMESPACE,
                "name": f"prod-omi-pusher-canary-{CANARY_RUN}",
                "uid": "canary-uid",
                "resourceVersion": "7",
                "image": CANDIDATE,
            },
            "preconditions": {
                "uid": "canary-uid",
                "resourceVersion": "7",
                "container": "pusher",
                "image": CANDIDATE,
            },
            "admitted_image": BASELINE,
            "dependencies": dependencies,
        },
    }


class EvidenceGateTest(unittest.TestCase):
    def setUp(self):
        self.packet = packet_for("promote")
        self.result = {"workflow_sha": WORKFLOW_SHA, "run_id": 100, **control.evidence_binding(self.packet)}
        self.metadata = run_metadata(CANARY_RUN, head_sha=CANARY_WORKFLOW_SHA)

    def canary_mocks(self, artifacts, *, validation=None, approved=("Git-on-my-level",)):
        return (
            patch.object(control, "workflow_run_metadata", return_value=self.metadata),
            patch.object(control, "download_canary", return_value=artifacts),
            patch.object(control, "_validate_canary", return_value=validation),
            patch.object(control, "run_approvals", return_value=list(approved)),
            patch.object(control, "accepted_workflow_revision"),
        )

    def test_check_canary_binds_run_evidence_approval_and_recorded_inverse(self):
        artifacts = canary_artifacts()
        fetch, download, validate, approvals_, revision = self.canary_mocks(artifacts)
        with fetch as fetched, download, validate as validated, approvals_ as approved, revision as accepted:
            self.assertIs(control.check_canary(self.packet, self.result, {"deployment": "qualified"}), artifacts)
        fetched.assert_called_once_with(CANARY_RUN, control.PROMOTION_WORKFLOW)
        accepted.assert_called_once_with(CANARY_WORKFLOW_SHA, WORKFLOW_SHA)
        approved.assert_called_once_with(CANARY_RUN)
        self.assertEqual(validated.call_args.kwargs["expected_canary_workflow_sha"], CANARY_WORKFLOW_SHA)
        self.assertEqual(self.result["canary_run_id"], CANARY_RUN)
        self.assertEqual(self.result["canary_workflow_sha"], CANARY_WORKFLOW_SHA)
        self.assertEqual(self.result["approvals"], {"canary": ["Git-on-my-level"]})
        self.assertEqual(self.result["canary_inverse_receipt"], "PASS")

    def test_check_canary_refuses_each_unbound_path(self):
        cases = (
            ("wrong-image", "wrong_canary_image"),
            ("wrong-source", "canary_source_sha_mismatch"),
            ("noncanonical-evidence", "canonical_canary_refused"),
            ("wrong-inverse", "canary_inverse_receipt_refused"),
            ("wrong-inverse-mode", "canary_inverse_receipt_refused"),
            ("wrong-inverse-workflow", "canary_inverse_receipt_refused"),
            ("missing-parity", "canary_inverse_receipt_refused"),
            ("missing-catch-all", "canary_inverse_receipt_refused"),
            ("missing-live-binding", "canary_inverse_receipt_refused"),
            ("unstable-dependencies", "canary_inverse_receipt_refused"),
            ("unprobed-dependencies", "canary_inverse_receipt_refused"),
            ("started-before-snapshot", "canary_inverse_receipt_refused"),
            ("runtime-config-map-unbound", "canary_inverse_receipt_refused"),
        )
        for case, reason in cases:
            with self.subTest(case=case):
                artifacts = canary_artifacts()
                inverse = artifacts["inverse_receipt"]
                validation = None
                if case == "wrong-image":
                    artifacts["deployment_receipt"]["image"]["digest"] = "sha256:" + "f" * 64
                elif case == "wrong-source":
                    artifacts["deployment_receipt"]["source_sha"] = "f" * 40
                elif case == "noncanonical-evidence":
                    validation = ["canary_digest_mismatch"]
                elif case == "wrong-inverse-mode":
                    inverse["mode"] = "deploy"
                elif case == "wrong-inverse-workflow":
                    inverse["workflow_sha"] = WORKFLOW_SHA
                elif case == "missing-parity":
                    inverse["template_parity"]["classes"]["container_env"] = "unknown"
                elif case == "missing-catch-all":
                    del inverse["template_parity"]["classes"]["other_template_fields"]
                elif case == "missing-live-binding":
                    del inverse["live_deployment"]
                elif case == "unstable-dependencies":
                    inverse["dependencies"]["probe_sha256"] = "f" * 64
                elif case == "unprobed-dependencies":
                    inverse["dependencies"].update(probe_sha256=None, stable=False)
                elif case == "started-before-snapshot":
                    inverse["dependencies"]["prestart_sha256"] = "f" * 64
                elif case == "runtime-config-map-unbound":
                    inverse["dependencies"]["names"] = [["secret", "backend-secrets"]]
                else:
                    inverse["preconditions"]["container"] = "listener"
                mocks = self.canary_mocks(artifacts, validation=validation)
                with mocks[0], mocks[1], mocks[2], mocks[3], mocks[4], self.assertRaisesRegex(helper.Refused, reason):
                    control.check_canary(self.packet, self.result, {"deployment": "qualified"})

    def test_check_canary_refuses_without_a_prod_approval_or_at_a_changed_revision(self):
        for failure, reason in (
            ("run_approvals", "prod_environment_approval_missing"),
            ("accepted_workflow_revision", "evidence_workflow_revision_changed"),
        ):
            with self.subTest(failure=failure):
                mocks = self.canary_mocks(canary_artifacts())
                with mocks[0], mocks[1], mocks[2], mocks[3], mocks[4], patch.object(
                    control, failure, side_effect=helper.Refused(reason)
                ), self.assertRaisesRegex(helper.Refused, reason):
                    control.check_canary(self.packet, self.result, {"deployment": "qualified"})

    def produce_preview_receipt(self):
        """Run the real preview producer (main) end to end on the cluster fake."""
        fake = FakeLive()
        packet = packet_for("preview")
        env = {
            "IMAGE_ONLY_MODE": "preview",
            "GITHUB_WORKFLOW_SHA": WORKFLOW_SHA,
            "GITHUB_RUN_ID": str(PREVIEW_RUN),
            "PUSHER_IMAGE_ONLY_EVIDENCE": json.dumps(packet),
            "SOURCE_SHA": SOURCE,
            "QUALIFICATION_RUN_ID": "10",
            "REQUESTED_DIGEST": DIGEST,
            "KUBECONFIG": "live-kubeconfig",
            "LIVE_CONTEXT": "live",
        }
        with (
            patch.dict(os.environ, env),
            patch.object(control, "workflow_run_metadata", return_value=run_metadata(PREVIEW_RUN, status="in_progress")),
            patch.object(control, "run_approvals", return_value=["Git-on-my-level"]),
            patch.object(control, "check_qualification", return_value={"qualified": True}),
            patch.object(control, "run", return_value=""),
            patch.object(control, "Cluster", return_value=fake),
            patch.object(control, "latest_serving_receipt", return_value={
                "run_id": 99,
                "artifact_id": 199,
                "mode": "promote",
                "serving_image": BASELINE,
                "serving_deployment_uid": "deploy-uid",
                "namespace_uid": "ns-uid",
                "serving_template_sha256": control.template_sha256(fake.target),
            }),
            patch.object(control, "verify_ready"),
            patch("builtins.print") as output,
        ):
            self.assertEqual(control.main(), 0)
        return json.loads(output.call_args.args[0])

    def consume(self, receipt, *, head_sha=WORKFLOW_SHA):
        def download(args, reason):
            self.assertEqual((args[:3], reason), (["gh", "run", "download"], "protected_run_receipt_unavailable"))
            (Path(args[args.index("--dir") + 1]) / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
            return ""

        with (
            patch.object(control, "workflow_run_metadata", return_value=run_metadata(PREVIEW_RUN, head_sha=head_sha)) as fetch,
            patch.object(control, "run_approvals", return_value=["Git-on-my-level"]),
            patch.object(control, "accepted_workflow_revision") as accepted,
            patch.object(control, "run", side_effect=download),
        ):
            preview = control.check_reviewed_preview(self.packet, self.result)
        fetch.assert_called_once_with(PREVIEW_RUN, control.PROMOTION_WORKFLOW)
        accepted.assert_called_once_with(head_sha, WORKFLOW_SHA)
        return preview

    def test_promote_consumes_the_real_preview_producer_receipt(self):
        receipt = self.produce_preview_receipt()
        self.assertNotIn("proof_id", receipt)
        self.assertNotIn("release_approval", receipt)
        self.assertEqual(receipt["approvals"], {"current": ["Git-on-my-level"]})
        preview = self.consume(receipt)
        self.assertEqual(preview["live_baseline"], ["deploy-uid", "11"])
        self.assertEqual(self.result["approvals"], {"preview": ["Git-on-my-level"]})
        self.assertEqual(self.result["reviewed_preview_run_id"], PREVIEW_RUN)

    def test_reviewed_preview_refuses_an_unbound_or_incomplete_receipt(self):
        receipt = self.produce_preview_receipt()
        for overrides, reason in (
            ({"live_baseline_server_dry_run": "REFUSED"}, "reviewed_forward_preview_missing"),
            ({"binding_sha256": "f" * 64}, "reviewed_forward_preview_missing"),
            ({"candidate_image": f"{REPO}@sha256:" + "f" * 64}, "reviewed_forward_preview_missing"),
            ({"workflow_sha": "c" * 40}, "reviewed_forward_preview_missing"),
            ({"mode": "canary"}, "reviewed_forward_preview_missing"),
            ({"run_id": PREVIEW_RUN + 1}, "protected_run_receipt_refused"),
        ):
            with self.subTest(overrides=overrides), self.assertRaisesRegex(helper.Refused, reason):
                self.consume(receipt | overrides)

    def test_validate_packet_requires_exact_ids_only_shape_and_binds_dispatch_at_runtime(self):
        dispatch = {"id": 100, "status": "in_progress", "conclusion": None}
        with patch.object(control, "workflow_run_metadata", return_value=dispatch) as fetch:
            control.validate_packet(self.packet, "promote", WORKFLOW_SHA, 100)
            control.validate_packet(packet_for("rollback"), "rollback", WORKFLOW_SHA, 101)
        fetch.assert_called_with(101, control.PROMOTION_WORKFLOW, expected_sha=WORKFLOW_SHA, require_success=False)

        mutations = (
            ("run_id", lambda packet: packet.update(run_id=100)),
            ("mode", lambda packet: packet.update(mode="preview")),
            ("schema", lambda packet: packet.update(schema=1)),
            ("candidate_image", lambda packet: packet.update(candidate_image=BASELINE)),
            ("release_approval", lambda packet: packet.update(release_approval="release-approval")),
            ("review_id", lambda packet: packet["reviewed_preview"].update(review_id="review-41")),
            ("preservation_review", lambda packet: packet["canary"].update(preservation_review={"id": "x"})),
            ("canary_workflow_sha", lambda packet: packet["canary"].update(workflow_sha="d" * 40)),
            ("self_reference", lambda packet: packet["canary"].update(run_id=100)),
            ("same_preview_and_canary", lambda packet: packet["canary"].update(run_id=PREVIEW_RUN)),
            ("missing_canary", lambda packet: packet.pop("canary")),
        )
        for name, mutate in mutations:
            with self.subTest(mutation=name):
                packet = json.loads(json.dumps(self.packet))
                mutate(packet)
                with patch.object(control, "workflow_run_metadata", return_value=dispatch), self.assertRaises(helper.Refused):
                    control.validate_packet(packet, "promote", WORKFLOW_SHA, 100)

    def test_rollback_packet_requires_protected_promotion_for_any_digest(self):
        prior = OTHER_BASELINE
        packet = packet_for("rollback") | {"prior_image": prior}
        packet.pop("promotion")
        with patch.object(control, "workflow_run_metadata", return_value={"status": "in_progress"}) as fetch:
            with self.assertRaisesRegex(helper.Refused, "protected_evidence_mismatch"):
                control.validate_packet(packet, "rollback", WORKFLOW_SHA, 100)
            fetch.assert_not_called()
            packet["promotion"] = {"run_id": 99}
            control.validate_packet(packet, "rollback", WORKFLOW_SHA, 100)
            control.validate_packet(packet_for("preview") | {"prior_image": prior}, "preview", WORKFLOW_SHA, 100)
            with self.assertRaisesRegex(helper.Refused, "protected_evidence_mismatch"):
                control.validate_packet(packet | {"prior_image": CANDIDATE}, "rollback", WORKFLOW_SHA, 100)

    def metadata_answers(self, metadata, workflow_ids):
        def answer(args, reason):
            if reason == "evidence_workflow_unavailable":
                return str(workflow_ids[args[2].rsplit("/", 1)[1]])
            return json.dumps(metadata)

        return patch.object(control, "run", side_effect=answer)

    def test_workflow_run_metadata_accepts_the_push_qualifier_and_dispatched_promotions(self):
        # Shaped like run 45961874722: the automatic development qualifier on push to main.
        qualification = run_metadata(
            45961874722,
            workflow=control.QUALIFICATION_WORKFLOW,
            event="push",
            head_sha=SOURCE,
            workflow_id=220336364,
        )
        ids = {control.QUALIFICATION_WORKFLOW: 220336364, control.PROMOTION_WORKFLOW: 18}
        with self.metadata_answers(qualification, ids):
            self.assertEqual(
                control.workflow_run_metadata(45961874722, control.QUALIFICATION_WORKFLOW, expected_sha=SOURCE), qualification
            )
        with self.metadata_answers(qualification | {"run_attempt": 2}, ids):
            control.workflow_run_metadata(45961874722, control.QUALIFICATION_WORKFLOW, expected_sha=SOURCE)
        promotion = run_metadata(42)
        with self.metadata_answers(promotion, ids):
            self.assertEqual(control.workflow_run_metadata(42, control.PROMOTION_WORKFLOW, expected_sha=WORKFLOW_SHA), promotion)
            self.assertEqual(control.workflow_run_metadata(42, control.PROMOTION_WORKFLOW), promotion)

    def test_workflow_run_metadata_refuses_the_wrong_event_attempt_workflow_or_source(self):
        ids = {control.QUALIFICATION_WORKFLOW: 220336364, control.PROMOTION_WORKFLOW: 18}
        qualification = run_metadata(
            7, workflow=control.QUALIFICATION_WORKFLOW, event="push", head_sha=SOURCE, workflow_id=220336364
        )
        promotion = run_metadata(42)
        cases = (
            (qualification | {"event": "workflow_dispatch"}, control.QUALIFICATION_WORKFLOW, SOURCE),
            (qualification | {"path": ".github/workflows/gcp_backend_pusher.yml"}, control.QUALIFICATION_WORKFLOW, SOURCE),
            (qualification | {"head_branch": "feature"}, control.QUALIFICATION_WORKFLOW, SOURCE),
            (promotion | {"event": "push"}, control.PROMOTION_WORKFLOW, WORKFLOW_SHA),
            (promotion | {"run_attempt": 2}, control.PROMOTION_WORKFLOW, WORKFLOW_SHA),
            (promotion | {"head_sha": "b" * 40}, control.PROMOTION_WORKFLOW, WORKFLOW_SHA),
            (promotion | {"conclusion": "failure"}, control.PROMOTION_WORKFLOW, WORKFLOW_SHA),
            (promotion | {"workflow_id": 19}, control.PROMOTION_WORKFLOW, WORKFLOW_SHA),
            (promotion | {"head_repository": {"full_name": "other/repo"}}, control.PROMOTION_WORKFLOW, WORKFLOW_SHA),
        )
        for metadata, workflow, sha in cases:
            with self.subTest(metadata=metadata), self.metadata_answers(metadata, ids), self.assertRaises(helper.Refused):
                control.workflow_run_metadata(metadata["id"], workflow, expected_sha=sha)

    def test_run_approvals_resolves_prod_reviewers_from_the_api(self):
        def answer(value):
            return patch.object(control, "run", return_value=json.dumps(value))

        with answer(approvals(("approved", "prod", "Git-on-my-level"))) as call:
            self.assertEqual(control.run_approvals(42), ["Git-on-my-level"])
        self.assertEqual(call.call_args.args[0], ["gh", "api", f"repos/{control.REPO}/actions/runs/42/approvals"])
        for value in (
            [],
            approvals(("approved", "development", "Git-on-my-level")),
            approvals(("approved", "prod", "Git-on-my-level"), ("rejected", "prod", "someone")),
            {"message": "Not Found"},
        ):
            with self.subTest(value=value), answer(value), self.assertRaises(helper.Refused):
                control.run_approvals(42)

    def test_accepted_workflow_revision_requires_identical_evidence_controls(self):
        with patch.object(control, "run", return_value="") as call:
            control.accepted_workflow_revision(WORKFLOW_SHA, WORKFLOW_SHA)
            call.assert_not_called()
            control.accepted_workflow_revision(CANARY_WORKFLOW_SHA, WORKFLOW_SHA)
        ancestry, diff = (entry.args for entry in call.call_args_list)
        self.assertEqual(ancestry[0][-3:], ["--is-ancestor", CANARY_WORKFLOW_SHA, WORKFLOW_SHA])
        self.assertEqual(diff[0][-len(control.CONTROL_PATHS) - 1 :], ["--", *control.CONTROL_PATHS])
        self.assertIn(".github/scripts/pusher_canary_inverse.py", control.CONTROL_PATHS)

        def changed(args, reason):
            if "diff" in args:
                raise helper.Refused(reason)
            return ""

        with patch.object(control, "run", side_effect=changed), self.assertRaisesRegex(helper.Refused, "evidence_workflow_revision_changed"):
            control.accepted_workflow_revision(CANARY_WORKFLOW_SHA, WORKFLOW_SHA)

    def compare(self, fake, artifacts, result):
        live = control.ReadOnlyCluster(fake)
        control.check_effective_environment(live, artifacts, control.state(live), result)

    def test_effective_environment_compares_config_template_and_dependency_versions_redacted(self):
        fake = FakeLive()
        result = {}
        self.compare(fake, canary_artifacts(fake), result)
        self.assertEqual(
            result["effective_environment"],
            {
                "runtime_config_map": "equal",
                "pod_template": "equal",
                "dependency_versions": "equal",
                "live_template_since_canary": "equal",
            },
        )

    def test_effective_environment_refuses_each_difference_without_values(self):
        def config_changed(fake, _artifacts):
            fake.config_map["data"]["STT_SERVICE_MODELS"] = "private-value"

        def parity_differs(_fake, artifacts):
            artifacts["inverse_receipt"]["template_parity"]["classes"]["other_template_fields"] = "differs"

        def template_changed(fake, _artifacts):
            fake.target["spec"]["template"]["spec"]["hostNetwork"] = True

        def secret_rotated(fake, _artifacts):
            # Same Secret, new resourceVersion since the canary: a rotation between canary and promote.
            fake.secret_versions["backend-secrets"] = ["secret-uid", "3"]

        def secret_replaced(fake, _artifacts):
            fake.secret_versions["backend-secrets"] = ["new-secret-uid", "2"]

        for mutate, field in (
            (config_changed, "runtime_config_map"),
            (parity_differs, "pod_template"),
            (template_changed, "live_template_since_canary"),
            (secret_rotated, "dependency_versions"),
            (secret_replaced, "dependency_versions"),
        ):
            with self.subTest(field=field):
                fake = FakeLive()
                artifacts = canary_artifacts(fake)
                mutate(fake, artifacts)
                result = {}
                with self.assertRaisesRegex(helper.Refused, "effective_environment_differs"):
                    self.compare(fake, artifacts, result)
                self.assertEqual(result["effective_environment"][field], "differs")
                self.assertEqual({value for value in result["effective_environment"].values()} - {"equal", "differs"}, set())
                self.assertNotIn("private-value", json.dumps(result))
                self.assertNotIn("secret-uid", json.dumps(result))

    def test_check_qualification_requires_the_inverse_helper_in_the_qualified_revision(self):
        calls = []

        def git(args, reason):
            calls.append((args, reason))
            return ""

        metadata = run_metadata(10, workflow=control.QUALIFICATION_WORKFLOW, event="push", head_sha=SOURCE)
        with (
            patch.object(control, "workflow_run_metadata", return_value=metadata) as fetch,
            patch.object(control, "run", side_effect=git),
            patch.object(control, "check_provenance", return_value={"qualified": True}),
        ):
            self.assertEqual(control.check_qualification(self.packet, WORKFLOW_SHA), {"qualified": True})
        fetch.assert_called_once_with(10, control.QUALIFICATION_WORKFLOW, expected_sha=SOURCE)
        (args, reason), = calls
        self.assertEqual(reason, "qualification_predates_inverse_helper")
        self.assertEqual(args[3:], ["diff", "--quiet", SOURCE, WORKFLOW_SHA, "--", *inverse_script.INVERSE_HELPER_PATHS])

        def predates(args, reason):
            raise helper.Refused(reason)

        with (
            patch.object(control, "workflow_run_metadata", return_value=metadata),
            patch.object(control, "run", side_effect=predates),
            patch.object(control, "check_provenance") as provenance,
            self.assertRaisesRegex(helper.Refused, "qualification_predates_inverse_helper"),
        ):
            control.check_qualification(self.packet, WORKFLOW_SHA)
        provenance.assert_not_called()

    def test_download_receipt_binds_pass_status_and_run_id(self):
        def download(args, reason):
            self.assertEqual(reason, "protected_run_receipt_unavailable")
            target = Path(args[args.index("--dir") + 1]) / "receipt.json"
            target.write_text(json.dumps({"status": "PASS", "run_id": 42}), encoding="utf-8")
            return ""

        with patch.object(control, "run", side_effect=download):
            self.assertEqual(control.download_receipt(42), {"status": "PASS", "run_id": 42})

        def mismatched(args, _reason):
            (Path(args[args.index("--dir") + 1]) / "receipt.json").write_text(
                json.dumps({"status": "PASS", "run_id": 43}), encoding="utf-8"
            )
            return ""

        with patch.object(control, "run", side_effect=mismatched):
            with self.assertRaisesRegex(helper.Refused, "protected_run_receipt_refused"):
                control.download_receipt(42)

    def test_download_canary_reads_the_evidence_and_the_separate_inverse_artifact(self):
        names = []

        def download(args, _reason):
            artifact = args[args.index("-n") + 1]
            names.append(artifact)
            directory = Path(args[args.index("--dir") + 1])
            files = (
                ["pusher-prod-canary-inverse-receipt.json"]
                if artifact == control.INVERSE_ARTIFACT
                else ["pusher-prod-canary-evidence.json", "pusher-prod-canary-deployment-receipt.json", "pusher-prod-canary-semantic-probe.json"]
            )
            for name in files:
                (directory / name).write_text(json.dumps({"file": name}), encoding="utf-8")
            return ""

        with patch.object(control, "run", side_effect=download):
            artifacts = control.download_canary(42)
        self.assertEqual(names, [control.CANARY_ARTIFACT, control.INVERSE_ARTIFACT])
        self.assertEqual(artifacts["inverse_receipt"], {"file": "pusher-prod-canary-inverse-receipt.json"})
        self.assertEqual(set(artifacts), {"evidence", "deployment_receipt", "semantic_receipt", "inverse_receipt"})

    def test_check_capacity_accepts_proven_capacity_and_refuses_shortfall(self):
        class Cluster:
            def get(self, *_args, **_kwargs):
                return {"items": []}

            def call(self, *_args, **_kwargs):
                return {"items": []}

        with patch.object(control, "capacity_evidence", return_value=([], {})):
            control.check_capacity(Cluster(), {"live": "deployment"}, {"admitted": "deployment"})
        with patch.object(control, "capacity_evidence", return_value=(["insufficient_nodes"], {})):
            with self.assertRaisesRegex(helper.Refused, "live_preserved_template_has_insufficient_capacity"):
                control.check_capacity(Cluster(), {"live": "deployment"}, {"admitted": "deployment"})

    def test_verify_canary_cleanup_accepts_absence_and_refuses_leftovers(self):
        class Cluster:
            leftover = False

            def get(self, resource, name=None, **_kwargs):
                if resource == "pods":
                    items = [{"metadata": {"name": control.canary_target(42) + "-pod"}}] if self.leftover else []
                    return {"items": items}
                return {"leftover": True} if self.leftover and name == control.canary_target(42) else None

        cluster = Cluster()
        control.verify_canary_cleanup(cluster, 42)
        cluster.leftover = True
        with self.assertRaisesRegex(helper.Refused, "canary_cleanup_incomplete"):
            control.verify_canary_cleanup(cluster, 42)


class ServingReceiptTest(unittest.TestCase):
    def setUp(self):
        self.receipt = {
            "schema": 2,
            "mode": "promote",
            "stage": "complete",
            "status": "PASS",
            "run_id": 99,
            "workflow_sha": WORKFLOW_SHA,
            **control.evidence_binding(packet_for("promote")),
            "serving_image": CANDIDATE,
            "serving_template_sha256": "a" * 64,
            "live_inverse_server_dry_run": "PASS",
            "canary_inverse_receipt": "PASS",
            "deploy_status_report": "PASS",
            "live_write_attempted": True,
        }
        self.artifacts = [
            {"id": number, "name": control.RECEIPT_ARTIFACT, "created_at": f"2026-12-10T07:00:{number - 150:02d}Z",
             "expired": False, "workflow_run": {"id": number - 100, "head_branch": "main"}}
            for number in (198, 199, 201)
        ]
        self.helm_artifacts = []
        self.enterContext(patch.object(
            control, "run",
            side_effect=lambda args, reason, **kwargs: json.dumps({
                "artifacts": self.helm_artifacts if f"name={control.HELM_RECEIPT_ARTIFACT}" in args[2] else self.artifacts,
            }),
        ))
        self.metadata = self.enterContext(patch.object(
            control, "workflow_run_metadata", side_effect=run_metadata_for_lookup
        ))
        self.read = self.enterContext(patch.object(control, "read_serving_artifact", side_effect=self.read_artifact))
        self.approvals = self.enterContext(patch.object(control, "run_approvals", return_value=["release"]))

    def read_artifact(self, artifact_id, filename):
        self.assertEqual(filename, "receipt.json")
        if artifact_id == 201:
            return {"mode": "preview", "status": "PASS"}, False
        if artifact_id == 199:
            return self.receipt, True
        self.fail("A valid latest producer must not fall back to older evidence")

    def test_discovery_skips_read_only_preview_and_binds_latest_producer(self):
        self.assertEqual(control.latest_serving_receipt(102), self.receipt | {"artifact_id": 199, "artifact_created_at": "2026-12-10T07:00:49Z"})
        self.approvals.assert_called_once_with(99)
        self.metadata.assert_any_call(10, control.QUALIFICATION_WORKFLOW, expected_sha=SOURCE)

    def test_verified_automatic_reverse_becomes_latest_serving_evidence(self):
        self.receipt.update(mode="auto-promote", status="REVERSED", stage="reversed_after_write",
                            reverse_patch="succeeded", serving_image=BASELINE)
        self.assertEqual(control.latest_serving_receipt(102)["serving_image"], BASELINE)
        self.metadata.assert_any_call(99, control.PROMOTION_WORKFLOW, require_success=False, event="workflow_run")
        self.approvals.assert_not_called()

    def held_reverse(self):
        fake = FakeLive()
        live = control.ReadOnlyCluster(fake)
        before = control.state(live)
        uid = before["deployment"][0]
        baseline = self.receipt | {
            "run_id": 98, "mode": "auto-promote", "namespace_uid": before["namespace_uid"],
            "serving_deployment_uid": uid, "serving_template_sha256": before["template_sha256"],
            "serving_image": BASELINE,
            **control.evidence_binding(packet_for("auto-promote") | {
                "candidate_image": BASELINE, "prior_image": OTHER_BASELINE,
            }),
        }
        self.receipt.update(
            status="HOLD", stage="hold", mode="auto-promote", reason="UNCERTAIN_AFTER_WRITE",
            hold_stage="reverse_serving_unverified", reverse_patch="succeeded",
            deployment_uid_before=uid, patched_deployment_uid=uid, reverse_patched_deployment_uid=uid,
            deployment_uid_observed=uid, serving_image_observed=BASELINE, namespace_uid=before["namespace_uid"],
            incumbent_receipt={"run_id": 98, "artifact_id": 198},
        )
        for key in ("serving_image", "serving_template_sha256", "deploy_status_report"):
            del self.receipt[key]
        self.read.side_effect = lambda artifact_id, filename: (
            (baseline, True) if artifact_id == 198 else self.read_artifact(artifact_id, filename)
        )
        self.metadata.side_effect = lambda run_id, *args, **kwargs: run_metadata_for_lookup(
            run_id, *args, **kwargs
        ) | {"conclusion": "failure" if run_id == 99 else "success"}
        self.enterContext(patch.object(control, "verify_ready", return_value={
            "deployment_uid": uid, "generation": before["generation"], "ready_replicas": 3,
        }))
        self.report = self.enterContext(patch.object(control, "deploy_status_report"))
        return live, baseline

    def held_candidate(self):
        # Run 50051053541 completed forward verification before the SCA-8262 env roll.
        live, _ = self.held_reverse()
        container = live._cluster.target["spec"]["template"]["spec"]["containers"][1]
        container["env"] = [{"name": "EXISTING", "value": "1"}]
        before = control.state(live)
        self.receipt.pop("reverse_patched_deployment_uid")
        self.receipt.update(
            reason="PRODUCTION_REQUEST_GUARD_UNPROVEN",
            post_write_failure="production_request_guard_deployment_changed",
            request_guard={
                "verdict": "UNPROVEN", "incumbent_image": BASELINE,
                "incumbent": vars(control.request_guard.Observation(1, 2, 100000, 1, 0, 100000, 20)),
            },
            forward_server_dry_run="PASS", live_inverse_server_dry_run="PASS",
            hold_stage="reverse_preconditions_unproven", reverse_patch="rejected_on_preconditions",
            reverse_refusal="reverse_preconditions_changed", requested_image=CANDIDATE,
            serving_image_observed=CANDIDATE,
            hold_recovery={
                **self.receipt["incumbent_receipt"], "status": "REVERSED",
                "serving_image": BASELINE, "serving_deployment_uid": before["deployment"][0],
                "serving_template_sha256": before["template_sha256"], "deploy_status_report": "PASS",
            },
        )
        container["image"] = CANDIDATE
        container["env"].append({"name": "PINECONE_NEW_OWNER_PARTITION_FAMILIES", "value": "off"})
        return live

    def test_equal_slow_windows_on_held_digest_cannot_establish_prior_baseline(self):
        live = self.held_candidate()
        slow = control.request_guard.Observation(1, 2, 100000, 1, 0, 100000, 5000)
        candidate = control.request_guard.CandidateObservation(3, 4, 100000, 1, 0, 100000, 5000, "hash", 1)
        for evidence in ({}, {"incumbent_image": CANDIDATE, "incumbent": vars(slow)}):
            result = {}
            with (
                self.subTest(evidence=evidence),
                patch.dict(self.receipt, request_guard={"verdict": "UNPROVEN", **evidence}),
                patch.object(control.time, "time", return_value=1800000000),
                patch.object(control.time, "sleep"),
                patch.object(control, "candidate_survivors", return_value={"pod"}),
                patch.object(control, "observe_requests", side_effect=[slow, candidate]) as observations,
                self.assertRaisesRegex(helper.Refused, "serving_receipt_unresolved_write"),
            ):
                control.latest_serving_receipt(102, recovery_live=live, result=result)
            self.assertNotIn("hold_recovery", result)
            observations.assert_not_called()

    def test_guard_interrupted_by_env_roll_reads_back_candidate_before_qualification(self):
        live = self.held_candidate()
        result = {"run_id": 102, "workflow_sha": WORKFLOW_SHA}
        packet = packet_for("auto-promote") | {
            "source_sha": "f" * 40, "prior_image": CANDIDATE, "candidate_image": OTHER_BASELINE,
        }
        with (
            patch.object(control.time, "time", return_value=1800000000),
            patch.object(control.time, "sleep"),
            patch.object(control, "candidate_survivors", return_value={"pod"}),
            patch.object(control, "observe_requests", side_effect=[
                control.request_guard.CandidateObservation(3, 4, 100000, 1, 0, 100000, 20, "hash", 1),
            ]) as observations,
            patch.object(control, "check_qualification", side_effect=helper.Refused("qualification_stop")),
            self.assertRaisesRegex(helper.Refused, "qualification_stop"),
        ):
            control.execute("auto-promote", packet, live, result, writer=object())
        self.assertEqual(result["hold_recovery"]["request_guard"]["verdict"], "PASS")
        self.assertEqual(self.receipt["request_guard"]["verdict"], "UNPROVEN")
        self.assertEqual(result["hold_recovery"]["request_guard"]["incumbent"], self.receipt["request_guard"]["incumbent"])
        observations.assert_called_once()
        self.assertEqual(observations.call_args.args[0], 1800000060)
        self.assertEqual(result["hold_recovery"]["status"], "SERVING")
        self.assertEqual(result["hold_recovery"]["serving_image"], CANDIDATE)
        self.assertEqual(result["incumbent_receipt"], {"run_id": 99, "artifact_id": 199})
        self.report.assert_called_once_with(strict=True)
        self.assertTrue(all(read_only for read_only, _ in live._cluster.requests))

    def test_candidate_readback_requires_fresh_passing_guard(self):
        live = self.held_candidate()
        for failure in ("production_request_guard_trip", "production_request_guard_no_rows"):
            result = {}
            with (
                self.subTest(failure=failure),
                patch.object(control, "verify_candidate_requests", side_effect=helper.Refused(failure)),
                self.assertRaisesRegex(helper.Refused, failure),
            ):
                control.latest_serving_receipt(102, recovery_live=live, result=result)
            self.assertNotIn("hold_recovery", result)

    def test_reversed_hold_uses_only_referenced_approved_helm_baseline(self):
        live, _ = self.held_reverse()
        self.receipt["reason"] = "PRODUCTION_REQUEST_GUARD_UNPROVEN"
        self.helm_artifacts.append(self.artifacts.pop(0) | {"name": control.HELM_RECEIPT_ARTIFACT})
        live._cluster.target["spec"]["template"]["spec"]["containers"][1]["env"] = [
            {"name": "MEMORY_ENABLED", "value": "on"}
        ]
        fingerprint = control.canonical_sha256(control.pod_template_semantic_projection(
            live.deployment()["spec"]["template"]
        ))
        helm = {
            "schema_version": 1, "run_id": 98, "source_sha": SOURCE, "environment": "prod",
            "image": {"repository": REPO, "digest": BASELINE.split("@")[1]},
            "live_identity": {"deployment_uid": "deploy-uid", "namespace": control.NAMESPACE,
                              "deployment_name": control.TARGET},
            "expected_pod_template_sha256": fingerprint, "live_pod_template_sha256": fingerprint,
        }
        self.read.side_effect = lambda artifact_id, filename: (
            (helm, False) if artifact_id == 198 else self.read_artifact(artifact_id, filename)
        )
        receipt = control.latest_serving_receipt(102, recovery_live=live, result={})
        self.assertEqual(receipt["status"], "REVERSED")
        self.assertEqual(receipt["serving_image"], BASELINE)
        self.approvals.assert_called_once_with(98)
        for obj, changes in (
            (self.receipt["incumbent_receipt"], {"artifact_id": 197}),
            (self.receipt, {"namespace_uid": "other"}),
            (helm, {"expected_pod_template_sha256": "other", "live_pod_template_sha256": "other"}),
        ):
            with self.subTest(changes=changes), patch.dict(obj, changes), self.assertRaises(helper.Refused):
                control.latest_serving_receipt(102, recovery_live=live, result={})

    def test_candidate_readback_rejects_drift_and_incomplete_evidence(self):
        live = self.held_candidate()
        target = live._cluster.target
        container = target["spec"]["template"]["spec"]["containers"][1]
        for obj, field, value in (
            (self.receipt, "reason", "PRODUCTION_REQUEST_GUARD_TRIP"),
            (self.receipt, "reverse_patch", "unconfirmed"),
            (self.receipt, "post_write_failure", "production_request_guard_no_rows"),
            (self.receipt, "serving_image_observed", BASELINE),
            (self.receipt, "live_inverse_server_dry_run", "REFUSED"),
            (self.receipt["hold_recovery"], "artifact_id", 123),
            (target["metadata"], "uid", "replaced"),
            (container, "image", BASELINE),
            (container["env"][0], "value", "drift"),
            (container["env"][1], "value", "on"),
        ):
            result = {}
            with self.subTest(field=field), patch.dict(obj, {field: value}), self.assertRaises(helper.Refused):
                control.latest_serving_receipt(102, recovery_live=live, result=result)
            self.assertNotIn("hold_recovery", result)
        self.report.assert_not_called()

    def test_candidate_readback_requires_drained_pods(self):
        live = self.held_candidate()
        result = {}
        control.verify_ready.side_effect = helper.Refused(control.OLD_PODS_DRAINING)
        with self.assertRaisesRegex(helper.Refused, control.OLD_PODS_DRAINING):
            control.latest_serving_receipt(102, recovery_live=live, result=result)
        self.assertTrue(control.verify_ready.call_args.kwargs["require_drained"])
        self.assertNotIn("hold_recovery", result)
        self.report.assert_not_called()

    def test_auto_readback_records_reverse_and_retains_failed_source_guard(self):
        live, baseline = self.held_reverse()
        result = {"run_id": 102}
        with self.assertRaisesRegex(helper.Refused, "automatic_source_already_attempted"):
            control.execute("auto-promote", packet_for("auto-promote"), live, result, writer=object())
        self.report.assert_called_once_with(strict=True)
        self.assertEqual(result["hold_recovery"]["status"], "REVERSED")
        self.assertEqual(result["hold_recovery"]["serving_template_sha256"], baseline["serving_template_sha256"])
        self.assertEqual(result["incumbent_receipt"], {"run_id": 99, "artifact_id": 199})
        self.assertTrue(all(read_only for read_only, _ in live._cluster.requests))

    def test_next_source_reaches_qualification_after_readback(self):
        live, _ = self.held_reverse()
        for reason in ("UNCERTAIN_AFTER_WRITE", "PRODUCTION_REQUEST_GUARD_UNPROVEN", "PRODUCTION_REQUEST_GUARD_TRIP"):
            with self.subTest(reason=reason), patch.dict(self.receipt, reason=reason):
                result = {"run_id": 102, "workflow_sha": WORKFLOW_SHA}
                packet = packet_for("auto-promote") | {"source_sha": "f" * 40}
                with (
                    patch.object(control, "check_qualification", side_effect=helper.Refused("qualification_stop")),
                    self.assertRaisesRegex(helper.Refused, "qualification_stop"),
                ):
                    control.execute("auto-promote", packet, live, result, writer=object())
                self.assertEqual(result["stage"], "verify_qualified_candidate")
                self.assertEqual(result["hold_recovery"]["serving_image"], BASELINE)
                self.assertEqual(result["hold_recovery"]["status"], "REVERSED")

    def test_auto_readback_rejects_unconfirmed_reverse_or_wrong_evidence(self):
        live, baseline = self.held_reverse()
        for obj, field, value in (
            (self.receipt, "reason", "REFUSED_INVERSE"),
            (self.receipt, "deployment_uid_observed", "replaced"),
            (self.receipt, "serving_image_observed", CANDIDATE),
            (self.receipt, "reverse_patch", "unconfirmed"),
            (self.receipt, "hold_stage", "reverse_patch_failed"),
            (self.receipt, "reverse_patched_deployment_uid", "replaced"),
            (self.receipt, "binding_sha256", "changed"),
            (self.receipt, "incumbent_receipt", {"run_id": 98, "artifact_id": 197}),
            (baseline, "serving_template_sha256", "changed"),
            (baseline, "serving_image", CANDIDATE),
        ):
            with self.subTest(field=field), patch.dict(obj, {field: value}), self.assertRaises(helper.Refused):
                control.latest_serving_receipt(102, recovery_live=live, result={})
        self.report.assert_not_called()

    def test_failed_readback_never_acknowledges_hold(self):
        live, _ = self.held_reverse()
        result = {}
        self.report.side_effect = helper.Refused("deploy_status_report_failed")
        with self.assertRaisesRegex(helper.Refused, "deploy_status_report_failed"):
            control.latest_serving_receipt(102, recovery_live=live, result=result)
        self.assertNotIn("hold_recovery", result)
        self.assertTrue(all(read_only for read_only, _ in live._cluster.requests))

    def test_newer_approved_helm_receipt_establishes_the_incumbent(self):
        self.helm_artifacts.append({
            **self.artifacts[-1], "name": control.HELM_RECEIPT_ARTIFACT, "id": 210,
            "created_at": "2026-12-10T07:01:00Z", "workflow_run": {"id": 110, "head_branch": "main"},
        })
        fake = FakeLive(image=CANDIDATE)
        fake.target["spec"]["template"]["spec"]["containers"][1]["env"] = [{"name": "MEMORY_ENABLED", "value": "on"}]
        deployment = fake.deployment()
        fingerprint = control.canonical_sha256(control.pod_template_semantic_projection(deployment["spec"]["template"]))
        helm_receipt = {
            "schema_version": 1, "run_id": 110, "source_sha": SOURCE, "environment": "prod",
            "image": {"repository": REPO, "digest": DIGEST},
            "live_identity": {"deployment_uid": "deploy-uid", "namespace": control.NAMESPACE,
                              "deployment_name": control.TARGET},
            "expected_pod_template_sha256": fingerprint, "live_pod_template_sha256": fingerprint,
        }
        self.read.side_effect = None
        self.read.return_value = (helm_receipt, False)
        receipt = control.latest_serving_receipt(111)
        self.assertEqual(receipt["serving_image"], CANDIDATE)
        self.metadata.assert_called_once_with(110, control.PROMOTION_WORKFLOW)
        self.approvals.assert_called_once_with(110)
        self.read.assert_called_once_with(210, "pusher-prod-deployment-receipt.json")
        live = control.ReadOnlyCluster(fake)
        with patch.object(control, "verify_ready") as ready:
            control.verify_incumbent(live, control.state(live), receipt)
        ready.assert_called_once_with(live, deployment, CANDIDATE, require_drained=False)

    def test_latest_image_only_receipt_without_template_hash_requires_rebaseline(self):
        del self.receipt["serving_template_sha256"]
        with self.assertRaisesRegex(helper.Refused, "serving_receipt_requires_rebaseline"):
            control.latest_serving_receipt(102)

    def test_latest_unresolved_write_blocks_use_of_older_evidence(self):
        self.receipt["status"] = "HOLD"
        with self.assertRaisesRegex(helper.Refused, "serving_receipt_unresolved_write"):
            control.latest_serving_receipt(102)

    def test_latest_receipt_must_bind_recorded_source_and_serving_image(self):
        for field, value in (("source_sha", "0" * 40), ("serving_image", OTHER_BASELINE), ("workflow_sha", "d" * 40)):
            with self.subTest(field=field), patch.dict(self.receipt, {field: value}):
                with self.assertRaisesRegex(helper.Refused, "serving_receipt_mismatch"):
                    control.latest_serving_receipt(102)


class MainTest(unittest.TestCase):
    def setUp(self):
        self.packet = packet_for("preview")
        self.env = {
            "IMAGE_ONLY_MODE": "preview",
            "GITHUB_WORKFLOW_SHA": WORKFLOW_SHA,
            "GITHUB_RUN_ID": "100",
            "PUSHER_IMAGE_ONLY_EVIDENCE": json.dumps(self.packet),
            "SOURCE_SHA": SOURCE,
            "QUALIFICATION_RUN_ID": "10",
            "REQUESTED_DIGEST": DIGEST,
            "KUBECONFIG": "live-kubeconfig",
            "LIVE_CONTEXT": "live",
            "PUSHER_IMAGE_ONLY_WRITE_MARKER": str(Path(self.enterContext(tempfile.TemporaryDirectory())) / "write-attempted"),
        }

    def run_main(self, *, execute=None, env=None, approvers=("Git-on-my-level",)):
        def default_execute(_mode, _packet, _live, result, *, writer=None):
            self.assertIsNotNone(writer) if _mode in {"promote", "rollback"} else self.assertIsNone(writer)
            result["stage"] = "deploy_status_report"
            control.deploy_status_report(strict=True)

        approval = (
            patch.object(control, "run_approvals", return_value=list(approvers))
            if approvers
            else patch.object(control, "run_approvals", side_effect=helper.Refused("prod_environment_approval_missing"))
        )
        with (
            patch.dict(os.environ, env or self.env),
            patch.object(control, "workflow_run_metadata", return_value={"id": 100, "status": "in_progress"}),
            approval,
            patch.object(control, "Cluster"),
            patch.object(control, "execute", side_effect=execute or default_execute),
            patch.object(control.subprocess, "run", return_value=SimpleNamespace(returncode=1)),
            patch("builtins.print") as output,
        ):
            code = control.main()
        return code, json.loads(output.call_args.args[0])

    def promote_env(self):
        return dict(self.env, IMAGE_ONLY_MODE="promote", PUSHER_IMAGE_ONLY_EVIDENCE=json.dumps(packet_for("promote")))

    def test_main_binds_the_dispatch_run_and_its_api_approval(self):
        code, receipt = self.run_main(
            execute=lambda _mode, _packet, _live, result, *, writer=None: result.update(stage="deploy_status_report"),
            env=self.promote_env(),
        )
        self.assertEqual((code, receipt["status"], receipt["run_id"]), (0, "PASS", 100))
        self.assertEqual(receipt["approvals"], {"current": ["Git-on-my-level"]})
        self.assertEqual(receipt["binding_sha256"], control.evidence_binding(packet_for("promote"))["binding_sha256"])
        self.assertNotIn("proof_id", receipt)
        self.assertEqual(receipt["source_sha"], SOURCE)

    def test_main_refuses_without_a_prod_approval_of_this_run(self):
        code, receipt = self.run_main(approvers=())
        self.assertEqual((code, receipt["reason"]), (1, "prod_environment_approval_missing"))

    def test_main_refuses_a_packet_that_names_its_own_run(self):
        env = dict(self.env, PUSHER_IMAGE_ONLY_EVIDENCE=json.dumps(self.packet | {"run_id": 100}))
        code, receipt = self.run_main(env=env)
        self.assertEqual((code, receipt["reason"]), (1, "protected_evidence_mismatch"))

    def test_main_refuses_dispatch_inputs_not_bound_to_the_evidence(self):
        code, receipt = self.run_main(env=dict(self.env, REQUESTED_DIGEST="sha256:" + "f" * 64))
        self.assertEqual((code, receipt["reason"]), (1, "dispatch_evidence_mismatch"))

    def test_main_never_turns_an_attempted_write_into_a_plain_refusal(self):
        def escaped(_mode, _packet, _live, result, *, writer=None):
            result.update(stage="read_post_move_state", live_write_attempted=True, reverse_patch="not_attempted")
            raise subprocess.TimeoutExpired(["kubectl", "get"], 30)

        code, receipt = self.run_main(execute=escaped, env=self.promote_env())
        self.assertEqual((code, receipt["status"], receipt["reason"]), (1, "HOLD", "UNCERTAIN_AFTER_WRITE"))
        self.assertEqual(receipt["post_write_failure"], "missing_invalid_or_unavailable_evidence")
        self.assertIn("--to-revision", receipt["manual_restore_path"])

    def test_main_reports_hold_and_reversed_outcomes(self):
        for error, status, reason in (
            (control.Hold("REFUSED_INVERSE"), "HOLD", "REFUSED_INVERSE"),
            (control.Reversed("REFUSED_INVERSE_REVERSED"), "REVERSED", "REFUSED_INVERSE_REVERSED"),
        ):
            with self.subTest(status=status):
                code, receipt = self.run_main(
                    execute=lambda _mode, _packet, _live, result, *, writer=None, error=error: (_ for _ in ()).throw(error),
                    env=self.promote_env(),
                )
                self.assertEqual((code, receipt["status"], receipt["reason"]), (1, status, reason))

    def image_only_job(self):
        workflow = (control.ROOT / ".github/workflows/gcp_backend_pusher.yml").read_text(encoding="utf-8")
        match = re.search(r"(?ms)^  pusher-image-only:\n(.*?)(?=^  [A-Za-z0-9_-]+:|\Z)", workflow)
        self.assertIsNotNone(match)
        return match.group(1)

    def test_auto_entry_uses_qualified_source_without_manual_review(self):
        self.enterContext(patch.object(control, "automatic_packet", return_value=packet_for("auto-promote")))
        env = dict(self.env, IMAGE_ONLY_MODE="auto-promote", GITHUB_EVENT_NAME="workflow_run")

        def execute(mode, packet, live, result, *, writer):
            self.assertEqual(mode, "auto-promote")
            self.assertIsNotNone(writer)
            self.assertEqual(packet["source_sha"], SOURCE)

        code, receipt = self.run_main(env=env, approvers=(), execute=execute)
        self.assertEqual((code, receipt["status"]), (0, "PASS"))
        self.assertNotIn("approvals", receipt)

    def test_image_only_job_timeout_covers_rollout_and_receipt_work(self):
        timeout = re.search(
            r"(?m)^    timeout-minutes: \$\{\{ github.event_name == 'workflow_run' && (\d+) \|\| (\d+) \}\}$",
            self.image_only_job(),
        )
        self.assertIsNotNone(timeout)
        auto_timeout, manual_timeout = map(int, timeout.groups())
        rollout = control.ROLLOUT_TIMEOUT // 60
        self.assertGreaterEqual(auto_timeout, 2 * rollout + 40)
        self.assertGreaterEqual(manual_timeout, rollout + 40)

    def test_image_only_job_has_no_packet_or_isolated_secret(self):
        job = self.image_only_job()
        self.assertNotIn("PUSHER_IMAGE_ONLY_PACKET", job)
        self.assertNotIn("PUSHER_IMAGE_ONLY_ISOLATED_KUBECONFIG", job)
        self.assertIn("inputs.pusher_image_only_evidence", job)

    def test_hold_escalation_uses_existing_credentials_and_carries_the_restore_path(self):
        job = self.image_only_job()
        permissions = re.search(r"(?ms)^    permissions:\n(.*?)^    \S", job).group(1)
        # Approvals are read with actions: read; no issue is opened, so no issues: write.
        self.assertIn("actions: read", permissions)
        self.assertNotIn("issues", permissions)
        self.assertNotIn("gh issue create", job)
        # Every HOLD pages, whatever its reason; the page text comes from the detector.
        notifier = job.split("- name: Notify Release of the held image-only write", 1)[1].split("- name:", 1)[0]
        self.assertIn("if: always() && steps.hold.outputs.status == 'HOLD'", notifier)
        self.assertIn("release_version: ${{ steps.hold.outputs.page }}", notifier)
        for key in ("reverse_patch", "deployment_uid_before", "deployment_uid_observed"):
            self.assertIn(key, detect.PAGE_FIELDS)
        self.assertIn("steps.hold.outputs.status == 'REVERSED'", job)


class DetectorTest(unittest.TestCase):
    """The workflow's page decision, run through the same module and CLI the workflow calls."""

    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.receipt, self.marker = self.directory / "receipt.json", self.directory / "write-attempted"

    def output(self):
        with patch("builtins.print") as printed:
            self.assertEqual(detect.main(["output", str(self.receipt), str(self.marker)]), 0)
        return dict(call.args[0].split("=", 1) for call in printed.call_args_list)

    def mark_write(self):
        control.mark_write_attempt(self.marker, expected=BASELINE, desired=CANDIDATE)

    def test_a_writer_that_died_after_its_marker_pages_uncertain_after_write(self):
        self.mark_write()
        for state in ("missing", "empty", "truncated", "not-an-object"):
            with self.subTest(receipt=state):
                if state == "missing":
                    self.receipt.unlink(missing_ok=True)
                else:
                    self.receipt.write_text({"empty": "", "truncated": '{"status": "PA', "not-an-object": "[1]"}[state])
                outputs = self.output()
                self.assertEqual(outputs["status"], "HOLD")
                self.assertIn("reason=UNCERTAIN_AFTER_WRITE", outputs["page"])
                self.assertIn("hold_stage=receipt_missing_after_write", outputs["page"])
                self.assertIn("--to-revision", outputs["page"])

    def test_no_marker_and_no_receipt_does_not_page(self):
        self.assertEqual(self.output(), {"status": "", "page": ""})

    def test_a_plain_refusal_after_a_marker_still_pages(self):
        self.mark_write()
        self.receipt.write_text(json.dumps({"status": "REFUSED", "reason": "missing_invalid_or_unavailable_evidence"}))
        outputs = self.output()
        self.assertEqual(outputs["status"], "HOLD")
        self.assertIn("reason=UNCERTAIN_AFTER_WRITE", outputs["page"])

    def test_final_receipts_page_on_hold_and_reversed_only(self):
        for status, paged in (("PASS", False), ("REFUSED", False), ("HOLD", True), ("REVERSED", True)):
            with self.subTest(status=status):
                self.receipt.write_text(json.dumps({"status": status, "reason": "REFUSED_INVERSE", "deployment_uid_before": "u"}))
                outputs = self.output()
                self.assertEqual(outputs["status"], status)
                self.assertEqual(bool(outputs["page"]), paged)

    def test_page_text_is_a_closed_character_set(self):
        self.receipt.write_text(json.dumps({"status": "HOLD", "reason": 'x"$(id)`<b>', "hold_stage": "a;b"}))
        page = self.output()["page"]
        self.assertRegex(page, r"^[A-Za-z0-9 ._:/=@,-]+$")

    def test_summary_checks_uid_then_skips_the_patch_when_baseline_is_already_specified(self):
        for prior, other in ((BASELINE, OTHER_BASELINE), (OTHER_BASELINE, BASELINE)):
            with self.subTest(prior=prior):
                self.receipt.write_text(
                    json.dumps(
                        {
                            "status": "HOLD",
                            "reason": "UNCERTAIN_AFTER_WRITE",
                            "deployment_uid_before": "deploy-uid",
                            "prior_image": prior,
                        }
                    )
                )
                with patch("builtins.print") as printed:
                    detect.main(["summary", str(self.receipt), str(self.marker)])
                text = printed.call_args.args[0]
                uid, skip, undo = (
                    text.index(marker) for marker in ("deploy-uid", "do not patch: skip to step 4", "--to-revision=N")
                )
                self.assertLess(uid, skip)
                self.assertLess(skip, undo)
                self.assertIn(prior, text)
                self.assertNotIn(other, text)
                self.assertNotIn("rollout undo deployment/prod-omi-pusher\n", text)

    def test_summary_does_not_guess_the_rollback_image_after_receipt_loss(self):
        self.mark_write()
        text = detect.summary(detect.load(self.receipt, self.marker))
        self.assertIn("no verified rollback image", text)
        self.assertNotIn("rollout undo", text)

    def test_the_workflow_runs_this_detector_with_the_writer_marker(self):
        job = (control.ROOT / ".github/workflows/gcp_backend_pusher.yml").read_text(encoding="utf-8").split("\n  pusher-image-only:\n", 1)[1]
        execute = job.split("- name: Verify evidence and execute the selected image-only operation", 1)[1].split("- name:", 1)[0]
        self.assertIn('export PUSHER_IMAGE_ONLY_WRITE_MARKER="$RUNNER_TEMP/pusher-image-only/write-attempted"', execute)
        detector = job.split("- name: Detect a held or reversed image-only write", 1)[1].split("- name:", 1)[0]
        self.assertIn("if: always()", detector)
        self.assertIn("pusher_image_only_detect.py output", detector)
        self.assertIn('"$RUNNER_TEMP/pusher-image-only/write-attempted"', detector)
        summary = job.split("- name: Summarize the held or reversed image-only write", 1)[1].split("- name:", 1)[0]
        self.assertIn("pusher_image_only_detect.py summary", summary)


class CanaryOnlyWorkflowTest(unittest.TestCase):
    """The canary_only stop is the canary evidence producer for the image-only promote."""

    PROMOTE_STEPS = (
        "Apply non-secret pusher runtime config",
        "Verify reconciled pusher ConfigMap and Secret references",
        "Verify live Pusher surge capacity and digest render",
        "Deploy Pusher to GKE cluster using Helm",
        "Record exact live production Pusher deployment receipt",
        "Reverify live finalization alert route after production rollout",
        "Verify final production Pusher matches the canary-qualified candidate",
        "Upload exact live production Pusher deployment receipt",
        "Generate deployment summary",
        "Notify deployment status on Telegram",
    )

    def setUp(self):
        self.text = (control.ROOT / ".github/workflows/gcp_backend_pusher.yml").read_text(encoding="utf-8")
        deploy = self.text.split("\n  deploy:\n", 1)[1].split("\n  pusher-image-only:", 1)[0]
        self.job = deploy
        self.blocks = {}
        for block in re.split(r"\n      - name: ", deploy):
            name, _, rest = block.partition("\n")
            self.blocks[name.strip()] = rest

    def test_new_dispatch_input_and_job_stop(self):
        inputs = self.text.split("workflow_dispatch:", 1)[1].split("\n# ", 1)[0]
        self.assertIn("pusher_canary_only:", inputs)
        self.assertIn("type: boolean", inputs)
        self.assertIn("CANARY_ONLY: ${{ inputs.pusher_canary_only }}", self.job)

    def test_every_promote_step_is_gated_but_canary_steps_are_not(self):
        after_helm_attempt = {
            "Record exact live production Pusher deployment receipt",
            "Reverify live finalization alert route after production rollout",
            "Verify final production Pusher matches the canary-qualified candidate",
        }
        for name in self.PROMOTE_STEPS:
            with self.subTest(step=name):
                gate = (
                    "steps.deploy-gke.outputs.pusher_helm_attempted == 'true'"
                    if name in after_helm_attempt
                    else "env.CANARY_ONLY != 'true'"
                )
                self.assertIn(gate, self.blocks[name])
        for name in (
            "Create isolated production Pusher and listener canary",
            "Prove the canary inverse admission at one replica",
            "Upload protected production Pusher canary evidence",
            "Upload the canary inverse receipt",
            "Remove isolated production Pusher canary",
        ):
            with self.subTest(step=name):
                self.assertIn(name, self.blocks)
                self.assertNotIn("env.CANARY_ONLY != 'true'", self.blocks[name])

    def test_stop_sits_after_canary_cleanup_and_before_shared_config(self):
        order = [
            "Create isolated production Pusher and listener canary",
            "Prove the canary inverse admission at one replica",
            "Remove isolated production Pusher canary",
            "Apply non-secret pusher runtime config",
        ]
        offsets = [self.job.index(name) for name in order]
        self.assertEqual(offsets, sorted(offsets))

    def test_canary_inverse_runs_only_on_the_canary_only_producer(self):
        # A regular deploy can redeploy the serving image (baseline == candidate);
        # the inverse must not run, fail or gate that path.
        for name in (
            "Stage the canary inverse helper from workflow controls",
            "Snapshot canary dependency versions before the canary starts",
            "Prove the canary inverse admission at one replica",
            "Recheck canary dependency versions after the probe",
            "Upload the canary inverse receipt",
        ):
            with self.subTest(step=name):
                condition = re.search(r"(?m)^        if: (.*)$", self.blocks[name]).group(1)
                self.assertTrue(condition.endswith("&& inputs.pusher_canary_only"), condition)
        inverse = self.blocks["Prove the canary inverse admission at one replica"]
        self.assertIn('python3 "$PUSHER_CANARY_INVERSE"', inverse)
        self.assertNotIn("python3 .github/scripts/pusher_canary_inverse.py", self.job)
        self.assertIn('--workflow-sha "$GITHUB_WORKFLOW_SHA"', inverse)
        self.assertIn('--canary-config-map "$PUSHER_CANARY_CONFIG"', inverse)
        self.assertNotIn("--mode", inverse)
        # The shared canary evidence artifact must not require the canary_only receipt.
        shared = self.blocks["Upload protected production Pusher canary evidence"]
        self.assertNotIn("pusher-prod-canary-inverse-receipt.json", shared)
        self.assertIn(f"name: {control.INVERSE_ARTIFACT}", self.blocks["Upload the canary inverse receipt"])

    def test_inverse_helper_runs_from_the_workflow_control_revision(self):
        stage = self.blocks["Stage the canary inverse helper from workflow controls"]
        self.assertIn('git archive "$GITHUB_WORKFLOW_SHA"', stage)
        self.assertIn('git diff --quiet "$GITHUB_WORKFLOW_SHA"', stage)
        for path in inverse_script.INVERSE_HELPER_PATHS:
            self.assertIn(path, stage)
        recheck = self.blocks["Recheck canary dependency versions after the probe"]
        self.assertIn("--recheck", recheck)
        self.assertIn("--snapshot", self.blocks["Snapshot canary dependency versions before the canary starts"])
        self.assertIn("--prestart pusher-prod-canary-dependencies-prestart.json", self.blocks["Prove the canary inverse admission at one replica"])
        order = [
            "Create isolated proposed production Pusher ConfigMap",
            "Stage the canary inverse helper from workflow controls",
            # Before the canary Deployment exists, so before its first pod loads its environment.
            "Snapshot canary dependency versions before the canary starts",
            "Create isolated production Pusher and listener canary",
            "Prove the canary inverse admission at one replica",
            "Exercise isolated production Pusher finalization semantics",
            "Recheck canary dependency versions after the probe",
            "Upload the canary inverse receipt",
            "Remove isolated production Pusher canary",
        ]
        offsets = [self.job.index(f"- name: {name}") for name in order]
        self.assertEqual(offsets, sorted(offsets))

    def test_source_admission_and_the_qualifier_bind_the_inverse_helper(self):
        admission = (control.ROOT / "backend/scripts/verify_pusher_promotion_evidence.py").read_text(encoding="utf-8")
        qualifier = (control.ROOT / ".github/workflows/gcp_backend_pusher_auto_deploy.yml").read_text(encoding="utf-8")
        for path in inverse_script.INVERSE_HELPER_PATHS:
            self.assertIn(f'"{path}"', admission.split("CONTROL_PATHS = (", 1)[1].split(")", 1)[0])
            self.assertIn(f"- '{path}'", qualifier)

    def _run_cleanup(self, status_rc, status_out):
        block = self.blocks["Remove isolated production Pusher canary"]
        script = "\n".join(
            line[10:] for line in block.split("        run: |\n", 1)[1].splitlines() if line.startswith("          ") or not line.strip()
        )
        with tempfile.TemporaryDirectory() as tmp:
            calls = Path(tmp) / "calls"
            for tool in ("kubectl", "helm"):
                stub = Path(tmp) / tool
                stub.write_text(
                    "#!/bin/bash\n"
                    f'echo "{tool} $*" >> "{calls}"\n'
                    f'if [ "{tool}" = helm ] && [ "$3" = status ]; then printf "%s\\n" "$STATUS_OUT"; exit "$STATUS_RC"; fi\n'
                    "exit 0\n"
                )
                stub.chmod(0o755)
            env = dict(
                os.environ,
                PATH=f"{tmp}:{os.environ['PATH']}",
                LISTENER_CANARY="prod-omi-listener-canary-7",
                PUSHER_CANARY="prod-omi-pusher-canary-7",
                PUSHER_CANARY_CONFIG="prod-omi-backend-config-canary-7",
                STATUS_RC=str(status_rc),
                STATUS_OUT=status_out,
            )
            result = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)
            return result, calls.read_text()

    def test_cleanup_uninstalls_an_installed_release(self):
        result, calls = self._run_cleanup(0, "STATUS: deployed")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("helm -n prod-omi-backend uninstall prod-omi-pusher-canary-7 --wait", calls)

    def test_cleanup_treats_only_helm_not_found_as_absent(self):
        result, calls = self._run_cleanup(1, "WARNING: kubeconfig is group-readable\nError: release: not found")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(" uninstall ", calls)
        self.assertIn("delete configmap prod-omi-backend-config-canary-7", calls)

    def test_cleanup_fails_when_helm_status_fails_for_another_reason(self):
        result, calls = self._run_cleanup(1, "Error: Kubernetes cluster unreachable: connection refused")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn(" uninstall ", calls)
        self.assertIn("cannot prove the release is gone", result.stderr)

    def test_canary_only_validates_production_pusher_inputs(self):
        validation = self.text.split("Validate Environment Input", 1)[1]
        self.assertIn("CANARY_ONLY_INPUT", validation)
        self.assertIn("canary_only requires a prod Pusher dispatch", validation)


if __name__ == "__main__":
    unittest.main()
