"""Offline behavioral fixtures for the SCA-2149 preservation primitive."""

import copy
import hashlib
import contextlib
import io
import json
import os
from pathlib import Path
import shlex
import tempfile
import unittest
from unittest import mock
import re
import subprocess
import sys

import yaml

import worker_image_only as worker


OLD = worker.REPOSITORY + "@sha256:" + "1" * 64
NEW = worker.REPOSITORY + "@sha256:" + "2" * 64


def deployment(name=worker.TARGET):
    return {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"name": name, "namespace": worker.NAMESPACE, "uid": name + "-uid", "resourceVersion": "17"},
        "spec": {
            "replicas": 8,
            "strategy": {"type": "Recreate"},
            "selector": {"matchLabels": {"app": name}},
            "template": {
                "metadata": {"annotations": {"operator-owned": "preserve"}, "labels": {"app": name}},
                "spec": {
                    "serviceAccountName": "existing-worker",
                    "terminationGracePeriodSeconds": 1500,
                    "nodeSelector": {"pool": "gpu"},
                    "tolerations": [{"key": "gpu", "operator": "Exists", "effect": "NoSchedule"}],
                    "affinity": {"nodeAffinity": {"preferredDuringSchedulingIgnoredDuringExecution": []}},
                    "volumes": [{"name": "runtime", "secret": {"secretName": "existing"}}],
                    "containers": [
                        {
                            "name": "worker",
                            "image": OLD,
                            "env": [
                                {"name": "FIRESTORE_READ_LEVERS", "value": "{}"},
                                {"name": "PRIVATE", "value": "do-not-print-this"},
                                {"name": "TOKEN", "valueFrom": {"secretKeyRef": {"name": "existing", "key": "token"}}},
                            ],
                            "resources": {"limits": {"nvidia.com/gpu": "1", "memory": "32Gi"}},
                            "volumeMounts": [{"name": "runtime", "mountPath": "/runtime", "readOnly": True}],
                        }
                    ],
                },
            },
        },
    }


THIRD = worker.REPOSITORY + "@sha256:" + "3" * 64


def cronjob(name):
    obj = deployment(name)
    obj["apiVersion"] = "batch/v1"
    obj["kind"] = "CronJob"
    obj["spec"] = {"schedule": "0 * * * *", "jobTemplate": {"spec": {"template": obj["spec"]["template"]}}}
    return obj


def hpa(target):
    return {
        "apiVersion": "autoscaling/v2",
        "kind": "HorizontalPodAutoscaler",
        "metadata": {"name": target, "namespace": worker.NAMESPACE, "uid": target + "-hpa-uid"},
        "spec": {"scaleTargetRef": {"apiVersion": "apps/v1", "kind": "Deployment", "name": target},
                 "minReplicas": 1, "maxReplicas": 16},
    }


def job(name, owner=None):
    obj = deployment(name)
    obj["apiVersion"] = "batch/v1"
    obj["kind"] = "Job"
    source = owner["spec"]["jobTemplate"]["spec"]["template"] if owner is not None else obj["spec"]["template"]
    template = copy.deepcopy(source)
    # What the Job controller and API defaulting add to a CronJob-created run (live shape, 2026-11-19).
    uid = obj["metadata"]["uid"]
    template["metadata"]["labels"].update({"batch.kubernetes.io/job-name": name, "job-name": name,
                                           "batch.kubernetes.io/controller-uid": uid, "controller-uid": uid})
    obj["spec"] = {"template": template, "selector": {"matchLabels": {"batch.kubernetes.io/controller-uid": uid}},
                   **worker.JOB_DEFAULTED}
    if owner is not None:
        obj["metadata"]["ownerReferences"] = [
            {"apiVersion": "batch/v1", "kind": "CronJob", "name": owner["metadata"]["name"],
             "uid": owner["metadata"]["uid"], "controller": True}
        ]
    return obj


class Cluster:
    """Execute real JSON-patch tests/replacement against a mutable fake API object."""

    def __init__(self):
        self.target = deployment()
        self.siblings = [deployment("record-seal-worker"), deployment(worker.TARGET + "-t4")]
        self.siblings[-1]["spec"]["replicas"] = 0
        self.hpas = [hpa(worker.TARGET), hpa("record-seal-worker")]
        self.pods = []
        self.admission_mutates_on_write = False
        self.rescale_before_write = None
        self.deployment_reads = 0
        self.writes = 0
        self.drift_on_patch = False
        self.consumer_reads = 0
        self.drift_on_consumer_read = 0
        self.admission_mutates = False
        self.annotate = None  # None, "dry-run" or "write": inject a Deployment annotation

    def __call__(self, *args):
        if args[0] == "get":
            if args[1] == "pods":
                return {"items": copy.deepcopy(self.pods)}
            if args[1] == "deployment":
                self.deployment_reads += 1
                # Fire on the read after deploy()'s snapshot: an HPA write lands before the fresh read.
                if self.rescale_before_write is not None and self.deployment_reads == 2:
                    self.target["spec"]["replicas"] = self.rescale_before_write
                    self.target["metadata"]["resourceVersion"] = "40"
                    self.rescale_before_write = None
                return copy.deepcopy(self.target)
            self.consumer_reads += 1
            if self.consumer_reads == self.drift_on_consumer_read:
                self.siblings[0]["spec"]["template"]["spec"]["serviceAccountName"] = "changed"
            return {"items": copy.deepcopy([self.target, *self.siblings, *self.hpas])}
        siblings = {obj["metadata"]["name"]: obj for obj in self.siblings}
        obj = self.target if args[2] == worker.TARGET else siblings[args[2]]
        if self.drift_on_patch and "--dry-run=server" not in args:
            obj["metadata"]["resourceVersion"] = "18"
        patch = json.loads(args[args.index("-p") + 1])
        candidate = copy.deepcopy(obj)
        for op in patch:
            parent = candidate
            parts = op["path"].strip("/").split("/")
            for key in parts[:-1]:
                parent = parent[int(key)] if isinstance(parent, list) else parent[key]
            key = parts[-1]
            if op["op"] == "test":
                if parent[key] != op["value"]:
                    raise ValueError("API conflict")
            else:
                parent[key] = op["value"]
        if self.admission_mutates or (self.admission_mutates_on_write and "--dry-run=server" not in args):
            candidate["spec"]["replicas"] = 2
        if self.annotate and (self.annotate == "dry-run" or "--dry-run=server" not in args):
            candidate["metadata"].setdefault("annotations", {})["injected"] = "x"
        if "--dry-run=server" not in args:
            obj.update(copy.deepcopy(candidate))
            self.writes += 1
        return copy.deepcopy(candidate)


class CapacityTests(unittest.TestCase):
    def setUp(self):
        self.dep = deployment()
        self.dep["metadata"]["generation"] = 7
        self.dep["spec"]["replicas"] = 10
        self.dep["status"] = {
            "observedGeneration": 7, "availableReplicas": 6,
            "conditions": [{"type": "Progressing", "status": "False", "reason": "ProgressDeadlineExceeded"}],
        }
        ready = {
            "metadata": {},
            "spec": {"nodeName": "gpu", "containers": [{"name": "worker", "image": OLD}]},
            "status": {"phase": "Running", "conditions": [{"type": "Ready", "status": "True"}],
                       "containerStatuses": [{"name": "worker", "ready": True, "restartCount": 0, "imageID": OLD}]},
        }
        pending = {
            "metadata": {},
            "spec": {"containers": [{"name": "worker", "image": OLD}]},
            "status": {"phase": "Pending", "conditions": [
                {"type": "PodScheduled", "status": "False", "reason": "Unschedulable",
                 "message": "6 Insufficient nvidia.com/gpu"}]},
        }
        self.pods = [copy.deepcopy(p) for p in [ready] * 6 + [pending] * 4]
        self.pods[-1]["spec"]["containers"][0]["image"] = NEW

    def check_hold(self):
        cluster = Cluster()
        cluster.target, cluster.pods = self.dep, self.pods
        baseline = worker.snapshot(cluster)[1]
        receipt = {"before": {"image": NEW}, "after": baseline["target"], "consumers": baseline["consumers"]}
        worker.verify(receipt, cluster, rollback_digest=OLD.split("@")[1], gpu_hold=True)
        self.assertEqual(cluster.writes, 0)

    def test_previous_replica_set_pending_does_not_mask_gpu_hold(self):
        self.check_hold()

    def test_unready_scheduled_pod_fails(self):
        self.pods[0]["status"]["containerStatuses"][0]["ready"] = False
        with self.assertRaisesRegex(ValueError, "scheduled worker"):
            self.check_hold()

    def test_wrong_running_digest_fails(self):
        self.pods[0]["status"]["containerStatuses"][0]["imageID"] = NEW
        with self.assertRaisesRegex(ValueError, "scheduled worker"):
            self.check_hold()

    def test_unrelated_pending_reason_fails(self):
        self.pods[-1]["status"]["conditions"][0]["message"] = "untolerated taint"
        with self.assertRaisesRegex(ValueError, "without GPU"):
            self.check_hold()

    def test_unrelated_rollout_error_fails(self):
        self.dep["status"]["conditions"] = []
        with self.assertRaisesRegex(ValueError, "no rollout deadline"):
            self.check_hold()


class PreservationTests(unittest.TestCase):
    def setUp(self):
        self.cluster = Cluster()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.receipt_path = Path(self.tmp.name) / "receipt.json"
        self.baseline = worker.snapshot(self.cluster)[1]

    def deploy(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            receipt = worker.deploy(self.baseline, NEW, self.receipt_path, self.cluster)
        self.output = output.getvalue()
        return receipt

    def test_only_image_changes_and_empty_levers_valuefrom_and_all_runtime_fields_survive(self):
        original = copy.deepcopy(self.cluster.target)
        siblings = copy.deepcopy(self.cluster.siblings)
        receipt = self.deploy()
        worker.verify(receipt, self.cluster)
        self.cluster.target["spec"]["template"]["spec"]["containers"][0]["image"] = OLD
        self.assertEqual(original, self.cluster.target)
        self.assertEqual(siblings, self.cluster.siblings)
        self.assertEqual(self.cluster.writes, 1)
        self.assertNotIn("do-not-print-this", self.output + self.receipt_path.read_text())
        self.assertNotIn("secretKeyRef", self.output + self.receipt_path.read_text())

    def test_rollback_reconstitutes_exact_prior_spec_with_fresh_cas(self):
        before = copy.deepcopy(self.cluster.target["spec"])
        receipt = self.deploy()
        self.cluster.target["metadata"]["resourceVersion"] = "99"  # rollout status updates are normal
        baseline = worker.snapshot(self.cluster)[1]
        with contextlib.redirect_stdout(io.StringIO()):
            reverse = worker.deploy(baseline, OLD, self.receipt_path, self.cluster, rollback_receipt=receipt)
        worker.verify(reverse, self.cluster)
        self.assertEqual(self.cluster.writes, 2)
        self.assertEqual(self.cluster.target["spec"], before)

    def test_rollback_waits_for_all_ready_worker_image_ids(self):
        obj = self.cluster.target
        obj["metadata"]["generation"] = 7
        obj["spec"]["replicas"] = 2
        obj["status"] = {"observedGeneration": 7, "readyReplicas": 2, "updatedReplicas": 2}
        pod = {"metadata": {}, "status": {
            "phase": "Running", "conditions": [{"type": "Ready", "status": "True"}],
            "containerStatuses": [{"name": "sidecar", "ready": True, "imageID": NEW},
                                  {"name": "worker", "ready": True, "imageID": "docker-pullable://" + OLD}],
        }}
        stale = copy.deepcopy(pod)
        stale["status"]["containerStatuses"][1]["imageID"] = NEW
        self.cluster.pods = [pod, stale]
        receipt = {"after": self.baseline["target"], "consumers": self.baseline["consumers"]}
        digest = OLD.split("@")[1]

        def converge(_):
            stale["metadata"]["deletionTimestamp"] = "now"
            replacement = copy.deepcopy(pod)
            replacement["status"]["containerStatuses"][1]["imageID"] = "containerd://" + digest
            self.cluster.pods.append(replacement)

        with mock.patch.object(worker.time, "sleep", side_effect=converge) as sleep:
            worker.verify(receipt, self.cluster, rollback_digest=digest)
        sleep.assert_called_once_with(5)
        self.assertEqual(self.cluster.writes, 0)

        pending = {"metadata": {}, "status": {"phase": "Pending"},
                   "spec": {"containers": [{"name": "worker", "image": OLD}]}}
        with mock.patch.dict(obj["spec"], replicas=3), mock.patch.dict(obj["status"], updatedReplicas=3):
            self.cluster.pods.append(pending)
            worker.verify(receipt, self.cluster, rollback_digest=digest)
            pending["spec"]["containers"][0]["image"] = NEW
            with mock.patch.object(worker.time, "monotonic", side_effect=[0, 120]):
                with self.assertRaisesRegex(ValueError, "timed out"):
                    worker.verify(receipt, self.cluster, rollback_digest=digest)
            pending["spec"]["containers"][0]["image"] = OLD
            pending["status"] = {"phase": "Running", "containerStatuses": [
                {"name": "worker", "ready": False, "imageID": OLD}]}
            worker.verify(receipt, self.cluster, rollback_digest=digest)
            self.cluster.pods.pop()

        for field in ("readyReplicas", "observedGeneration", "updatedReplicas"):
            with mock.patch.dict(obj["status"], {field: 1}), mock.patch.object(worker.time, "monotonic", side_effect=[0, 120]):
                with self.assertRaisesRegex(ValueError, "timed out"):
                    worker.verify(receipt, self.cluster, rollback_digest=digest)
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            worker.verify(receipt, self.cluster, rollback_digest=NEW.split("@")[1])
        for invalid in ([], [pod], [pod, pod, pod], [pod, {"metadata": {}}]):
            self.cluster.pods = invalid
            with mock.patch.object(worker.time, "monotonic", side_effect=[0, 120]):
                with self.assertRaisesRegex(ValueError, "timed out"):
                    worker.verify(receipt, self.cluster, rollback_digest=digest)

    def test_forward_and_rollback_track_digest_with_a_stale_prior_revision(self):
        labels = self.cluster.target["spec"]["template"]["metadata"]["labels"]
        labels[worker.REVISION_LABEL] = "stale"
        baseline = worker.snapshot(self.cluster)[1]
        with mock.patch.dict(os.environ, {worker.DRY_RUN_ENV: "1"}), contextlib.redirect_stdout(io.StringIO()):
            preview = worker.dry_run(baseline, NEW, self.receipt_path, self.cluster)
        self.assertTrue(preview["forward"]["inverse_restores_before"])
        self.assertEqual(self.cluster.writes, 0)
        with contextlib.redirect_stdout(io.StringIO()):
            receipt = worker.deploy(baseline, NEW, self.receipt_path, self.cluster)
        labels = self.cluster.target["spec"]["template"]["metadata"]["labels"]
        self.assertEqual(labels, {"app": worker.TARGET, worker.REVISION_LABEL: NEW.rsplit(":", 1)[1][:40]})
        baseline = worker.snapshot(self.cluster)[1]
        with contextlib.redirect_stdout(io.StringIO()):
            rollback = worker.deploy(baseline, OLD, self.receipt_path, self.cluster, rollback_receipt=receipt)
        self.assertEqual(rollback["after"], receipt["rollback_target"])
        labels = self.cluster.target["spec"]["template"]["metadata"]["labels"]
        self.assertEqual(labels, {"app": worker.TARGET, worker.REVISION_LABEL: OLD.rsplit(":", 1)[1][:40]})

    def test_target_spec_drift_refuses_before_write(self):
        self.cluster.target["spec"]["template"]["spec"]["terminationGracePeriodSeconds"] = 30
        with self.assertRaisesRegex(ValueError, "drift"):
            self.deploy()
        self.assertEqual(self.cluster.writes, 0)

    def test_concurrent_write_is_atomically_rejected_by_cas(self):
        self.cluster.drift_on_patch = True
        with self.assertRaisesRegex(ValueError, "API conflict"):
            self.deploy()
        self.assertEqual(self.cluster.writes, 0)

    def test_admission_dry_run_cannot_change_runtime_configuration(self):
        self.cluster.admission_mutates = True
        with self.assertRaisesRegex(ValueError, "admission dry-run"):
            self.deploy()
        self.assertEqual(self.cluster.writes, 0)

    def test_sibling_drift_immediately_before_patch_refuses(self):
        self.cluster.drift_on_consumer_read = self.cluster.consumer_reads + 3
        with self.assertRaisesRegex(ValueError, "consumer drift"):
            self.deploy()
        self.assertEqual(self.cluster.writes, 0)

    def test_unaccounted_shared_consumers_refuse(self):
        self.cluster.siblings.append(deployment("new-repair-consumer"))
        with self.assertRaisesRegex(ValueError, "drift"):
            self.deploy()
        self.assertEqual(self.cluster.writes, 0)

    def test_wrong_namespace_name_kind_strategy_container_and_mutable_image_refuse(self):
        for mutate in (
            lambda o: o["metadata"].update(namespace="dev-omi-backend"),
            lambda o: o["metadata"].update(name="wrong"),
            lambda o: o.update(kind="StatefulSet"),
            # RollingUpdate without an explicit zero maxSurge (Kubernetes defaults it to 25%).
            lambda o: o["spec"]["strategy"].update(type="RollingUpdate"),
            lambda o: o["spec"].update(strategy={"type": "RollingUpdate", "rollingUpdate": {"maxUnavailable": "25%"}}),
            lambda o: o["spec"].update(strategy={"type": "RollingUpdate", "rollingUpdate": {"maxSurge": 1, "maxUnavailable": 0}}),
            lambda o: o["spec"].update(strategy={"type": "RollingUpdate", "rollingUpdate": {"maxSurge": "25%", "maxUnavailable": "25%"}}),
            lambda o: o["spec"].update(strategy={}),
            lambda o: o["spec"]["template"]["spec"]["containers"].append(copy.deepcopy(o["spec"]["template"]["spec"]["containers"][0])),
            lambda o: o["spec"]["template"]["spec"]["containers"][0].update(name="not-worker"),
            lambda o: o["spec"]["template"]["spec"]["containers"][0].update(image=worker.REPOSITORY + ":main"),
        ):
            with self.subTest(mutate=mutate):
                self.cluster.target = deployment()
                mutate(self.cluster.target)
                with self.assertRaises(ValueError):
                    self.deploy()
                self.assertEqual(self.cluster.writes, 0)

    def test_surge_capable_strategy_refuses_on_its_own_gate(self):
        # The baseline is captured after the mutation, so only the strategy gate can refuse.
        for strategy in (
            {"type": "RollingUpdate"},
            {"type": "RollingUpdate", "rollingUpdate": {"maxUnavailable": "25%"}},
            {"type": "RollingUpdate", "rollingUpdate": {"maxSurge": 1, "maxUnavailable": 0}},
            {"type": "RollingUpdate", "rollingUpdate": {"maxSurge": "25%", "maxUnavailable": "25%"}},
            {},
        ):
            with self.subTest(strategy=strategy):
                self.cluster = Cluster()
                self.cluster.target["spec"]["strategy"] = strategy
                with self.assertRaisesRegex(ValueError, "worker must roll without surge GPUs"):
                    self.baseline = worker.snapshot(self.cluster)[1]
                    self.deploy()
                self.assertEqual(self.cluster.writes, 0)

    def test_paused_deployment_refuses_inventory_and_deploy_before_any_write(self):
        # 2026-12-02: a canary left the worker paused; the image patch was admitted, nothing rolled and the
        # rollout wait timed out twice. The baseline is captured while paused, so only this gate can refuse.
        self.cluster = Cluster()
        self.cluster.target["spec"]["paused"] = True
        with self.assertRaisesRegex(ValueError, "worker Deployment is paused"):
            worker.snapshot(self.cluster)
        with self.assertRaisesRegex(ValueError, "worker Deployment is paused"):
            self.deploy()
        self.assertEqual(self.cluster.writes, 0)
        self.cluster.target["spec"]["paused"] = False
        self.baseline = worker.snapshot(self.cluster)[1]
        self.deploy()
        self.assertEqual(self.cluster.writes, 1)

    def test_no_surge_rolling_update_is_admitted_and_preserved(self):
        # SCA-3274: the worker rolls in place with maxSurge 0 so no GPU node empties mid-roll.
        for rolling in ({"maxSurge": 0, "maxUnavailable": "25%"}, {"maxSurge": "0%", "maxUnavailable": 1}):
            with self.subTest(rolling=rolling):
                self.cluster = Cluster()
                self.cluster.target["spec"]["strategy"] = {"type": "RollingUpdate", "rollingUpdate": dict(rolling)}
                self.baseline = worker.snapshot(self.cluster)[1]
                original = copy.deepcopy(self.cluster.target)
                receipt = self.deploy()
                worker.verify(receipt, self.cluster)
                self.assertEqual(self.cluster.writes, 1)
                # Only the worker image moved; the strategy and every other field are as admitted.
                self.cluster.target["spec"]["template"]["spec"]["containers"][0]["image"] = OLD
                self.assertEqual(original, self.cluster.target)

    def test_invalid_candidate_and_already_serving_refuse(self):
        for image in (OLD, worker.REPOSITORY + ":latest", "gcr.io/other@sha256:" + "2" * 64):
            with self.subTest(image=image), self.assertRaises(ValueError):
                worker.deploy(self.baseline, image, self.receipt_path, self.cluster)
        self.assertEqual(self.cluster.writes, 0)

    def test_active_t4_and_required_companion_cannot_be_silently_left_old(self):
        self.cluster.siblings[-1]["spec"]["replicas"] = 1
        self.baseline = worker.snapshot(self.cluster)[1]
        with self.assertRaisesRegex(ValueError, "active T4"):
            self.deploy()
        self.cluster.siblings[-1]["spec"]["replicas"] = 0
        self.cluster.target["metadata"]["annotations"] = {"omi.ai/required-companion-deployment": "record-seal-worker"}
        self.baseline = worker.snapshot(self.cluster)[1]
        with self.assertRaisesRegex(ValueError, "required companion"):
            self.deploy()
        self.assertEqual(self.cluster.writes, 0)

    def test_verify_and_rollback_fail_on_runtime_or_sibling_drift(self):
        receipt = self.deploy()
        self.cluster.target["spec"]["template"]["spec"]["containers"][0]["env"][0]["value"] = '{"changed":1}'
        with self.assertRaisesRegex(ValueError, "drift"):
            worker.verify(receipt, self.cluster)
        with self.assertRaisesRegex(ValueError, "drift"):
            worker.deploy({"target": receipt["after"], "consumers": receipt["consumers"]}, OLD, self.receipt_path, self.cluster, rollback_receipt=receipt)

    def test_rollback_refuses_forged_image_baseline_and_prior_spec(self):
        receipt = self.deploy()
        baseline = worker.snapshot(self.cluster)[1]
        for changed_receipt, image, changed_baseline in (
            (receipt, NEW, baseline),
            ({**receipt, "before": {**receipt["before"], "spec_sha256": "forged"}}, OLD, baseline),
            (receipt, OLD, {**baseline, "consumers": []}),
        ):
            with self.subTest(image=image), self.assertRaises(ValueError):
                worker.deploy(changed_baseline, image, self.receipt_path, self.cluster, rollback_receipt=changed_receipt)
        self.assertEqual(self.cluster.writes, 1)

    def test_rollback_uses_the_same_dry_run_and_cas_guards(self):
        receipt = self.deploy()
        baseline = worker.snapshot(self.cluster)[1]
        self.cluster.admission_mutates = True
        with self.assertRaisesRegex(ValueError, "dry-run"), contextlib.redirect_stdout(io.StringIO()):
            worker.deploy(baseline, OLD, self.receipt_path, self.cluster, rollback_receipt=receipt)
        self.cluster.admission_mutates = False
        self.cluster.drift_on_patch = True
        with self.assertRaisesRegex(ValueError, "API conflict"), contextlib.redirect_stdout(io.StringIO()):
            worker.deploy(baseline, OLD, self.receipt_path, self.cluster, rollback_receipt=receipt)
        self.assertEqual(self.cluster.writes, 1)

    def test_cronjob_job_and_init_container_bindings_are_accounted_for(self):
        obj = deployment("record-seal-repair")
        obj["kind"] = "CronJob"
        obj["spec"] = {"suspend": True, "jobTemplate": {"spec": {"template": obj["spec"]["template"]}}}
        pod = worker.pod_spec(obj)
        pod["initContainers"] = [{"name": "init", "image": NEW}]
        bindings = worker.consumers([obj])
        self.assertEqual(len(bindings), 2)
        self.assertEqual({b["field"] for b in bindings}, {"containers", "initContainers"})
        obj["kind"] = "Job"
        obj["spec"] = obj["spec"]["jobTemplate"]["spec"]
        self.assertEqual(len(worker.consumers([obj])), 2)


    # --- HPA replica changes and CronJob Job turnover (SCA-2944) ---------------------------

    def add_sweeper(self, jobs=("record-seal-sweeper-1", "record-seal-sweeper-2")):
        sweeper = cronjob("record-seal-sweeper")
        self.cluster.siblings.append(sweeper)
        for name in jobs:
            self.cluster.siblings.append(job(name, sweeper))
        self.baseline = worker.snapshot(self.cluster)[1]
        return sweeper

    def turn_over_jobs(self, sweeper, created, deleted):
        names = [s["metadata"]["name"] for s in self.cluster.siblings]
        self.assertIn(deleted, names)
        self.assertNotIn(created, names)
        self.cluster.siblings = [s for s in self.cluster.siblings if s["metadata"]["name"] != deleted]
        self.cluster.siblings.append(job(created, sweeper))

    def test_hpa_replica_change_before_deploy_is_tolerated_and_preserved(self):
        self.cluster.target["spec"]["replicas"] = 7
        receipt = self.deploy()
        self.assertEqual(self.cluster.writes, 1)
        self.assertEqual(self.cluster.target["spec"]["replicas"], 7)
        worker.verify(receipt, self.cluster)

    def test_verify_and_rollback_tolerate_hpa_replica_changes_on_target_and_siblings(self):
        receipt = self.deploy()
        self.cluster.target["spec"]["replicas"] = 14
        self.cluster.siblings[0]["spec"]["replicas"] = 3  # record-seal-worker has its own HPA
        worker.verify(receipt, self.cluster)
        self.cluster.target["spec"]["replicas"] = 16
        baseline = worker.snapshot(self.cluster)[1]
        with contextlib.redirect_stdout(io.StringIO()):
            reverse = worker.deploy(baseline, OLD, self.receipt_path, self.cluster, rollback_receipt=receipt)
        self.cluster.target["spec"]["replicas"] = 4
        worker.verify(reverse, self.cluster)
        self.assertEqual(self.cluster.writes, 2)
        self.assertEqual(self.cluster.target["spec"]["template"]["spec"]["containers"][0]["image"], OLD)

    def test_cronjob_job_created_or_deleted_between_reads_is_tolerated(self):
        sweeper = self.add_sweeper()
        self.turn_over_jobs(sweeper, "record-seal-sweeper-3", "record-seal-sweeper-1")
        receipt = self.deploy()
        self.turn_over_jobs(sweeper, "record-seal-sweeper-4", "record-seal-sweeper-2")
        worker.verify(receipt, self.cluster)
        self.turn_over_jobs(sweeper, "record-seal-sweeper-5", "record-seal-sweeper-3")
        baseline = worker.snapshot(self.cluster)[1]
        with contextlib.redirect_stdout(io.StringIO()):
            reverse = worker.deploy(baseline, OLD, self.receipt_path, self.cluster, rollback_receipt=receipt)
        self.turn_over_jobs(sweeper, "record-seal-sweeper-6", "record-seal-sweeper-4")
        worker.verify(reverse, self.cluster)
        self.assertEqual(self.cluster.writes, 2)

    def test_target_image_change_after_roll_fails_closed(self):
        receipt = self.deploy()
        self.cluster.target["spec"]["template"]["spec"]["containers"][0]["image"] = THIRD
        with self.assertRaisesRegex(ValueError, "drift"):
            worker.verify(receipt, self.cluster)

    def test_sibling_or_cronjob_image_change_fails_closed(self):
        sweeper = self.add_sweeper()
        receipt = self.deploy()
        worker.pod_spec(sweeper)["containers"][0]["image"] = THIRD
        with self.assertRaisesRegex(ValueError, "drift"):
            worker.verify(receipt, self.cluster)
        worker.pod_spec(sweeper)["containers"][0]["image"] = OLD
        worker.verify(receipt, self.cluster)
        worker.pod_spec(self.cluster.siblings[0])["containers"][0]["image"] = THIRD
        with self.assertRaisesRegex(ValueError, "drift"):
            worker.verify(receipt, self.cluster)

    def test_uid_change_fails_closed_for_target_and_siblings(self):
        sweeper = self.add_sweeper()
        receipt = self.deploy()
        self.cluster.target["metadata"]["uid"] = "recreated-uid"
        with self.assertRaisesRegex(ValueError, "drift"):
            worker.verify(receipt, self.cluster)
        self.cluster.target["metadata"]["uid"] = worker.TARGET + "-uid"
        sweeper["metadata"]["uid"] = "recreated-cronjob"
        with self.assertRaisesRegex(ValueError, "drift"):
            worker.verify(receipt, self.cluster)

    def test_unrelated_spec_change_still_fails_closed(self):
        sweeper = self.add_sweeper()
        receipt = self.deploy()
        for mutate, restore in (
            (lambda: self.cluster.target["spec"].update(minReadySeconds=5),
             lambda: self.cluster.target["spec"].pop("minReadySeconds")),
            (lambda: self.cluster.target["spec"]["template"]["spec"]["nodeSelector"].update(pool="cpu"),
             lambda: self.cluster.target["spec"]["template"]["spec"]["nodeSelector"].update(pool="gpu")),
            (lambda: sweeper["spec"].update(schedule="*/5 * * * *"),
             lambda: sweeper["spec"].update(schedule="0 * * * *")),
            (lambda: self.cluster.siblings[0]["spec"]["template"]["spec"].update(serviceAccountName="x"),
             lambda: self.cluster.siblings[0]["spec"]["template"]["spec"].update(serviceAccountName="existing-worker")),
        ):
            mutate()
            with self.assertRaisesRegex(ValueError, "drift"):
                worker.verify(receipt, self.cluster)
            restore()
        worker.verify(receipt, self.cluster)

    def test_jobs_without_a_listed_cronjob_controller_stay_tracked(self):
        sweeper = self.add_sweeper()
        receipt = self.deploy()
        self.cluster.siblings.append(job("manual-repair"))  # standalone Job using the worker image
        with self.assertRaisesRegex(ValueError, "drift"):
            worker.verify(receipt, self.cluster)
        self.cluster.siblings.pop()
        foreign = cronjob("not-listed")
        self.cluster.siblings.append(job("orphaned", foreign))  # owner CronJob absent from the namespace read
        with self.assertRaisesRegex(ValueError, "drift"):
            worker.verify(receipt, self.cluster)
        self.cluster.siblings.pop()
        bad = job("record-seal-sweeper-9", sweeper)
        worker.pod_spec(bad)["containers"][0]["image"] = worker.REPOSITORY + ":latest"
        self.cluster.siblings.append(bad)  # owned Jobs are still image-validated
        with self.assertRaisesRegex(ValueError, "mutable"):
            worker.verify(receipt, self.cluster)

    def test_t4_fallback_activating_on_old_image_after_roll_fails_closed(self):
        receipt = self.deploy()
        self.cluster.siblings[-1]["spec"]["replicas"] = 1
        with self.assertRaisesRegex(ValueError, "drift|active T4"):
            worker.verify(receipt, self.cluster)

    def test_t4_activated_between_early_check_and_final_reread_refuses_before_write(self):
        # Reads in deploy(): snapshot consumers (1), early T4 check (2), final pre-write reread (3).
        start = self.cluster.consumer_reads
        original = Cluster.__call__

        def activate_t4(cluster, *args):
            if args[0] == "get" and args[1] != "deployment" and cluster.consumer_reads == start + 2:
                cluster.siblings[-1]["spec"]["replicas"] = 1  # operator scales T4 on the old image
            return original(cluster, *args)

        self.cluster.__class__ = type("T4Cluster", (Cluster,), {"__call__": activate_t4})
        with self.assertRaisesRegex(ValueError, "consumer drift"):  # T4 replicas are bound
            self.deploy()
        self.assertEqual(self.cluster.writes, 0)

    def test_t4_replica_count_stays_bound(self):
        receipt = self.deploy()
        self.cluster.siblings[-1]["spec"]["replicas"] = 1
        worker.pod_spec(self.cluster.siblings[-1])["containers"][0]["image"] = NEW
        with self.assertRaisesRegex(ValueError, "drift"):
            worker.verify(receipt, self.cluster)

    def test_active_t4_init_container_on_old_image_refuses(self):
        t4 = self.cluster.siblings[-1]
        t4["spec"]["replicas"] = 1
        worker.pod_spec(t4)["containers"][0]["image"] = NEW
        worker.pod_spec(t4)["initContainers"] = [{"name": "warm", "image": OLD}]
        self.baseline = worker.snapshot(self.cluster)[1]
        with self.assertRaisesRegex(ValueError, "active T4"):
            self.deploy()
        self.assertEqual(self.cluster.writes, 0)

    def add_saver(self):
        saver = deployment("go-playback-saver")
        saver["spec"]["replicas"] = 2
        self.cluster.siblings.append(saver)
        self.baseline = worker.snapshot(self.cluster)[1]
        return saver

    def test_saver_scale_during_roll_is_allowed(self):
        saver = self.add_saver()
        receipt = self.deploy()
        for replicas in (0, 5):
            with self.subTest(replicas=replicas):
                saver["spec"]["replicas"] = replicas
                items = self.cluster("get", worker.RESOURCES, "-o", "json")["items"]
                worker.require_consumers(self.baseline["consumers"], items, "consumer drift")
                worker.verify(receipt, self.cluster)

    def test_saver_spec_and_identity_stay_bound(self):
        saver = self.add_saver()
        receipt = self.deploy()
        changes = {key: copy.deepcopy(saver) for key in ("env", "image", "minReadySeconds", "uid")}
        worker.pod_spec(changes["env"])["containers"][0]["env"][0]["value"] = "changed"
        worker.pod_spec(changes["image"])["containers"][0]["image"] = NEW
        changes["minReadySeconds"]["spec"]["minReadySeconds"] = 10
        changes["uid"]["metadata"]["uid"] = "recreated"
        for change, live in changes.items():
            with self.subTest(change=change):
                self.cluster.siblings[-1] = live
                with self.assertRaisesRegex(ValueError, "consumer drift"):
                    worker.verify(receipt, self.cluster)
        self.cluster.siblings.pop()
        with self.assertRaisesRegex(ValueError, "consumer drift"):
            worker.verify(receipt, self.cluster)

    def test_saver_created_during_roll_is_refused(self):
        receipt = self.deploy()
        self.cluster.siblings.append(deployment("go-playback-saver"))
        with self.assertRaisesRegex(ValueError, "consumer drift"):
            worker.verify(receipt, self.cluster)

    def test_unlisted_deployment_and_statefulset_replicas_stay_bound(self):
        other = deployment("other-consumer")
        stateful = deployment("stateful-consumer")
        stateful["kind"] = "StatefulSet"
        self.cluster.siblings += [other, stateful]
        self.baseline = worker.snapshot(self.cluster)[1]
        receipt = self.deploy()
        for obj in (other, stateful):
            obj["spec"]["replicas"] += 1
            with self.assertRaisesRegex(ValueError, "drift"):
                worker.verify(receipt, self.cluster)
            obj["spec"]["replicas"] -= 1

    def test_owned_job_on_a_different_digest_than_its_cronjob_stays_bound(self):
        sweeper = self.add_sweeper()
        receipt = self.deploy()
        stale = job("record-seal-sweeper-7", sweeper)
        worker.pod_spec(stale)["containers"][0]["image"] = THIRD
        self.cluster.siblings.append(stale)
        with self.assertRaisesRegex(ValueError, "drift"):
            worker.verify(receipt, self.cluster)

    def test_uidless_cronjob_does_not_adopt_uidless_owner_references(self):
        sweeper = self.add_sweeper()
        receipt = self.deploy()
        orphan = job("ghost-1", sweeper)
        orphan["metadata"]["ownerReferences"][0].pop("uid")
        self.cluster.siblings += [orphan]
        self.assertFalse(worker.cronjob_history(orphan, {None: sweeper}))
        with self.assertRaisesRegex(ValueError, "drift"):
            worker.verify(receipt, self.cluster)

    def test_active_phrase_boost_canary_on_old_image_refuses(self):
        # SCA-9157: the writer never moves <target>-pb, so an active one on another build refuses the roll.
        canary = deployment(worker.PB_TARGET)
        worker.require_t4_serves([canary], OLD)
        with self.assertRaisesRegex(ValueError, "active phrase-boost canary"):
            worker.require_t4_serves([canary], NEW)
        canary["spec"]["replicas"] = 0
        worker.require_t4_serves([canary], NEW)  # a canary scaled to 0 never blocks

    def test_require_t4_serves_is_a_direct_guard(self):
        t4 = copy.deepcopy(self.cluster.siblings[-1])
        worker.require_t4_serves([t4], NEW)  # inactive T4 is ignored
        t4["spec"]["replicas"] = 2
        with self.assertRaisesRegex(ValueError, "active T4"):
            worker.require_t4_serves([t4], NEW)
        worker.pod_spec(t4)["containers"][0]["image"] = NEW
        worker.require_t4_serves([t4], NEW)
        worker.pod_spec(t4)["initContainers"] = [{"name": "warm", "image": OLD}]
        with self.assertRaisesRegex(ValueError, "active T4"):
            worker.require_t4_serves([t4], NEW)

    def test_replica_exclusion_requires_a_live_hpa_per_listed_deployment(self):
        for mutate in (
            lambda c: c.hpas.pop(0),
            lambda c: c.hpas[0]["spec"]["scaleTargetRef"].update(name="elsewhere"),
            lambda c: c.hpas[1]["spec"].update(minReplicas=0),
            lambda c: c.hpas.append(hpa(worker.TARGET)),
        ):
            with self.subTest(mutate=mutate):
                self.cluster = Cluster()
                mutate(self.cluster)
                with self.assertRaisesRegex(ValueError, "HPA"):
                    worker.snapshot(self.cluster)

    def test_hpa_spec_or_uid_change_after_roll_fails_closed(self):
        receipt = self.deploy()
        self.cluster.hpas[0]["spec"]["maxReplicas"] = 40
        with self.assertRaisesRegex(ValueError, "drift"):
            worker.verify(receipt, self.cluster)
        self.cluster.hpas[0]["spec"]["maxReplicas"] = 16
        self.cluster.hpas[1]["metadata"]["uid"] = "recreated"
        with self.assertRaisesRegex(ValueError, "drift"):
            worker.verify(receipt, self.cluster)

    def test_owned_job_with_independent_spec_change_stays_bound(self):
        sweeper = self.add_sweeper()
        receipt = self.deploy()
        for change in ({"parallelism": 3}, {"suspend": True}, {"activeDeadlineSeconds": 60}):
            with self.subTest(change=change):
                run = job("record-seal-sweeper-8", sweeper)
                run["spec"].update(change)
                self.cluster.siblings.append(run)
                with self.assertRaisesRegex(ValueError, "drift"):
                    worker.verify(receipt, self.cluster)
                self.cluster.siblings.pop()
        run = job("record-seal-sweeper-8", sweeper)
        worker.pod_spec(run)["serviceAccountName"] = "other"
        self.cluster.siblings.append(run)
        with self.assertRaisesRegex(ValueError, "drift"):
            worker.verify(receipt, self.cluster)

    def test_owner_reference_on_a_non_generated_job_name_stays_bound(self):
        sweeper = self.add_sweeper()
        receipt = self.deploy()
        self.cluster.siblings.append(job("hand-made", sweeper))
        with self.assertRaisesRegex(ValueError, "drift"):
            worker.verify(receipt, self.cluster)

    def test_hpa_rescale_between_first_read_and_write_still_writes(self):
        self.cluster.deployment_reads = 0
        self.cluster.rescale_before_write = 11
        receipt = self.deploy()
        self.assertEqual(self.cluster.writes, 1)
        self.assertEqual(self.cluster.target["spec"]["replicas"], 11)
        self.assertEqual(self.cluster.target["spec"]["template"]["spec"]["containers"][0]["image"], NEW)
        worker.verify(receipt, self.cluster)

    def test_owned_job_with_foreign_selector_or_generated_labels_stays_bound(self):
        sweeper = self.add_sweeper()
        receipt = self.deploy()
        for mutate in (
            lambda j: j["spec"].update(selector={"matchLabels": {"app": "record-seal-sweeper"}}),
            lambda j: j["spec"]["template"]["metadata"]["labels"].update({"controller-uid": "someone-else"}),
            lambda j: j["spec"]["template"]["metadata"]["labels"].pop("job-name"),
        ):
            with self.subTest(mutate=mutate):
                run = job("record-seal-sweeper-8", sweeper)
                mutate(run)
                self.cluster.siblings.append(run)
                with self.assertRaisesRegex(ValueError, "drift"):
                    worker.verify(receipt, self.cluster)
                self.cluster.siblings.pop()

    def test_hpa_with_wrong_target_api_version_is_not_proof(self):
        self.cluster.hpas[0]["spec"]["scaleTargetRef"]["apiVersion"] = "extensions/v1beta1"
        with self.assertRaisesRegex(ValueError, "HPA"):
            worker.snapshot(self.cluster)

    def test_terminating_hpa_is_not_proof(self):
        self.cluster.hpas[1]["metadata"]["deletionTimestamp"] = "2026-11-19T00:00:00Z"
        with self.assertRaisesRegex(ValueError, "HPA"):
            worker.snapshot(self.cluster)

    def test_rescale_after_the_fresh_read_still_refuses_by_cas(self):
        self.cluster.drift_on_patch = True  # resourceVersion moves after the fresh read
        with self.assertRaisesRegex(ValueError, "API conflict"):
            self.deploy()
        self.assertEqual(self.cluster.writes, 0)

    def test_printed_patch_is_the_patch_sent(self):
        self.cluster.deployment_reads = 0
        self.cluster.rescale_before_write = 11
        self.deploy()
        printed = json.loads(self.output.strip().splitlines()[-1])["patch"]
        self.assertIn({"op": "test", "path": "/metadata/resourceVersion", "value": "40"}, printed)

    def test_hpa_chart_tripwire_matches_listed_deployments(self):
        # If the chart renders another HPA-scaled worker-image Deployment (e.g. borrowed node pools),
        # HPA_DEPLOYMENTS must be reviewed; this test is triggered by chart changes.
        chart = Path(__file__).parents[2] / "backend/charts/batch-pipeline-worker/prod_omi_batch-pipeline-worker_values.yaml"
        values = yaml.safe_load(chart.read_text())
        self.assertFalse((values.get("borrowedNodePools") or {}).get("enabled", False))
        self.assertEqual(worker.HPA_DEPLOYMENTS, frozenset({worker.TARGET, "record-seal-worker"}))

    def test_admission_change_on_the_real_write_only_escalates(self):
        self.cluster.admission_mutates_on_write = True
        with self.assertRaisesRegex(ValueError, "stop and escalate"):
            self.deploy()

    def test_replay_2026_11_14_post_roll_drift_shape_now_verifies(self):
        # Run 43619755069 (2026-11-14): image moved, then verify refused with
        # "post-roll runtime/consumer drift". Its receipt bound two CronJobs, the T4 and
        # record-seal-worker Deployments and seven CronJob-owned Jobs; the target is HPA-scaled.
        repair, sweeper = cronjob("record-seal-repair"), cronjob("record-seal-sweeper")
        self.cluster.siblings += [repair, sweeper]
        for name in ("29910915", "29911010", "29911230", "29911260"):
            self.cluster.siblings.append(job("record-seal-repair-" + name, repair))
        for name in ("29906100", "29906820", "29911260"):
            self.cluster.siblings.append(job("record-seal-sweeper-" + name, sweeper))
        self.cluster.target["spec"]["replicas"] = 16
        self.baseline = worker.snapshot(self.cluster)[1]
        receipt = self.deploy()
        full_after = worker.digest(self.cluster.target["spec"])
        legacy_consumers = sum(o["metadata"]["name"].startswith("record-seal-") and o["kind"] == "Job" for o in self.cluster.siblings)
        # During the Recreate rollout: the HPA rescales and both CronJobs rotate history.
        self.cluster.target["spec"]["replicas"] = 12
        self.cluster.siblings = [s for s in self.cluster.siblings
                                 if s["metadata"]["name"] not in ("record-seal-repair-29910915", "record-seal-sweeper-29906100")]
        self.cluster.siblings += [job("record-seal-repair-29911290", repair), job("record-seal-sweeper-29911320", sweeper)]
        _, actual = worker.snapshot(self.cluster)
        # The pre-fix full-spec hash and Job binding set both change, which is the 11-14 refusal.
        self.assertNotEqual(worker.digest(self.cluster.target["spec"]), full_after)
        self.assertEqual(legacy_consumers, 7)
        worker.verify(receipt, self.cluster)
        self.assertEqual(actual, {"target": receipt["after"], "consumers": receipt["consumers"]})

    def sweeper_with_stale_history(self):
        # Live shape behind run 51461695496 (SCA-10762): record-seal-sweeper is on c1e0e279 and keeps two
        # failed runs; the older ones still run d01ab2c3, so they are bound consumers, not history.
        sweeper = cronjob("record-seal-sweeper")
        worker.pod_spec(sweeper)["containers"][0]["image"] = THIRD
        stale = [job("record-seal-sweeper-" + n, sweeper) for n in ("29947260", "29958120")]
        for obj in stale:
            worker.pod_spec(obj)["containers"][0]["image"] = OLD
        self.cluster.siblings += [sweeper, *stale]
        self.baseline = worker.snapshot(self.cluster)[1]
        self.assertEqual([b["name"] for b in self.baseline["consumers"] if b["kind"] == "Job"],
                         ["record-seal-sweeper-29947260", "record-seal-sweeper-29958120"])
        return sweeper

    def gc_failed_run(self, sweeper, deleted, created):
        # failedJobsHistoryLimit: 2. A new failed run on the current template evicts the oldest failed run.
        self.cluster.siblings = [s for s in self.cluster.siblings if s["metadata"]["name"] != deleted]
        self.cluster.siblings.append(job(created, sweeper))

    def test_replay_2026_12_24_failed_sweeper_history_gc_now_verifies(self):
        sweeper = self.sweeper_with_stale_history()
        receipt = self.deploy()
        self.gc_failed_run(sweeper, "record-seal-sweeper-29947260", "record-seal-sweeper-29967840")
        worker.verify(receipt, self.cluster)
        # Rollback over a second GC, and its verify over a third, use the same rule.
        self.gc_failed_run(sweeper, "record-seal-sweeper-29958120", "record-seal-sweeper-29968080")
        baseline = worker.snapshot(self.cluster)[1]
        self.assertFalse([b for b in baseline["consumers"] if b["kind"] == "Job"])
        with contextlib.redirect_stdout(io.StringIO()):
            reverse = worker.deploy(baseline, OLD, self.receipt_path, self.cluster, rollback_receipt=receipt)
        worker.verify(reverse, self.cluster)
        self.assertEqual(self.cluster.writes, 2)

    def test_rollback_baseline_may_drop_only_jobs_the_live_read_proves_gone(self):
        sweeper = self.sweeper_with_stale_history()
        receipt = self.deploy()
        baseline = worker.snapshot(self.cluster)[1]
        baseline["consumers"] = [b for b in baseline["consumers"] if b["name"] != "record-seal-sweeper-29947260"]
        with self.assertRaisesRegex(ValueError, "drift|rollback baseline"):  # the Job is still listed
            with contextlib.redirect_stdout(io.StringIO()):
                worker.deploy(baseline, OLD, self.receipt_path, self.cluster, rollback_receipt=receipt)
        trimmed = [b for b in baseline["consumers"] if b["kind"] != "Deployment" or b["name"] != "record-seal-worker"]
        with self.assertRaisesRegex(ValueError, "rollback baseline"):  # only Jobs may be missing
            worker.deploy({**baseline, "consumers": trimmed}, OLD, self.receipt_path, self.cluster, rollback_receipt=receipt)
        self.assertEqual(self.cluster.writes, 1)
        self.gc_failed_run(sweeper, "record-seal-sweeper-29947260", "record-seal-sweeper-29967840")
        with contextlib.redirect_stdout(io.StringIO()):
            worker.deploy(baseline, OLD, self.receipt_path, self.cluster, rollback_receipt=receipt)
        self.assertEqual(self.cluster.writes, 2)

    def test_history_gc_between_baseline_and_deploy_is_tolerated(self):
        sweeper = self.sweeper_with_stale_history()
        self.gc_failed_run(sweeper, "record-seal-sweeper-29947260", "record-seal-sweeper-29967840")
        receipt = self.deploy()
        self.assertNotIn("record-seal-sweeper-29947260", [b["name"] for b in receipt["consumers"]])
        worker.verify(receipt, self.cluster)

    def test_changed_or_added_bound_consumer_still_refuses_after_history_gc(self):
        sweeper = self.sweeper_with_stale_history()
        receipt = self.deploy()
        self.gc_failed_run(sweeper, "record-seal-sweeper-29947260", "record-seal-sweeper-29967840")
        survivor = next(s for s in self.cluster.siblings if s["metadata"]["name"] == "record-seal-sweeper-29958120")
        worker.pod_spec(survivor)["containers"][0]["image"] = NEW  # a bound Job that changes still refuses
        with self.assertRaisesRegex(ValueError, "drift"):
            worker.verify(receipt, self.cluster)
        worker.pod_spec(survivor)["containers"][0]["image"] = OLD
        worker.verify(receipt, self.cluster)
        stale = job("record-seal-sweeper-29968080", sweeper)
        worker.pod_spec(stale)["containers"][0]["image"] = OLD
        self.cluster.siblings.append(stale)  # an added bound Job still refuses
        with self.assertRaisesRegex(ValueError, "drift"):
            worker.verify(receipt, self.cluster)
        self.cluster.siblings.pop()
        survivor["metadata"]["uid"] = "recreated-uid"  # same name, new object: a change, not GC
        with self.assertRaisesRegex(ValueError, "drift"):
            worker.verify(receipt, self.cluster)

    def test_only_cronjob_named_jobs_may_vanish(self):
        sweeper = self.sweeper_with_stale_history()
        manual = job("manual-repair")  # standalone Job: deletion is not CronJob history
        self.cluster.siblings.append(manual)
        self.baseline = worker.snapshot(self.cluster)[1]
        receipt = self.deploy()
        self.cluster.siblings.remove(manual)
        with self.assertRaisesRegex(ValueError, "drift"):
            worker.verify(receipt, self.cluster)
        self.cluster.siblings.append(manual)
        self.cluster.siblings.remove(sweeper)  # the CronJob itself is bound; so are runs it no longer lists
        self.cluster.siblings = [s for s in self.cluster.siblings if s["metadata"]["name"] != "record-seal-sweeper-29947260"]
        with self.assertRaisesRegex(ValueError, "drift"):
            worker.verify(receipt, self.cluster)
        sibling = self.cluster.siblings.pop(0)  # a vanished Deployment consumer refuses
        self.cluster.siblings.append(sweeper)
        with self.assertRaisesRegex(ValueError, "drift"):
            worker.verify(receipt, self.cluster)
        self.cluster.siblings.insert(0, sibling)
        self.assertFalse(worker.history_gc({"kind": "Deployment", "name": "record-seal-sweeper-1", "uid": "x"},
                                           self.cluster.siblings))



class Recorder:
    """Wrap a fake cluster and record every API call, so dry-run can prove it never writes."""

    def __init__(self, cluster):
        self.cluster, self.calls = cluster, []

    def __call__(self, *args):
        self.calls.append(args)
        return self.cluster(*args)


def is_write(args):
    dry = [a for a in args if a == "--dry-run" or str(a).startswith("--dry-run=")]
    return args[0] != "get" and dry != ["--dry-run=server"]


class DryRunTests(unittest.TestCase):
    def setUp(self):
        self.cluster = Cluster()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.receipt_path = Path(self.tmp.name) / "dry-run.json"
        self.baseline = worker.snapshot(self.cluster)[1]
        self.before = copy.deepcopy(self.cluster.target)
        env = os.environ.copy()
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(env)))

    def dry_run(self, image):
        os.environ[worker.DRY_RUN_ENV] = "1"
        recorder = Recorder(self.cluster)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            result = worker.dry_run(self.baseline, image, self.receipt_path, recorder)
        self.output = output.getvalue()
        return result, recorder

    def test_dry_run_tolerates_cronjob_history_gc_since_baseline(self):
        sweeper = cronjob("record-seal-sweeper")
        worker.pod_spec(sweeper)["containers"][0]["image"] = THIRD
        stale = job("record-seal-sweeper-29947260", sweeper)
        worker.pod_spec(stale)["containers"][0]["image"] = OLD
        self.cluster.siblings += [sweeper, stale]
        self.baseline = worker.snapshot(self.cluster)[1]
        self.cluster.siblings.remove(stale)
        self.cluster.siblings.append(job("record-seal-sweeper-29967840", sweeper))
        result, recorder = self.dry_run(NEW)
        self.assert_nothing_written(recorder)
        self.assertNotIn("record-seal-sweeper-29947260", [b["name"] for b in result["baseline"]["consumers"]])

    def assert_nothing_written(self, recorder):
        self.assertEqual(self.cluster.writes, 0)
        self.assertEqual(self.cluster.target, self.before)
        self.assertEqual([c for c in recorder.calls if is_write(c)], [])
        self.assertTrue(any("--dry-run=server" in c for c in recorder.calls))

    def test_prior_image_inverse_dry_run_never_writes_and_records_a_receipt(self):
        result, recorder = self.dry_run(OLD)  # the prior digest is the live image
        self.assert_nothing_written(recorder)
        saved = json.loads(self.receipt_path.read_text())
        self.assertEqual(saved, result)
        self.assertEqual(saved["mode"], "dry-run")
        self.assertTrue(saved["prior_image_admission"]["admitted"])
        self.assertTrue(saved["prior_image_admission"]["noop"])
        # The pre-forward receipt must not claim rollback admission; only the post-forward rehearsal can.
        self.assertEqual(saved["inverse_admission"], "not verified before the forward roll; rehearse with worker_rollback_receipt")
        self.assertEqual(saved["prior_image_admission"]["image"], OLD)
        self.assertIsNone(saved["forward"])
        self.assertIsNone(saved["inverse"])
        self.assertNotIn("do-not-print-this", self.output + self.receipt_path.read_text())

    def test_forward_and_inverse_dry_run_never_writes(self):
        result, recorder = self.dry_run(NEW)
        self.assert_nothing_written(recorder)
        self.assertTrue(result["forward"]["admitted"])
        self.assertEqual(result["forward"]["after"]["image"], NEW)
        self.assertTrue(result["prior_image_admission"]["admitted"])
        self.assertTrue(result["forward"]["inverse_restores_before"])
        self.assertEqual(result["forward"]["would_write_receipt"]["before"], self.baseline["target"])
        # The inverse is built from the server's admitted preview object, not a local copy.
        self.assertIn("rebuilds", result["forward"]["inverse_patch_note"])
        inverse = result["forward"]["inverse_patch"]
        self.assertEqual([op["value"] for op in inverse[2:]], [NEW, OLD])
        self.assertEqual(inverse[0]["value"], self.baseline["target"]["uid"])

    def test_forward_inverse_check_uses_the_server_preview(self):
        # A preview whose post-roll object would not restore the live identity must refuse, which a check
        # on a local copy of the live object could never detect.
        original = worker.target_state
        calls = []

        def target_state(obj, **kwargs):
            state, index = original(obj, **kwargs)
            if obj.get("_preview"):
                calls.append(1)
                if len(calls) > 1:  # the post-roll object, after the inverse image is restored
                    state = dict(state, spec_sha256="0" * 64)
            return state, index

        cluster_call = Cluster.__call__

        def mark(cluster, *args):
            out = cluster_call(cluster, *args)
            if args[0] == "patch" and "--dry-run=server" in args and json.loads(args[args.index("-p") + 1])[3]["value"] == NEW:
                out = copy.deepcopy(out)
                out["_preview"] = True
            return out

        self.cluster.__class__ = type("PreviewCluster", (Cluster,), {"__call__": mark})
        with mock.patch.object(worker, "target_state", target_state):
            with self.assertRaisesRegex(ValueError, "inverse of the forward patch does not restore"):
                self.dry_run(NEW)
        self.assertEqual(self.cluster.writes, 0)

    def test_dry_run_still_refuses_drift_admission_change_and_t4(self):
        self.cluster.target["spec"]["template"]["spec"]["terminationGracePeriodSeconds"] = 30
        with self.assertRaisesRegex(ValueError, "drift"):
            self.dry_run(NEW)
        self.cluster = Cluster()
        self.baseline = worker.snapshot(self.cluster)[1]
        self.cluster.admission_mutates = True
        with self.assertRaisesRegex(ValueError, "admission dry-run"):
            self.dry_run(NEW)
        self.cluster = Cluster()
        self.cluster.siblings[-1]["spec"]["replicas"] = 1
        self.baseline = worker.snapshot(self.cluster)[1]
        with self.assertRaisesRegex(ValueError, "active T4"):
            self.dry_run(NEW)
        self.assertEqual(self.cluster.writes, 0)

    def test_mode_env_makes_every_write_path_unreachable(self):
        os.environ[worker.DRY_RUN_ENV] = "1"
        recorder = Recorder(self.cluster)
        with self.assertRaisesRegex(ValueError, "dry-run mode"), contextlib.redirect_stdout(io.StringIO()):
            worker.deploy(self.baseline, NEW, self.receipt_path, recorder)
        self.assertEqual(self.cluster.writes, 0)
        self.assertEqual([c for c in recorder.calls if is_write(c)], [])
        with self.assertRaisesRegex(ValueError, "dry-run mode"):
            worker.guarded(recorder)("patch", "deployment", worker.TARGET, "--type=json", "-p", "[]", "-o", "json")
        for verb in ("apply", "replace", "create", "delete", "scale", "rollout", "annotate", "label", "set", "edit"):
            with self.subTest(verb=verb), self.assertRaisesRegex(ValueError, "dry-run mode"):
                worker.guarded(recorder)(verb, "deployment", worker.TARGET)
        self.assertEqual(self.cluster.writes, 0)

    def test_cli_refuses_deploy_when_mode_env_is_set(self):
        script = Path(worker.__file__)
        env = {**os.environ, worker.DRY_RUN_ENV: "1", "PATH": "/nonexistent"}  # no kubectl reachable
        result = subprocess.run([sys.executable, str(script), "deploy", "--baseline", "b", "--image", NEW, "--receipt", "r"],
                                env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("dry-run mode", result.stderr)

    def test_receipt_bound_inverse_dry_run_after_a_forward_roll_sends_the_real_rollback_cas(self):
        with contextlib.redirect_stdout(io.StringIO()):
            receipt = worker.deploy(self.baseline, NEW, Path(self.tmp.name) / "forward.json", self.cluster)
        self.cluster.target["spec"]["replicas"] = 13  # HPA moved after the roll
        self.baseline = worker.snapshot(self.cluster)[1]
        self.before = copy.deepcopy(self.cluster.target)
        writes = self.cluster.writes
        os.environ[worker.DRY_RUN_ENV] = "1"
        recorder = Recorder(self.cluster)
        with contextlib.redirect_stdout(io.StringIO()):
            result = worker.dry_run(self.baseline, OLD, self.receipt_path, recorder, rollback_receipt=receipt)
        self.assertEqual(self.cluster.writes, writes)
        self.assertEqual(self.cluster.target, self.before)
        self.assertEqual([c for c in recorder.calls if is_write(c)], [])
        self.assertEqual(result["inverse"]["restores"], receipt["before"])
        self.assertEqual(result["inverse_admission"], "verified: server dry-run of the real rollback CAS patch")
        self.assertIn({"op": "test", "path": "/spec/template/spec/containers/0/image", "value": NEW}, result["inverse"]["patch"])
        forged = {**receipt, "before": {**receipt["before"], "spec_sha256": "forged"}}
        with self.assertRaisesRegex(ValueError, "rollback"):
            worker.dry_run(self.baseline, OLD, self.receipt_path, recorder, rollback_receipt=forged)
        with self.assertRaisesRegex(ValueError, "rollback"):
            worker.dry_run(self.baseline, NEW, self.receipt_path, recorder, rollback_receipt=receipt)
        self.assertEqual(self.cluster.writes, writes)

    def test_forward_dry_run_refuses_when_the_inverse_gates_would_refuse(self):
        t4 = self.cluster.siblings[-1]
        t4["spec"]["replicas"] = 1
        worker.pod_spec(t4)["containers"][0]["image"] = NEW  # active T4 already on the candidate
        self.baseline = worker.snapshot(self.cluster)[1]
        with self.assertRaisesRegex(ValueError, "inverse would refuse"):
            self.dry_run(NEW)
        self.cluster = Cluster()
        self.cluster.target["metadata"]["annotations"] = {"omi.ai/required-companion-deployment": "record-seal-worker"}
        worker.pod_spec(self.cluster.siblings[0])["containers"][0]["image"] = NEW
        self.baseline = worker.snapshot(self.cluster)[1]
        with self.assertRaisesRegex(ValueError, "inverse would refuse"):
            self.dry_run(NEW)
        self.assertEqual(self.cluster.writes, 0)

    def test_dry_run_applies_the_required_companion_gate(self):
        self.cluster.target["metadata"]["annotations"] = {"omi.ai/required-companion-deployment": "record-seal-worker"}
        self.baseline = worker.snapshot(self.cluster)[1]
        with self.assertRaisesRegex(ValueError, "required companion"):
            self.dry_run(NEW)
        self.assertEqual(self.cluster.writes, 0)

    def activate_t4_before_final_read(self):
        start = self.cluster.consumer_reads
        original = Cluster.__call__

        def activate_t4(cluster, *args):
            if args[0] == "get" and args[1] != "deployment" and cluster.consumer_reads == start + 3:
                cluster.siblings[-1]["spec"]["replicas"] = 1
            return original(cluster, *args)

        self.cluster.__class__ = type("T4Cluster", (Cluster,), {"__call__": activate_t4})

    def test_dry_run_final_read_refuses_t4_replica_drift(self):
        self.activate_t4_before_final_read()
        with self.assertRaisesRegex(ValueError, "^consumer drift$"):
            self.dry_run(NEW)
        self.assertEqual(self.cluster.writes, 0)

    def test_dry_run_rechecks_t4_on_the_final_read(self):
        # Isolate the T4 gate: let the final bindings comparison pass so only require_t4_serves can refuse.
        self.activate_t4_before_final_read()
        real_bindings = worker.bindings
        calls = []

        def bindings(items):
            calls.append(1)
            return self.baseline["consumers"] if len(calls) > 1 else real_bindings(items)

        with mock.patch.object(worker, "bindings", bindings):
            with self.assertRaisesRegex(ValueError, "active T4 fallback must already serve the candidate"):
                self.dry_run(NEW)
        self.assertEqual(self.cluster.writes, 0)

    def test_guard_allows_only_reads_and_server_dry_run_patches(self):
        os.environ[worker.DRY_RUN_ENV] = "1"
        recorder = Recorder(self.cluster)
        for verb in ("delete", "apply", "replace", "scale", "create"):
            with self.subTest(verb=verb), self.assertRaisesRegex(ValueError, "dry-run mode"):
                worker.guarded(recorder)(verb, "deployment", worker.TARGET, "--dry-run=server")
        self.assertEqual(recorder.calls, [])

    def test_transport_refuses_writes_in_dry_run_mode_before_subprocess(self):
        os.environ[worker.DRY_RUN_ENV] = "1"
        with mock.patch.object(worker.subprocess, "run") as run:
            for args in (("delete", "deployment", worker.TARGET), ("patch", "deployment", worker.TARGET, "-p", "[]"),
                         ("patch", "deployment", worker.TARGET, "--dry-run=server", "--dry-run=none")):
                with self.subTest(args=args), self.assertRaisesRegex(ValueError, "dry-run mode"):
                    worker.kubectl(*args)
        run.assert_not_called()

    def test_dry_run_through_the_real_transport_sends_no_write(self):
        # Route the real kubectl() transport into the fake cluster; every argv that reaches subprocess must
        # be a read or a single server dry-run.
        seen = []

        def fake_subprocess_run(argv, **kwargs):
            self.assertEqual(argv[:3], ["kubectl", "-n", worker.NAMESPACE])
            self.assertEqual(argv[-1], "--request-timeout=30s")
            args = tuple(argv[3:-1])
            seen.append(args)
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(self.cluster(*args)), stderr="")

        os.environ[worker.DRY_RUN_ENV] = "1"
        with mock.patch.object(worker.subprocess, "run", fake_subprocess_run), contextlib.redirect_stdout(io.StringIO()):
            worker.dry_run(self.baseline, NEW, self.receipt_path)
        self.assertTrue(seen)
        self.assertEqual([args for args in seen if is_write(args)], [])
        self.assertEqual(self.cluster.writes, 0)

    # The helper's reviewed imports; anything else (an HTTP client, a Kubernetes SDK, importlib) fails closed.
    REVIEWED_IMPORTS = {"__future__", "argparse", "copy", "hashlib", "json", "os", "pathlib", "re", "subprocess", "sys", "time"}
    # The only os attributes the helper may use (fail closed: any process-spawn variant is outside this set).
    REVIEWED_OS_ATTRS = {"environ", "fdopen", "open", "O_WRONLY", "O_CREAT", "O_TRUNC"}

    def boundary_violations(self, source):
        import ast
        tree = ast.parse(source)
        found = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found += [f"import {a.name}" for a in node.names if a.name.split(".")[0] not in self.REVIEWED_IMPORTS]
                # An alias would hide process calls from the attribute check below.
                found += [f"import {a.name} as {a.asname}" for a in node.names
                          if a.asname and a.name.split(".")[0] in ("os", "subprocess")]
            elif isinstance(node, ast.ImportFrom):
                if (node.module or "").split(".")[0] not in self.REVIEWED_IMPORTS:
                    found.append(f"from {node.module} import")
                elif (node.module or "").split(".")[0] in ("os", "subprocess"):
                    found.append(f"from {node.module} import")
            elif isinstance(node, ast.Name) and node.id in ("__import__", "eval", "exec", "compile", "getattr", "vars",
                                                              "globals", "locals", "setattr"):
                found.append(node.id)
        # Inside kubectl(), exactly one call is allowed: the guarded subprocess.run of a kubectl argv.
        allowed = set()
        kubectl_functions = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "kubectl"]
        for function in kubectl_functions:
            runs = [n for n in ast.walk(function) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
                    and n.value.id == "subprocess"]
            calls = [n for n in ast.walk(function) if isinstance(n, ast.Call) and n.func in runs]
            ok = (len(runs) == 1 and runs[0].attr == "run" and len(calls) == 1 and calls[0].args
                  and isinstance(calls[0].args[0], ast.List) and isinstance(calls[0].args[0].elts[0], ast.Constant)
                  and calls[0].args[0].elts[0].value == "kubectl")
            first = function.body[0] if function.body else None
            guard = (isinstance(first, ast.Expr) and isinstance(first.value, ast.Call)
                     and getattr(first.value.func, "id", None) == "require_dry_run_allows")
            if ok and guard:
                allowed.add(id(runs[0]))
            else:
                found.append("kubectl() must first call require_dry_run_allows, then exactly one subprocess.run(['kubectl', ...])")
        if len(kubectl_functions) != 1:
            found.append("exactly one kubectl() definition")
        parents = {id(child): parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Name) and node.id in ("os", "subprocess")):
                continue
            parent = parents.get(id(node))
            # The module may only be used as `module.attr`; a bare reference could re-bind it out of sight.
            if not (isinstance(parent, ast.Attribute) and parent.value is node):
                found.append(f"bare {node.id}")
            elif node.id == "subprocess" and parent.attr != "TimeoutExpired" and id(parent) not in allowed:
                found.append(f"subprocess.{parent.attr}")
            elif node.id == "os" and parent.attr not in self.REVIEWED_OS_ATTRS:
                found.append(f"os.{parent.attr}")
        return found

    def test_kubectl_is_the_only_process_or_network_boundary(self):
        self.assertEqual(self.boundary_violations(Path(worker.__file__).read_text()), [])

    def test_boundary_check_rejects_extra_calls_inside_kubectl(self):
        source = Path(worker.__file__).read_text()
        anchor = "    require_dry_run_allows(args)\n    result = subprocess.run("
        self.assertEqual(source.count(anchor), 1)
        for extra in ("    subprocess.Popen(['kubectl', 'delete'])\n", "    subprocess.run(['kubectl', 'delete'])\n"):
            with self.subTest(extra=extra):
                bad = source.replace(anchor, anchor.replace("    result", extra + "    result"))
                self.assertTrue(self.boundary_violations(bad))
        self.assertTrue(self.boundary_violations(source.replace("    require_dry_run_allows(args)\n    result", "    result")))

    def test_boundary_check_rejects_alternate_clients(self):
        source = Path(worker.__file__).read_text()
        for extra in ("import urllib3\n", "from subprocess import run\n", "import subprocess as sp\n",
                      "from os import system\n", "import os as o\n",
                      "transport = subprocess\ndef w():\n    transport.run(['kubectl'])\n",
                      "def w():\n    getattr(subprocess, 'run')(['kubectl'])\n", "def w(m=os):\n    m.system('x')\n",
                      "def w():\n    os.spawnvp(0, 'x', ['x'])\n", "def w():\n    os.execle('x', 'x', {})\n", "from kubernetes import client\n", "import importlib\n",
                      "def other():\n    return subprocess.run(['kubectl'])\n", "subprocess.Popen(['x'])\n",
                      "def f():\n    os.system('x')\n", "def f():\n    return __import__('socket')\n"):
            with self.subTest(extra=extra):
                self.assertTrue(self.boundary_violations(source + "\n" + extra), extra)

    def test_guard_refuses_conflicting_or_duplicate_dry_run_flags(self):
        os.environ[worker.DRY_RUN_ENV] = "1"
        recorder = Recorder(self.cluster)
        for flags in (("--dry-run=server", "--dry-run=none"), ("--dry-run=none", "--dry-run=server"),
                      ("--dry-run=server", "--dry-run=server"), ("--dry-run", "--dry-run=server"),
                      ("--dry-run=client",), ()):
            with self.subTest(flags=flags), self.assertRaisesRegex(ValueError, "dry-run mode"):
                worker.guarded(recorder)("patch", "deployment", worker.TARGET, "--type=json", "-p", "[]", *flags)
            self.assertTrue(is_write(("patch", "deployment", *flags)), flags)
        self.assertEqual(recorder.calls, [])

    def test_dry_run_command_requires_the_mode_env(self):
        with self.assertRaisesRegex(ValueError, "dry-run"):
            worker.require_dry_run_env()
        os.environ[worker.DRY_RUN_ENV] = "1"
        worker.require_dry_run_env()

    def test_dry_run_refuses_without_the_mode_env(self):
        os.environ.pop(worker.DRY_RUN_ENV, None)
        recorder = Recorder(self.cluster)
        with self.assertRaisesRegex(ValueError, "dry-run command requires"):
            worker.dry_run(self.baseline, NEW, self.receipt_path, recorder)
        self.assertEqual(recorder.calls, [])
        baseline = Path(self.tmp.name) / "baseline.json"
        baseline.write_text(json.dumps(self.baseline))
        env = {k: v for k, v in os.environ.items() if k != worker.DRY_RUN_ENV}
        result = subprocess.run([sys.executable, worker.__file__, "dry-run", "--baseline", str(baseline), "--image", NEW,
                                 "--receipt", str(self.receipt_path)], capture_output=True, text=True, env=env)
        self.assertEqual(result.returncode, 1)
        self.assertIn("dry-run command requires", result.stderr)

    def test_any_value_of_the_mode_env_guards_writes(self):
        for value in ("true", "0", ""):
            with self.subTest(value=value):
                os.environ[worker.DRY_RUN_ENV] = value
                with self.assertRaisesRegex(ValueError, "dry-run mode"):
                    worker.deploy(self.baseline, NEW, self.receipt_path, self.cluster)
                with self.assertRaisesRegex(ValueError, "dry-run mode"):
                    worker.guarded(self.cluster)("delete", "deployment", worker.TARGET)
                with self.assertRaisesRegex(ValueError, "dry-run"):
                    worker.require_dry_run_env()
        self.assertEqual(self.cluster.writes, 0)


def worker_env_name():
    return worker.DRY_RUN_ENV


class DormantT4Tests(unittest.TestCase):
    def setUp(self):
        self.cluster = Cluster()
        self.t4 = self.cluster.siblings[-1]
        self.t4["metadata"]["generation"] = 2
        self.t4["status"] = {"observedGeneration": 2}
        labels = {"app.kubernetes.io/instance": worker.T4_TARGET}
        self.t4["spec"]["selector"]["matchLabels"] = labels
        self.t4["spec"]["template"]["metadata"]["labels"] = labels.copy()
        worker.pod_spec(self.cluster.target)["containers"][0]["image"] = NEW
        self.baseline = worker.snapshot(self.cluster)[1]
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.receipt = Path(temp.name) / "receipt.json"

    def repin(self, image=NEW, *, rehearsal=False):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            worker.repin_t4(self.baseline, image, self.receipt, self.cluster, rehearsal=rehearsal)
        self.assertNotIn("do-not-print-this", output.getvalue())
        return json.loads(self.receipt.read_text())

    def test_repins_only_t4_without_scaling_or_restarting_primary(self):
        primary, other = copy.deepcopy([self.cluster.target, self.cluster.siblings[0]])
        expected = copy.deepcopy(self.t4)
        worker.pod_spec(expected)["containers"][0]["image"] = NEW
        receipt = self.repin()
        self.assertEqual(self.cluster.writes, 1)
        self.assertEqual(self.cluster.target, primary)
        self.assertEqual(self.cluster.siblings[0], other)
        self.assertEqual(self.t4, expected)
        worker.verify_t4(receipt, self.cluster)
        with self.assertRaisesRegex(ValueError, "post-roll"):
            worker.pod_spec(self.cluster.target)["containers"][0]["image"] = THIRD
            worker.verify_t4(receipt, self.cluster)

    def test_server_rehearsal_and_dry_run_command_boundary(self):
        with self.assertRaisesRegex(ValueError, "requires"):
            self.repin(rehearsal=True)
        with mock.patch.dict(os.environ, {worker.DRY_RUN_ENV: "1"}):
            self.assertTrue(self.repin(rehearsal=True)["patch"])
            with self.assertRaisesRegex(ValueError, "refused in dry-run"):
                self.repin()
        self.assertEqual(self.cluster.writes, 0)
        self.assertEqual(worker.pod_spec(self.t4)["containers"][0]["image"], OLD)

    def test_refuses_different_candidate_and_shared_or_cas_drift(self):
        with self.assertRaisesRegex(ValueError, "match the admitted primary"):
            self.repin(THIRD)
        self.cluster.drift_on_consumer_read = 3  # final read after server admission
        with self.assertRaisesRegex(ValueError, "consumer drift"):
            self.repin()
        self.cluster.drift_on_consumer_read = 0
        self.baseline = worker.snapshot(self.cluster)[1]
        self.cluster.drift_on_patch = True
        with self.assertRaisesRegex(ValueError, "API conflict"):
            self.repin()
        self.assertEqual(self.cluster.writes, 0)

    def test_refuses_t4_not_proven_dormant(self):
        self.t4["spec"]["replicas"] = 1
        with self.assertRaisesRegex(ValueError, "scaled to zero"):
            self.repin()
        self.t4["spec"]["replicas"] = 0
        self.t4["status"]["observedGeneration"] = 1
        with self.assertRaisesRegex(ValueError, "observed scaled to zero"):
            self.repin()
        self.t4["status"]["observedGeneration"] = 2
        self.cluster.pods = [{"metadata": {"deletionTimestamp": "2026-12-01T00:00:00Z"}}]
        with self.assertRaisesRegex(ValueError, "has pods"):
            self.repin()
        self.cluster.pods = []
        self.cluster.hpas.append(hpa(worker.T4_TARGET))
        with self.assertRaisesRegex(ValueError, "must not be autoscaled"):
            self.repin()
        self.assertEqual(self.cluster.writes, 0)

    def test_refuses_admission_mutation_without_writing(self):
        self.cluster.admission_mutates = True
        with self.assertRaisesRegex(ValueError, "admission dry-run changed"):
            self.repin()
        self.assertEqual(self.cluster.writes, 0)

    def test_refuses_deployment_metadata_drift_the_spec_hash_misses(self):
        self.cluster.annotate = "dry-run"
        with self.assertRaisesRegex(ValueError, "changed T4 metadata"):
            self.repin()
        self.assertEqual(self.cluster.writes, 0)
        self.cluster.annotate = "write"
        with self.assertRaisesRegex(ValueError, "stop and escalate"):
            self.repin()
        self.cluster.annotate = None
        receipt = json.loads(self.receipt.read_text())
        with self.assertRaisesRegex(ValueError, "metadata drift"):
            worker.verify_t4(receipt, self.cluster)
        self.t4["metadata"]["annotations"] = {"deployment.kubernetes.io/revision": "9"}
        worker.verify_t4(receipt, self.cluster)


class WorkflowTests(unittest.TestCase):
    """Integration tripwires complement the behavioral API tests; no cloud approval simulation."""

    @classmethod
    def setUpClass(cls):
        cls.workflow = yaml.safe_load(Path(__file__).parents[1].joinpath("workflows/gcp_diarizer.yml").read_text())
        cls.steps = cls.workflow["jobs"]["deploy"]["steps"]

    def step(self, name):
        return next(s for s in self.steps if s.get("name") == name)

    def replay_rollout(self, *, revoke_credentials=False, ready_at=4800, report_unauthorized=False, pending_t4=False, deadline=False):
        step = self.step("Verify rollout")
        # Run the workflow shell with a virtual clock and a Kubernetes client fixture.
        fixture = r"""
unset SECONDS
SECONDS=0
sleep() { SECONDS=$((SECONDS + $1)); }
timeout() { shift; "$@"; }
python3() {
  echo "diagnostics via $auth_mode at ${SECONDS}s"
  if [[ "$REPORT_UNAUTHORIZED" == true ]]; then
    echo 'error: You must be logged in to the server (Unauthorized)' >&2
    return 1
  fi
}
kubectl() {
  case "$1 $2" in
    'config set-credentials')
      [[ "$*" == *'--exec-command=gke-gcloud-auth-plugin'* ]] &&
        [[ "$*" == *'--exec-arg=--use_application_default_credentials'* ]]
      return
      ;;
    'config set-context')
      [[ "$*" == *'--user=rollout-verifier'* ]] || return 2
      auth_mode=refreshable
      return
      ;;
  esac
  if (( SECONDS >= 3600 )) && [[ "$auth_mode" != refreshable || "$REVOKE" == true ]]; then
    echo 'error: You must be logged in to the server (Unauthorized)' >&2
    return 1
  fi
  [[ "$3" == --request-timeout=* ]] || return 2
  case "$4 $5" in
    'rollout status')
      [[ "$7" == --watch=false ]] || return 2
      if [[ "$DEADLINE" == true && "$6" == "deploy/$TARGET_RELEASE" ]]; then
        echo "error: deployment exceeded its progress deadline" >&2
        return 1
      fi
      if (( SECONDS >= READY_AT )) && [[ "$6" != "deploy/$TARGET_RELEASE-t4" ]]; then
        echo "deployment ${6#deploy/} successfully rolled out"
      else
        echo 'Waiting for rollout: 11 out of 12 new replicas have been updated...'
      fi
      ;;
    "get deploy/$TARGET_RELEASE-t4") echo "$T4_REPLICAS" ;;
    "get deploy/$TARGET_RELEASE") echo "worker@$EXPECTED_DIGEST" ;;
    *) return 2 ;;
  esac
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "output"
            output.touch()
            result = subprocess.run(
                ["bash", "-e", "-o", "pipefail", "-c", fixture + step["run"]],
                env=dict(os.environ, SERVICE="batch-pipeline-worker", DEPLOY_ENV="prod",
                         DEPLOY_NAMESPACE=worker.NAMESPACE, TARGET_RELEASE=worker.TARGET,
                         EXPECTED_DIGEST=NEW.split("@")[1], PRESERVE_LIVE="true", auth_mode="static",
                         DEADLINE=str(deadline).lower(), REVOKE=str(revoke_credentials).lower(), READY_AT=str(ready_at), GITHUB_OUTPUT=str(output),
                         REPORT_UNAUTHORIZED=str(report_unauthorized).lower(), T4_REPLICAS=str(int(pending_t4))),
                capture_output=True, text=True, timeout=10,
            )
            return result, output.read_text()

    def test_deadline_requires_receipt_verification_before_capacity_failure(self):
        result, output = self.replay_rollout(deadline=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(output, "gpu_hold=true\n")
        verify = self.step("Verify preserved worker runtime and sibling bindings")
        marker = self.step("Batch rollout held for GPU capacity")
        self.assertIn("worker_image_only.py gpu-hold", verify["run"])
        self.assertLess(self.steps.index(verify), self.steps.index(marker))
        self.assertIn("steps.rollout.outputs.gpu_hold == 'true'", marker["if"])
        self.assertEqual(subprocess.run(["bash", "-ec", marker["run"]]).returncode, 1)
        result, _ = self.replay_rollout(deadline=True, pending_t4=True)
        self.assertNotEqual(result.returncode, 0)

    def test_rollout_reads_and_diagnostics_survive_the_first_credential(self):
        result, output = self.replay_rollout()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("11 out of 12", result.stdout)
        self.assertIn("successfully rolled out", result.stdout)
        self.assertIn("diagnostics via refreshable at 4800s", result.stdout)
        self.assertEqual(output, "")

    def test_rollout_reports_a_revoked_credential_before_the_rollout_deadline(self):
        result, output = self.replay_rollout(revoke_credentials=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("GKE credential expired", result.stderr)
        self.assertIn("diagnostics via refreshable at 3600s", result.stdout)
        self.assertNotIn("timed out waiting", result.stderr)
        self.assertEqual(output, "credential_expired=true\n")
        marker = self.step("GKE rollout credential expired")
        self.assertIn(f"steps.{self.step('Verify rollout')['id']}.outputs.credential_expired == 'true'", marker["if"])
        self.assertEqual(marker["run"], "exit 1")

    def test_credential_loss_during_required_diagnostics_is_classified(self):
        result, output = self.replay_rollout(report_unauthorized=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("successfully rolled out", result.stdout)
        self.assertIn("GKE credential expired", result.stderr)
        self.assertEqual(output, "credential_expired=true\n")

    def test_diagnostics_credential_loss_after_primary_or_t4_timeout(self):
        for pending_t4 in (False, True):
            with self.subTest(pending_t4=pending_t4):
                result, output = self.replay_rollout(
                    ready_at=4800 if pending_t4 else 6000, pending_t4=pending_t4, report_unauthorized=True,
                )
                target = worker.TARGET + ("-t4" if pending_t4 else "")
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"timed out waiting for deploy/{target} to roll out", result.stderr)
                self.assertIn("diagnostics via refreshable at 5400s", result.stdout)
                self.assertIn("GKE credential expired", result.stderr)
                self.assertEqual(output, "credential_expired=true\n")

    def test_pending_rollout_with_valid_credentials_uses_the_full_budget(self):
        result, output = self.replay_rollout(ready_at=6000)
        self.assertEqual(result.returncode, 1)
        self.assertIn("timed out waiting", result.stderr)
        self.assertIn("diagnostics via refreshable at 5400s", result.stdout)
        self.assertEqual(output, "")

    def validation_script(self):
        """The input validation the deploy job delegates to, as a command to execute.

        The step runs the script from an immutable workflow-SHA checkout; these tests run the
        source of truth at .github/scripts/validate_deploy_inputs.sh with the same env inputs.
        """
        step = self.step("Validate Environment Input")
        self.assertIn("bash .github/deploy-inputs/.github/scripts/validate_deploy_inputs.sh", step["run"])
        return "bash " + shlex.quote(str(Path(__file__).resolve().parent / "validate_deploy_inputs.sh"))

    def test_rollback_checks_running_images_before_accepting_gpu_wait(self):
        rollout = self.step("Verify rollout")
        verify = self.step("Verify preserved worker runtime and sibling bindings")
        report = self.step("Verify worker rollback pod images and health")
        self.assertLess(self.steps.index(rollout), self.steps.index(verify))
        self.assertLess(self.steps.index(verify), self.steps.index(report))
        self.assertIn("worker_image_only.py verify", verify["run"])
        self.assertIn("inputs.worker_rollback_receipt != ''", rollout["env"]["WORKER_ROLLBACK"])
        self.assertIn("inputs.worker_rollback_receipt != ''", report["if"])
        self.assertIn("inputs.worker_dry_run != true", report["if"])
        self.assertEqual(report["env"]["IMAGE_DIGEST"], "${{ steps.promote.outputs.image_digest }}")

        labels = {"app": worker.TARGET}
        digest = OLD.split("@")[1]
        primary = deployment()
        primary["spec"]["replicas"] = 3
        primary["metadata"]["generation"] = 7
        primary["status"] = {"observedGeneration": 7, "replicas": 3, "updatedReplicas": 3, "readyReplicas": 2,
                             "availableReplicas": 2, "unavailableReplicas": 1}
        running = {"metadata": {"name": "one", "labels": labels}, "status": {
            "phase": "Running", "containerStatuses": [{"name": "worker", "ready": True, "imageID": OLD}]}}
        second = copy.deepcopy(running)
        second["metadata"]["name"] = "two"
        pending = {"metadata": {"name": "three", "labels": labels},
                   "spec": {"containers": [{"name": "worker", "image": OLD}]},
                   "status": {"phase": "Pending", "conditions": [
                       {"type": "PodScheduled", "status": "False", "reason": "Unschedulable",
                        "message": "0/5 nodes are available: 1 Insufficient nvidia.com/gpu"}]}}
        state = {"deployments": [primary], "pods": [running, second, pending]}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".github").mkdir()
            (root / ".github/firestore-workflow").symlink_to(Path(__file__).resolve().parents[2])
            kubectl = root / "kubectl"
            kubectl.write_text("""#!/bin/bash
case "$1 $2" in
  'config set-credentials'|'config set-context') exit 0 ;;
esac
case "$4 $5 $7" in
  "get deploy/$TARGET_RELEASE json") cat primary.json ;;
  "get deploy/$TARGET_RELEASE jsonpath="*) echo "$PIN" ;;
  "get deploy/$TARGET_RELEASE-t4 -o") echo 0 ;;
  *) exit 1 ;;  # rollout status cannot succeed during the GPU wait
esac
""")
            (root / "primary.json").write_text(json.dumps(primary))
            kubectl.chmod(0o755)
            env = dict(os.environ, PATH=tmp + ":" + os.environ["PATH"], SERVICE="batch-pipeline-worker",
                       TARGET_RELEASE=worker.TARGET, DEPLOY_NAMESPACE=worker.NAMESPACE, DEPLOY_ENV="prod",
                       WORKER_ROLLBACK="true", PRESERVE_LIVE="true", IMAGE_DIGEST=digest, EXPECTED_DIGEST=digest, PIN=OLD)
            # A premature report or a blocking rollout status fails this command.
            subprocess.run(["bash", "-ec", rollout["run"]], cwd=root, env=env, check=True)

            output = root / "rollback-output"
            env["GITHUB_OUTPUT"] = str(output)

            def inspect(rollback=True):
                output.write_text("")
                (root / "state.json").write_text(json.dumps(state))
                script = report["run"].strip() + " --k8s-state state.json"
                if not rollback:
                    script = script.replace(' --worker-rollback-digest "${IMAGE_DIGEST:?}"', '')
                return subprocess.run(["bash", "-ec", script], cwd=root, env=env, capture_output=True, text=True)

            result = inspect()
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("waiting for GPU", result.stdout)
            self.assertEqual(output.read_text(), "gpu_hold=true\n")
            marker = self.step("Batch rollout held for GPU capacity")
            restored = self.step("restored_capacity_held")
            self.assertLess(self.steps.index(report), self.steps.index(restored))
            self.assertLess(self.steps.index(restored), self.steps.index(marker))
            self.assertEqual(restored["if"], f"steps.{report['id']}.outputs.gpu_hold == 'true' && inputs.worker_dry_run != true")
            summary = root / "summary"
            subprocess.run(["bash", "-ec", restored["run"]], check=True,
                           env=dict(env, GITHUB_STEP_SUMMARY=str(summary)))
            self.assertIn("Rollback restored", summary.read_text())
            self.assertIn("GPU capacity", summary.read_text())
            self.assertIn("steps.rollout.outputs.gpu_hold != 'true'", report["if"])
            self.assertEqual(marker["if"], "(steps.rollout.outputs.gpu_hold == 'true' || "
                             f"steps.{report['id']}.outputs.gpu_hold == 'true') && inputs.worker_dry_run != true")
            self.assertEqual(inspect(rollback=False).returncode, 1)
            self.assertEqual(output.read_text(), "")

            with mock.patch.dict(second["status"]["containerStatuses"][0], ready=False):
                unready = inspect()
                self.assertEqual(unready.returncode, 1)
                self.assertIn("rollback worker not ready", unready.stdout)
                self.assertEqual(output.read_text(), "")

            # HPA adds the pending pod between the first deployment and pod reads.
            before = copy.deepcopy(primary)
            before["spec"]["replicas"] = 2
            before["status"].update(updatedReplicas=2, unavailableReplicas=0)
            kubectl.write_text("""#!/usr/bin/env python3
import json, sys
from pathlib import Path
resource = sys.argv[4]
calls = Path("calls")
with calls.open("a") as log:
    print(resource, file=log)
snapshots = json.loads(Path("snapshots.json").read_text())
index = calls.read_text().splitlines().count(resource) - 1
print(json.dumps({"items": snapshots[index].get(resource, [])}))
""")

            def live_report(snapshots):
                output.write_text("")
                (root / "calls").write_text("")
                (root / "snapshots.json").write_text(json.dumps(snapshots))
                result = subprocess.run(["bash", "-ec", report["run"]], cwd=root, env=env,
                                        capture_output=True, text=True)
                calls = (root / "calls").read_text().splitlines()
                self.assertEqual(calls.count("deployments"), len(snapshots))
                self.assertEqual(calls.count("pods"), len(snapshots))
                return result

            scheduled = copy.deepcopy(pending)
            scheduled["spec"]["nodeName"] = "gpu-node"
            scheduled["status"] = {"phase": "Pending"}
            warming = copy.deepcopy(running)
            warming["metadata"]["name"] = "three"
            warming["status"]["containerStatuses"][0]["ready"] = False
            ready = copy.deepcopy(warming)
            ready["status"]["containerStatuses"][0]["ready"] = True
            complete = copy.deepcopy(primary)
            complete["status"].update(readyReplicas=3, availableReplicas=3, unavailableReplicas=0)
            started = live_report([
                dict(state, pods=[running, second, scheduled]),
                dict(state, pods=[running, second, warming]),
                dict(state, deployments=[complete], pods=[running, second, ready]),
            ])
            self.assertEqual(started.returncode, 0, started.stdout + started.stderr)

            self.assertEqual(output.read_text(), "")

            skew = dict(state, deployments=[before])
            recovered = live_report([skew, state])
            self.assertEqual(recovered.returncode, 0, recovered.stdout + recovered.stderr)
            self.assertIn("waiting for GPU", recovered.stdout)
            self.assertEqual(output.read_text(), "gpu_hold=true\n")
            # Scale-down removes the pending pod before the deployment read catches up.
            fewer = dict(state, pods=[running, second])
            scaled_down = live_report([fewer, dict(fewer, deployments=[before])])
            self.assertEqual(scaled_down.returncode, 0, scaled_down.stdout + scaled_down.stderr)
            self.assertNotIn("waiting for GPU", scaled_down.stdout)
            exhausted = live_report([skew] * 3)
            self.assertEqual(exhausted.returncode, 1)
            self.assertIn("inconsistent with deployment counts", exhausted.stdout)
            with mock.patch.dict(second["status"]["containerStatuses"][0], imageID=NEW):
                self.assertEqual(live_report([skew]).returncode, 1)
                self.assertEqual(output.read_text(), "")

            for image_id in (NEW, ""):
                with mock.patch.dict(second["status"]["containerStatuses"][0], imageID=image_id):
                    self.assertIn("FAIL [two]", inspect().stdout)
            with mock.patch.dict(primary["status"], observedGeneration=6):
                self.assertEqual(inspect().returncode, 1)
            with mock.patch.dict(pending["spec"]["containers"][0], image=NEW):
                self.assertEqual(inspect().returncode, 1)
            pending["status"]["conditions"][0]["message"] = "Insufficient cpu"
            self.assertEqual(inspect().returncode, 1)

    def test_default_helm_path_and_success_only_writer_keep_existing_controls(self):
        helm = self.step("Deploy Diarizer to GKE cluster using Helm")
        writer = self.step("Deploy worker image preserving live runtime")
        self.assertEqual(
            helm["if"],
            "inputs.mode != 'publish-only' && inputs.mode != 'worker-depth-only' && inputs.mode != 'worker-env-primary' && inputs.mode != 'worker-t4-repin' && "
            "inputs.preserve_live_worker != true && steps.proof.outcome == 'success' && inputs.worker_dry_run != true",
        )
        self.assertEqual(
            writer["if"],
            "inputs.mode != 'publish-only' && inputs.preserve_live_worker == true && steps.proof.outcome == 'success' "
            "&& inputs.worker_dry_run != true",
        )
        self.assertIn('helm -n "$DEPLOY_NAMESPACE" upgrade --install', helm["run"])
        self.assertIn("environment", self.workflow["jobs"]["deploy"])
        self.assertFalse(self.workflow["concurrency"]["cancel-in-progress"])
        # Per-surface prod locks (2026-12-02): batch writers serialize on the worker's own release lock.
        self.assertIn("format('deploy-gke-{0}-{1}', github.event.inputs.service || 'diarizer', "
                      "github.event.inputs.environment)", self.workflow["concurrency"]["group"])
        self.assertNotIn("'prod-train'", self.workflow["concurrency"]["group"])
        names = [s.get("name") for s in self.steps]
        for gate in ("Select merged production source and image tag", "Verify serving Firestore indexes", "Verify promoted worker digest"):
            self.assertLess(names.index(gate), names.index(writer["name"]))
        # No always(), continue-on-error, or second job can route around a failed gate.
        self.assertNotIn("continue-on-error", writer)
        self.assertEqual(set(self.workflow["jobs"]), {
            "deploy", "worker-env-rehearsal", "batch-worker-provenance", "record-seal-image-only", "record-seal-cronjob-plan",
        })
        self.assertEqual(self.workflow["jobs"]["record-seal-image-only"]["if"],
                         "inputs.mode == 'record-seal-image-only' && inputs.worker_dry_run != true")
        self.assertEqual(
            self.workflow["jobs"]["deploy"]["if"],
            "inputs.mode != 'record-seal-image-only' && inputs.mode != 'record-seal-cronjob-plan' && !cancelled() && inputs.mode != 'worker-env-only' && inputs.mode != 'worker-env-fixture-inverse' "
            "&& (needs.batch-worker-provenance.result == 'success' "
            "|| needs.batch-worker-provenance.result == 'skipped')",
        )
        self.assertEqual(self.workflow["jobs"]["worker-env-rehearsal"]["if"],
                         "inputs.mode == 'worker-env-only' || inputs.mode == 'worker-env-fixture-inverse'")
        # custody C0 (SCA-8610): the protected provenance build is its own gated job, with the
        # approved minimum token permissions, and the deploy job can only start after it succeeds
        # or is skipped. It never touches a cluster or a Helm release.
        provenance = self.workflow["jobs"]["batch-worker-provenance"]
        self.assertEqual(provenance["permissions"],
                         {"contents": "read", "id-token": "write", "attestations": "write"})
        self.assertEqual(self.workflow["jobs"]["deploy"]["permissions"],
                         {"contents": "read", "id-token": "write", "attestations": "read"})
        self.assertEqual(self.workflow["jobs"]["deploy"]["needs"], ["batch-worker-provenance"])
        self.assertIn("inputs.worker_dry_run != true", provenance["if"])
        provenance_text = "\n".join(step.get("run", "") + step.get("uses", "") for step in provenance["steps"])
        for mutation in ("helm -n", "kubectl", "get-gke-credentials", "rollout status"):
            self.assertNotIn(mutation, provenance_text)
        immutable = self.step("Checkout immutable worker image-only control")
        self.assertEqual(immutable["with"]["ref"], "${{ github.workflow_sha }}")
        self.assertEqual(immutable["with"]["sparse-checkout"], "/.github/scripts/worker_image_only.py")
        self.assertFalse(immutable["with"]["sparse-checkout-cone-mode"])
        self.assertNotIn(".github/scripts", self.step("Checkout immutable Firestore gate controls")["with"]["sparse-checkout"])
        self.assertIn("--rollback-receipt", writer["run"])

    def test_t4_mode_only_accepts_merged_prod_digest_repin_scope(self):
        script = self.validation_script()
        expected = {
            "SERVICE": "batch-pipeline-worker", "MODE": "worker-t4-repin", "GITHUB_REF": "refs/heads/main",
            "SOURCE_REF": "a" * 40, "CANDIDATE_DIGEST": "sha256:" + "1" * 64, "LIVE_BASELINE": "{}",
        }
        for change, admitted in (
            ({}, True),
            ({"DRY_RUN": "true"}, True),
            ({"T4_OPERATION": "plan"}, True),
            ({"T4_OPERATION": "apply"}, True),
            ({"T4_OPERATION": "apply", "DRY_RUN": "true"}, False),
            ({"T4_OPERATION": "invalid"}, False),
            ({"T4_OPERATION": "apply", "MODE": "standard"}, False),
            ({"T4_OPERATION": "apply", "MODE": "worker-depth-only"}, False),
            ({"T4_OPERATION": "apply", "MODE": "worker-env-primary"}, False),
            ({"ENV_CHANGE": '{"key":"GCS_BUCKET_NAME","from":"","to":"reviewed"}'}, False),
            ({"T4_OPERATION": "apply", "MODE": "publish-only"}, False),
            ({"SERVICE": "diarizer"}, False),
            ({"GITHUB_REF": "refs/heads/unmerged"}, False),
            ({"BREAK_GLASS_LOCK": "true"}, False),
            ({"SOURCE_REF": "main"}, False),
            ({"CANDIDATE_DIGEST": ""}, False),
            ({"LIVE_BASELINE": ""}, False),
            ({"PRESERVE_LIVE": "true"}, False),
            ({"ROLLBACK_RECEIPT": "{}"}, False),
            ({"TARGET_DEPTH": "3"}, False),
            ({"TEST_ENVIRONMENT": "development"}, False),
        ):
            with self.subTest(change=change):
                environment = change.get("TEST_ENVIRONMENT", "prod")
                code = script.replace("${{ github.event.inputs.environment }}", environment).replace("${{ inputs.environment }}", environment)
                result = subprocess.run(
                    ["bash", "-e", "-c", code], env=expected | {"DEPLOY_ENVIRONMENT": environment} | change, capture_output=True,
                )
                self.assertEqual(result.returncode == 0, admitted, result.stderr.decode())

    def test_t4_workflow_keeps_other_writers_and_checks_separate(self):
        for name in ("Build and Push Docker image", "Deploy Diarizer to GKE cluster using Helm", "Verify rollout"):
            self.assertIn("inputs.mode != 'worker-t4-repin'", self.step(name)["if"])
        rehearsal = self.step("Dry-run the dormant T4 image repin")
        self.assertEqual(rehearsal["if"], "inputs.mode == 'worker-t4-repin' && inputs.t4_operation != 'apply' && steps.proof.outcome == 'success'")
        self.assertEqual(rehearsal["env"][worker.DRY_RUN_ENV], "1")
        self.assertIn("worker_image_only.py dry-run-t4", rehearsal["run"])
        writer = self.step("Repin only the dormant T4 worker")
        self.assertEqual(
            writer["if"],
            "inputs.mode == 'worker-t4-repin' && inputs.t4_operation == 'apply' && steps.proof.outcome == 'success' && inputs.worker_dry_run != true",
        )
        self.assertIn("worker_image_only.py repin-t4", writer["run"])
        self.assertIn("rollout status deploy/prod-omi-batch-pipeline-worker-t4", writer["run"])
        self.assertIn("worker_image_only.py verify-t4", writer["run"])
        names = [step.get("name") for step in self.steps]
        for gate in ("Select merged production source and image tag", "Verify serving Firestore indexes", "Verify promoted worker digest"):
            self.assertLess(names.index(gate), names.index(rehearsal["name"]))
        self.assertIn(
            "git merge-base --is-ancestor a132bc69a99ed9c6ec7121b2f6f0cb50c54ff06a",
            self.step("Select merged production source and image tag")["run"],
        )

    def test_t4_rehearsal_does_not_fire_the_deployment_notifier(self):
        condition = self.step("Notify deployment status on Telegram")["if"]
        self.assertIn("!(inputs.mode == 'worker-t4-repin' && inputs.t4_operation != 'apply')", condition)

    def test_input_validation_executes_and_refuses_wrong_scope(self):
        script = self.validation_script()
        for environment, service, preserve, baseline, expected in (
            ("prod", "batch-pipeline-worker", "true", "{}", 0),
            ("development", "batch-pipeline-worker", "true", "{}", 1),
            ("prod", "diarizer", "true", "{}", 1),
            ("prod", "batch-pipeline-worker", "true", "", 1),
            ("prod", "diarizer", "false", "", 0),
            ("development", "diarizer", "false", "{}", 1),
        ):
            with self.subTest(environment=environment, service=service, preserve=preserve):
                result = subprocess.run(
                    ["bash", "-e", "-c", script],
                    env={"DEPLOY_ENVIRONMENT": environment, "SERVICE": service, "PRESERVE_LIVE": preserve,
                         "LIVE_BASELINE": baseline, "ROLLBACK_RECEIPT": ""},
                    capture_output=True,
                )
                self.assertEqual(result.returncode, expected)

    def test_failed_source_ancestry_or_invalid_ref_cannot_reach_writer(self):
        script = self.step("Select merged production source and image tag")["run"]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            git = root / "git"
            git.write_text(
                '#!/bin/bash\n'
                'if [[ "$1" == merge-base ]]; then exit 1; fi\n'
                'if [[ "$1" == rev-parse ]]; then echo aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa; fi\n'
            )
            git.chmod(0o755)
            for ref in ("unmerged-branch", "b" * 40):
                marker = root / "writer-reached"
                result = subprocess.run(
                    ["bash", "-e", "-c", script + '\nprintf writer > "$WRITE_MARKER"\n'],
                    env={
                        "PATH": str(root) + os.pathsep + os.defpath,
                        "DEPLOY_ENVIRONMENT": "prod",
                        "DEPLOY_REF": ref,
                        "PRESERVE_LIVE": "true",
                        "MODE": "standard",
                        "GITHUB_OUTPUT": str(root / "output"),
                        "WRITE_MARKER": str(marker),
                    },
                    capture_output=True,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(marker.exists())

    def test_source_floor_refusal_precedes_forward_and_reverse_writer(self):
        script = self.step("Select merged production source and image tag")["run"]
        floor = "f3902ec5435809d95ac7c15f6be7e9f056564d3d"
        self.assertIn(f"git merge-base --is-ancestor {floor}", script)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            git = root / "git"
            git.write_text(
                '#!/bin/bash\n'
                f'if [[ "$1" == merge-base && "$3" == {floor} ]]; then exit 1; fi\n'
                'if [[ "$1" == rev-parse ]]; then echo aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa; fi\n'
            )
            git.chmod(0o755)
            marker = root / "writer-reached"
            result = subprocess.run(
                ["bash", "-e", "-c", script + '\nprintf writer > "$WRITE_MARKER"\n'],
                env={"PATH": str(root) + os.pathsep + os.defpath, "DEPLOY_ENVIRONMENT": "prod", "DEPLOY_REF": "b" * 40,
                     "PRESERVE_LIVE": "true", "MODE": "standard", "GITHUB_OUTPUT": str(root / "output"), "WRITE_MARKER": str(marker)},
                capture_output=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(marker.exists())

    def test_rollback_checks_ancestry_without_checking_out_prior_files(self):
        script = self.step("Select merged production source and image tag")["run"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            git = root / "git"
            git.write_text(
                '#!/bin/bash\n'
                'echo "$@" >> calls\n'
                'case "$1" in\n'
                '  checkout) exit 1 ;;\n'
                '  cat-file) echo commit ;;\n'
                '  rev-parse) echo "${2%%^*}" ;;\n'
                'esac\n'
            )
            git.chmod(0o755)
            sha = "b" * 40
            result = subprocess.run(["bash", "-ec", script], cwd=tmp, capture_output=True,
                                    env={"PATH": tmp + os.pathsep + os.defpath, "DEPLOY_ENVIRONMENT": "prod",
                                         "DEPLOY_REF": sha, "PRESERVE_LIVE": "true", "MODE": "standard",
                                         "ROLLBACK_DIGEST": OLD.split("@")[1], "GITHUB_OUTPUT": "output"})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("source_sha=" + sha, (root / "output").read_text())
            self.assertIn(f"merge-base --is-ancestor {sha} origin/main", (root / "calls").read_text())

    def test_rollback_resolves_only_the_prior_digest_and_never_builds(self):
        for step in (self.workflow["jobs"]["batch-worker-provenance"], self.step("Build and Push Docker image")):
            self.assertIn("inputs.worker_rollback_receipt == ''", step["if"])
        validate = self.step("Validate Environment Input")["run"].replace(
            "bash .github/deploy-inputs/.github/scripts/validate_deploy_inputs.sh", self.validation_script())
        digest = OLD.split("@")[1]
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out"
            env = dict(PATH=os.environ["PATH"], DEPLOY_ENVIRONMENT="prod", SERVICE="batch-pipeline-worker",
                       PRESERVE_LIVE="true", LIVE_BASELINE="{}", SOURCE_REF="a" * 40, GITHUB_OUTPUT=str(output))
            for image, supplied, ok in ((OLD, digest, True), (OLD, "", True), (NEW, digest, False),
                                        (OLD.replace("based-hardware", "other"), "", False), ("latest", "", False)):
                output.write_text("")
                result = subprocess.run(["bash", "-ec", validate], cwd=tmp, capture_output=True,
                                        env=dict(env, CANDIDATE_DIGEST=supplied,
                                                 ROLLBACK_RECEIPT=json.dumps({"before": {"image": image}})))
                self.assertEqual(result.returncode == 0, ok, result.stderr)
                self.assertEqual(output.read_text().strip(), "rollback_digest=" + digest if ok else "")
            # No Dockerfile or Helm overlay exists in this checkout.
            for pin, ok in ((digest, True), ("", False)):
                result = subprocess.run(["bash", "-ec", self.step("Resolve deployment target")["run"]],
                                        cwd=tmp, capture_output=True, env=dict(env, ROLLBACK_DIGEST=pin,
                                        DEPLOY_ENV="prod", GCP_PROJECT_ID="based-hardware"))
                self.assertEqual(result.returncode == 0, ok, result.stderr)
        verify = self.step("Verify preserved worker runtime and sibling bindings")
        self.assertEqual(verify["env"]["ROLLBACK_DIGEST"], "${{ steps.validate.outputs.rollback_digest }}")
        self.assertIn('--rollback-digest "$ROLLBACK_DIGEST"', verify["run"])

    def test_rollback_input_requires_same_preserve_path_and_explicit_source_digest(self):
        script = self.validation_script()
        for preserve, ref, image, break_glass, expected in (
            ("true", "a" * 40, "sha256:" + "1" * 64, "false", 0),
            ("false", "a" * 40, "sha256:" + "1" * 64, "false", 1),
            ("true", "main", "sha256:" + "1" * 64, "false", 1),
            ("true", "a" * 40, "", "false", 1),
            ("true", "a" * 40, "sha256:" + "1" * 64, "true", 1),
        ):
            with self.subTest(preserve=preserve, ref=ref, image=image):
                result = subprocess.run(["bash", "-e", "-c", script],
                    env={"DEPLOY_ENVIRONMENT": "prod", "SERVICE": "batch-pipeline-worker", "PRESERVE_LIVE": preserve,
                         "LIVE_BASELINE": "{}", "ROLLBACK_RECEIPT": "{}", "SOURCE_REF": ref, "CANDIDATE_DIGEST": image,
                         "BREAK_GLASS_LOCK": break_glass}, capture_output=True)
                self.assertEqual(result.returncode, expected)


    # --- dry-run mode (SCA-2944; David 2026-11-19) -------------------------------------------

    WRITE_MARKERS = ("worker_image_only.py deploy", "worker_image_only.py repin-t4", "worker_depth_only.py", "worker_env_primary.py", "helm ", "docker push", "docker build ", "docker tag ", "docker buildx build",
                     "gsutil", "kubectl patch", "kubectl apply",
                     "kubectl replace", "kubectl scale", "kubectl delete", "kubectl create", "rollout restart",
                     "kubectl set ", "kubectl annotate", "kubectl label")

    # A gcloud segment is a read only when it is `gcloud <groups> <read verb>`, with up to three plain group
    # words and none of them a mutating verb; any other gcloud invocation counts as a write (fail closed).
    GCLOUD_READ = re.compile(r"(?:^|\s)gcloud((?:\s+[a-z][a-z0-9-]*){0,3}?)\s+"
                             r"(describe|list|configure-docker|get-credentials|print-access-token|get-value)(?=\s|$)")
    GCLOUD_MUTATING_WORDS = {"create", "delete", "update", "deploy", "cp", "rm", "mv", "add", "remove", "set", "publish",
                             "pause", "resume", "resize", "import", "export", "patch", "replace", "add-tag", "untag"}

    def gcloud_segment_reads(self, segment):
        match = self.GCLOUD_READ.search(segment)
        return bool(match) and not (set(match.group(1).split()) & self.GCLOUD_MUTATING_WORDS)

    # A kubectl segment is a read only when its verb (the first non-flag word after kubectl) is one of these.
    READ_VERBS = {"get", "describe", "auth", "config", "version", "wait", "logs", "top"}

    def kubectl_segment_reads(self, segment):
        words = segment.split()
        after = words[words.index("kubectl") + 1:]
        skip = False
        for word in after:
            if skip:
                skip = False
                continue
            if word in ("-n", "--namespace", "--context", "--request-timeout"):
                skip = True
                continue
            if word.startswith("-"):
                # Fail closed: before the verb, only reviewed global flags; an unknown one may take a value
                # that looks like a read verb (`kubectl --as get delete ...`).
                if word.split("=", 1)[0] in ("-n", "--namespace", "--context", "--request-timeout") and "=" in word:
                    continue
                return False
            if word == "rollout":
                rest = after[after.index("rollout") + 1:]
                return bool(rest) and rest[0] == "status"
            if word == "auth":
                rest = after[after.index("auth") + 1:]
                return bool(rest) and rest[0] in ("can-i", "whoami")
            return word in self.READ_VERBS
        return False

    def writes(self, run):
        if any(m in run for m in self.WRITE_MARKERS):
            return True
        # Fail closed: every kubectl invocation, split on shell separators, must be a known read.
        for segment in re.split(r"&&|\|\||;|\||\$\(|`|\n", run):
            if re.search(r"(^|\s)kubectl(\s|$)", segment) and not self.kubectl_segment_reads(segment.strip().strip('"')):
                return True
            if re.search(r"(^|\s)gcloud(\s|$)", segment) and not self.gcloud_segment_reads(segment.strip().strip('"')):
                return True
        return False

    def test_unknown_kubectl_verbs_count_as_writes(self):
        for run in ("kubectl -n x rollout undo deploy/y", "kubectl patch deploy y", "kubectl cordon n", "kubectl drain n",
                    "kubectl get pods; kubectl rollout undo deploy/x", "kubectl get deploy x && kubectl cordon n",
                    "x=$(kubectl -n ns scale deploy/y --replicas=0)", "docker build -t i .", "docker tag a b"):
            self.assertTrue(self.writes(run), run)
        for run in ("kubectl -n x get deploy y -o json", "kubectl -n x rollout status deploy/y --timeout=1s",
                    "kubectl auth can-i patch deploy"):
            self.assertFalse(self.writes(run), run)
        self.assertTrue(self.writes("kubectl auth reconcile -f rbac.yaml"))
        for run in ("kubectl --as get delete deployment/x", "kubectl --as=get delete deployment/x",
                    "kubectl -s get delete deployment/x", "kubectl --kubeconfig get patch deploy x"):
            self.assertTrue(self.writes(run), run)

    def test_unknown_gcloud_verbs_count_as_writes(self):
        for run in ("gcloud dns record-sets create x", "gcloud pubsub topics publish t --message m",
                    "x=$(gcloud scheduler jobs pause j)", "gcloud storage cp a gs://b"):
            self.assertTrue(self.writes(run), run)
        for run in ("gcloud auth configure-docker", "image_digest=\"$(gcloud container images describe \"$image\" --format='value(x)')\"",
                    "gcloud run services list --region r"):
            self.assertFalse(self.writes(run), run)

    # One argument: a bare word, an env expansion, or a double-quoted string of literals and env
    # expansions. No shell separators, pipes, command substitution or backticks anywhere.
    _ARG = r'(?:(?:[^;&|`$()<>\\\'"\s]|\$\{?[A-Z_]+\}?)+|"(?:[^"`$\\;&|()]|\$\{?[A-Z_]+\}?)*")'
    DRY_RUN_STEP_LINE = re.compile(
        r"^(?:set -euo pipefail|umask 077|fi|\{|\}(?: >> \"\$GITHUB_STEP_SUMMARY\")?|rollback_args=\(\)"
        r"|rollback_args=\(--rollback-receipt " + _ARG + r"\)"
        r"|if \[\[ -n " + _ARG + r" \]\]; then"
        r"|echo " + _ARG + r" > " + _ARG
        + r"|echo '[^']*'"
        r"|cat " + _ARG
        + r"|python3 \.github/worker-workflow/\.github/scripts/worker_image_only\.py dry-run \\"
        r"|\"\$\{rollback_args\[@\]\}\" \\"
        r"|--[a-z-]+ " + _ARG + r"(?: \\| \| tee " + _ARG + r")"
        r")$")

    def test_dry_run_step_allowlist_rejects_chained_commands(self):
        for line in ("echo x; python3 evil.py", "cat a && python3 evil.py", "--receipt r | sh", "echo $(python3 evil.py)",
                     "echo `id`"):
            self.assertIsNone(self.DRY_RUN_STEP_LINE.match(line), line)

    def test_dry_run_step_runs_only_allowlisted_commands(self):
        body = self.step("Dry-run worker image preserving live runtime")["run"]
        allowed = self.DRY_RUN_STEP_LINE
        for line in (l.strip() for l in body.splitlines()):
            if line:
                self.assertRegex(line, allowed)
        self.assertFalse(self.writes(body))

    # Reviewed uses: actions, pinned with their exact ref, that read, authenticate or report only; any other
    # uses: step (or a ref change) must exclude the mode.
    READ_ONLY_ACTIONS = {
        "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1",
        "./.github/firestore-workflow/.github/actions/firestore-readiness",
        "google-github-actions/auth@9f7340860df7cdfaba9f643d21e26ff0024a5e77",
        "google-github-actions/setup-gcloud@aa5489c8933f4cc7a4f7d45035b3b1440c9c10db",
        "google-github-actions/get-gke-credentials@3da1e46a907576cefaa90c484278bb5b259dd395",
        "BasedHardware/omi/.github/actions/deployment-summary@979b573718fd74b31edab3530adf2ed6082622dc",
        "BasedHardware/omi/.github/actions/deployment-notifier@979b573718fd74b31edab3530adf2ed6082622dc",
    }

    EXCLUSION = "inputs.worker_dry_run != true"

    @classmethod
    def excludes_dry_run(cls, condition):
        """True only when the step condition is the exclusion itself or `<guard> && <exclusion>` with no
        top-level `||` in the guard, so it is provably false when worker_dry_run is true."""
        condition = str(condition or "").strip()
        if condition == cls.EXCLUSION:
            return True
        suffix = " && " + cls.EXCLUSION
        if not condition.endswith(suffix) or "${{" in condition:
            return False
        guard, depth = condition[: -len(suffix)], 0
        for i, char in enumerate(guard):
            depth += {"(": 1, ")": -1}.get(char, 0)
            if depth < 0 or (depth == 0 and guard.startswith("||", i)):
                return False
        return depth == 0

    # Every run: step, in any job, that is NOT excluded from dry-run mode, pinned by position, name and the
    # sha256 of its exact script. A new or moved step, or any edit to one of these scripts, fails here until it
    # is reviewed for writes (fail closed), whatever it calls.
    DRY_RUN_REACHABLE_RUN_STEPS = {
        ('record-seal-cronjob-plan', 6, 'Verify pinned build and rehearse three templates'): "060ee195bfd884b0833725c3e15d9c05e249bd013946fe3eced2df579f65fa61",
        ('record-seal-cronjob-plan', 4, None): "b914bbfd98dbac5efb026d300ac824e7487aa56f30746335509e00c330da7fef",
        ('record-seal-cronjob-plan', 1, 'Require reviewed plan and live Release controls'): "5da95176c8b9cf6fa6aef70f7ca2caa1c59177b037673becd8c9aefcaa0d5a66",
        ('worker-env-rehearsal', 0, 'Validate production rehearsal inputs'): "4d08f5a323522624a1df7a77d9888b0d4767fba19fd02762962790d53129cbf2",
        ('worker-env-rehearsal', 4, 'Rehearse forward and round-trip env patches'): "33459ca849b925ab24d10ada83a624bbdf0b6108de3f4b3a6da819318254539a",
        ('worker-env-rehearsal', 5, 'Rehearse standalone inverse on isolated fixtures'): "e993745d9cc2eec7292be9c8d8b5aa433dce51f576f7a76896daad23da7b54f4",
        ('deploy', 1, 'Validate Environment Input'): "fa45787ed6356de73613d11ec62d26419bb4d64a00a43bd2b85056c0107c6c87",
        ('deploy', 2, 'Delete huge unnecessary tools folder'): "496e7aba08a76c8e0b34f81ecc69e45598d04711050ebe106ba8402639048374",
        ('deploy', 4, "Fetch main's commit history"): "a54be3cdb8e99a486639a452ed3a535f807c2b0d24b18d711c791d621f01efed",
        ('deploy', 5, 'Select merged production source and image tag'): "8b198e9602520496adc3871e8fbfa5a9b8ef90388e6a822c529b4c6a5c4c89f8",
        ('deploy', 10, 'Resolve deployment target'): "97edc7b30cf7c7a1f7b45efa34ac4a703f27be9f513e07d0f14d710e6918b34a",
        ('deploy', 14, None): "b88016e0f07aaff9db04763b6caccc3cb422b2b2254e850c736b7b4ed6399131",
        ('deploy', 17, 'Verify promoted worker digest'): "056e49857ac17eed185f56054b279491c8b1179a2add910494721987d3eca406",
        ('deploy', 18, 'Admit producer-proof contract'): "3aeb57679efe41d3fee284916d1c1679e9f48bacaf5311c805b1fadafee9e8e4",
        ('deploy', 25, 'Dry-run worker image preserving live runtime'): "69e8633b819c9b41d41bdca246ae545afb064f73e4d14ab9f0b33e8129080c94",
        ('deploy', 33, 'Dry-run the dormant T4 image repin'): "79e2c18c35b95cc5bfc964c60df03c62bea7d69c2e014bb695ea7e74524490de",
    }

    @staticmethod
    def step_digest(step):
        # Everything that shapes what the step executes: its script, env, shell and working directory.
        fields = {k: step.get(k) for k in ("run", "env", "shell", "working-directory", "continue-on-error", "if",
                                            "timeout-minutes", "id")}
        return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()

    # Workflow- and job-level execution context (env, defaults, permissions, container, environment) that
    # applies to every dry-run-reachable step; any edit fails here until reviewed.
    DRY_RUN_CONTEXT_DIGEST = "df985a3f656c6c73e86fade73436c8164d35dd9e77e6a7d49a554f8961fcb466"

    def context_digest(self):
        context = {
            "workflow": {k: self.workflow.get(k) for k in ("env", "defaults", "permissions", "concurrency")},
            "jobs": {name: {k: job.get(k) for k in ("env", "defaults", "permissions", "container", "services",
                                                      "environment", "runs-on", "if", "uses", "concurrency",
                                                      "strategy", "continue-on-error", "needs", "timeout-minutes")}
                     for name, job in self.workflow["jobs"].items()},
        }
        return hashlib.sha256(json.dumps(context, sort_keys=True).encode()).hexdigest()

    def test_no_dry_run_reachable_step_continues_on_error(self):
        # A gate that continues on error would let a refused dispatch reach the dry-run step.
        for job in self.workflow["jobs"].values():
            self.assertNotIn("continue-on-error", job)
            for step in job.get("steps", []):
                if not self.excludes_dry_run(step.get("if")):
                    self.assertNotIn("continue-on-error", step, step.get("name") or step.get("uses"))

    # Every uses: step reachable in dry-run mode, pinned by position and the sha256 of its uses, with, env, if
    # and id, so an input edit (a checkout ref, credentials target) fails here until reviewed.
    DRY_RUN_REACHABLE_USES_STEPS = {
        ('record-seal-cronjob-plan', 5, 'google-github-actions/get-gke-credentials@3da1e46a907576cefaa90c484278bb5b259dd395'): "646abab96ee5dd92c9a3348381531533fa930d6745982e5c82ebf40729bec23a",
        ('record-seal-cronjob-plan', 3, 'google-github-actions/setup-gcloud@aa5489c8933f4cc7a4f7d45035b3b1440c9c10db'): "8d21f3b8135daedde11777224146ee31ba4d23ffbc29c93b244f075f3e21fcb6",
        ('record-seal-cronjob-plan', 2, 'google-github-actions/auth@9f7340860df7cdfaba9f643d21e26ff0024a5e77'): "cb3b58ee4f96549be77fb4fe39eac9a0d61ecb2bb8708c472518012f416bf256",
        ('record-seal-cronjob-plan', 0, 'actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1'): "0f52c0aa095fb724debbf26fc438e6da80d902e5f33bb7911059262b4e5016bf",
        ('worker-env-rehearsal', 1, 'actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1'): "0d6635939c5bebdcd2f9f06a2702c14e29f5a0f6c975610f3f3c68fc88a83aa6",
        ('worker-env-rehearsal', 2, 'google-github-actions/auth@9f7340860df7cdfaba9f643d21e26ff0024a5e77'): "cb3b58ee4f96549be77fb4fe39eac9a0d61ecb2bb8708c472518012f416bf256",
        ('worker-env-rehearsal', 3, 'google-github-actions/get-gke-credentials@3da1e46a907576cefaa90c484278bb5b259dd395'): "646abab96ee5dd92c9a3348381531533fa930d6745982e5c82ebf40729bec23a",
        ('deploy', 0, 'actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1'): "afbab5a0a12935ace7ebabe591921a218c288e4e4c719ba349ab63abbd20aed3",
        ('deploy', 3, 'actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1'): "dd2706dc7fffe5f63a0004b8300f3cd03c37001d1b5a4dff2dd41cc389257099",
        ('deploy', 6, 'actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1'): "91dec6fed161ee0d18652191a4e3517be1bf29f907f17cecdbf97cbbec806fa6",
        ('deploy', 7, 'actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1'): "dab69716b879e808afa38f492b13493042954adb9fd20a413549d1313a223458",
        ('deploy', 8, 'actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1'): "b80384aafd33d52a32a81acb7ffe9a115366503fba0cefe2ccb2f3260cc25d39",
        ('deploy', 9, './.github/firestore-workflow/.github/actions/firestore-readiness'): "bc196d6b07b06009eca4e1d26212bfdfb1a6a37ebd28229b48ff8a945f2dc8d5",
        ('deploy', 11, 'google-github-actions/auth@9f7340860df7cdfaba9f643d21e26ff0024a5e77'): "e083acf33a9804c8a8e7ec833a6bcb9a97739d48d70f15a9e2a12e3c900813a9",
        ('deploy', 12, 'google-github-actions/auth@9f7340860df7cdfaba9f643d21e26ff0024a5e77'): "06ef0bcd5e6936a6a17966e7040f25e9a593880128609575b7667c6e8dd76335",
        ('deploy', 13, 'google-github-actions/setup-gcloud@aa5489c8933f4cc7a4f7d45035b3b1440c9c10db'): "49830ccf4f2bc60516f9d084843f9dfbc235fcfbf151977bcc0f22c77847ff0b",
        ('deploy', 19, 'google-github-actions/get-gke-credentials@3da1e46a907576cefaa90c484278bb5b259dd395'): "69eec0cb61be9c7ac8d816500cb832e58f6f3b79df33e1ef62d6d9ad96121b50",
        ('deploy', 35, 'BasedHardware/omi/.github/actions/deployment-summary@979b573718fd74b31edab3530adf2ed6082622dc'): "498ffc07e6298380cd1f1d525e80e4ced421b55f61d1dcd7c8e6a85f1545bdd4",
        ('deploy', 36, 'BasedHardware/omi/.github/actions/deployment-notifier@979b573718fd74b31edab3530adf2ed6082622dc'): "3e4f1023d7be669b318d1bbbbecafdd9f63aa8f8b64f80af6eda38a5c49449ed",
    }

    @staticmethod
    def uses_digest(step):
        fields = {k: step.get(k) for k in ("uses", "with", "env", "if", "id", "continue-on-error", "timeout-minutes")}
        return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()

    def test_uses_steps_reachable_in_dry_run_mode_are_pinned(self):
        reachable = {
            (job_name, index, step["uses"]): self.uses_digest(step)
            for job_name, job in self.workflow["jobs"].items()
            if not self.excludes_dry_run(job.get("if"))
            for index, step in enumerate(job.get("steps", []))
            if "uses" in step and not self.excludes_dry_run(step.get("if"))
        }
        self.assertEqual(reachable, self.DRY_RUN_REACHABLE_USES_STEPS)

    def test_dry_run_execution_context_is_reviewed(self):
        self.assertEqual(self.context_digest(), self.DRY_RUN_CONTEXT_DIGEST)
        # A job-level concurrency block would replace the workflow-level prod-train group for that job.
        for name, job in self.workflow["jobs"].items():
            self.assertNotIn("concurrency", job, name)

    def test_run_steps_reachable_in_dry_run_mode_are_reviewed(self):
        reachable = {
            (job_name, index, step.get("name")): step
            for job_name, job in self.workflow["jobs"].items()
            if not self.excludes_dry_run(job.get("if"))
            for index, step in enumerate(job.get("steps", []))
            if "run" in step and not self.excludes_dry_run(step.get("if"))
        }
        digests = {key: self.step_digest(step) for key, step in reachable.items()}
        self.assertEqual(digests, self.DRY_RUN_REACHABLE_RUN_STEPS)
        self.assertEqual(reachable[("deploy", 14, None)]["run"].strip(), "gcloud auth configure-docker")
        for key, step in reachable.items():
            with self.subTest(step=key):
                self.assertFalse(self.writes(step["run"]))

    def test_gcloud_mutations_count_as_writes(self):
        for run in ("gcloud container clusters resize c --num-nodes 0", "gcloud run deploy x", "gcloud iam roles update r"):
            self.assertTrue(self.writes(run), run)

    def unreviewed_uses(self, workflow):
        """uses: entries, in any job, that can run in dry-run mode without being on the reviewed list."""
        found = []
        for job_name, job in workflow["jobs"].items():
            if self.excludes_dry_run(job.get("if")):
                continue
            if "uses" in job:  # a job-level reusable workflow is unreviewed code
                found.append((job_name, job["uses"]))
            for step in job.get("steps", []):
                if "uses" in step:
                    if step["uses"] not in self.READ_ONLY_ACTIONS and not self.excludes_dry_run(step.get("if")):
                        found.append((job_name, step["uses"]))
                elif "run" not in step:
                    found.append((job_name, step))
        return found

    def test_every_uses_step_is_reviewed_or_excluded_from_dry_run_mode(self):
        self.assertEqual(self.unreviewed_uses(self.workflow), [])

    def test_uses_check_covers_every_job(self):
        for extra in ({"steps": [{"uses": "example/mutating-action@v1"}]}, {"uses": "example/.github/workflows/w.yml@v1"}):
            workflow = copy.deepcopy(self.workflow)
            workflow["jobs"]["extra"] = extra
            self.assertTrue(self.unreviewed_uses(workflow), extra)

    def test_every_write_step_is_excluded_from_dry_run_mode(self):
        writers = [s for s in self.steps if self.writes(s.get("run", ""))]
        self.assertTrue(writers)
        for step in writers:
            with self.subTest(step=step.get("name")):
                self.assertTrue(self.excludes_dry_run(step.get("if")), step.get("if"))
        for name in ("Verify rollout", "Verify preserved worker runtime and sibling bindings"):
            self.assertTrue(self.excludes_dry_run(self.step(name).get("if")))

    def test_exclusion_must_be_a_top_level_conjunct(self):
        for condition in ("inputs.worker_dry_run != true", "a == 1 && inputs.worker_dry_run != true",
                          "(a || b) && inputs.worker_dry_run != true"):
            self.assertTrue(self.excludes_dry_run(condition), condition)
        for condition in (None, "", "always() || inputs.worker_dry_run != true",
                          "a || b && inputs.worker_dry_run != true", "inputs.worker_dry_run != true || always()",
                          "(a && inputs.worker_dry_run != true) || always()", "${{ inputs.worker_dry_run != true }}",
                          "a) || (b && inputs.worker_dry_run != true"):
            self.assertFalse(self.excludes_dry_run(condition), condition)

    def test_dry_run_step_sets_mode_env_and_calls_only_the_dry_run_command(self):
        step = self.step("Dry-run worker image preserving live runtime")
        self.assertEqual(
            step["if"],
            "inputs.mode != 'publish-only' && inputs.preserve_live_worker == true && inputs.worker_dry_run == true "
            "&& steps.proof.outcome == 'success'",
        )
        self.assertEqual(step["env"], {
            "LIVE_BASELINE": "${{ inputs.worker_live_baseline }}",
            "ROLLBACK_RECEIPT": "${{ inputs.worker_rollback_receipt }}",
            "IMAGE_REPOSITORY": "${{ steps.target.outputs.image_repository }}",
            "IMAGE_DIGEST": "${{ steps.promote.outputs.image_digest }}",
            worker_env_name(): "1",
        })
        self.assertIn("worker_image_only.py dry-run", step["run"])
        self.assertFalse(self.writes(step["run"]))
        names = [s.get("name") for s in self.steps]
        for gate in ("Select merged production source and image tag", "Verify serving Firestore indexes", "Verify promoted worker digest"):
            self.assertLess(names.index(gate), names.index(step["name"]))
        self.assertNotIn("continue-on-error", step)

    INPUTS_DIGEST = "fec04ce059141d8a9d4fc97ada52471d10d72022bf7ffdb3d43a9eb1f633a83f"

    def test_registry_read_reachable_in_dry_run_is_time_bounded(self):
        # The mode holds prod-train; a hung registry read must not hold it for the whole job cap.
        step = self.step("Verify promoted worker digest")
        self.assertLessEqual(step.get("timeout-minutes", 999), 5)

    def test_dry_run_input_is_declared_and_validated(self):
        inputs = self.workflow[True]["workflow_dispatch"]["inputs"] if True in self.workflow else self.workflow["on"]["workflow_dispatch"]["inputs"]
        self.assertEqual(inputs["worker_dry_run"]["type"], "boolean")
        self.assertFalse(inputs["worker_dry_run"]["default"])
        self.assertEqual(inputs["t4_operation"]["default"], "plan")
        self.assertEqual(inputs["t4_operation"]["options"], ["plan", "apply"])
        # https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#onworkflow_dispatchinputs
        self.assertLessEqual(len(inputs), 25)  # GitHub.com workflow_dispatch input limit
        # Every input's declaration (type, default, required, options) is reviewed with this mode.
        self.assertEqual(hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest(), self.INPUTS_DIGEST)
        script = self.validation_script()
        digest = "sha256:" + "1" * 64
        for preserve, image, break_glass, receipt, service, expected in (
            ("true", digest, "false", "", "batch-pipeline-worker", 0),
            ("false", digest, "false", "", "batch-pipeline-worker", 1),
            ("true", "", "false", "", "batch-pipeline-worker", 1),       # dry-run never builds or pushes
            ("true", digest, "true", "", "batch-pipeline-worker", 1),    # dry-run must hold the shared lock
            ("true", digest, "false", "{}", "batch-pipeline-worker", 0),  # receipt-bound inverse rehearsal
        ):
            with self.subTest(preserve=preserve, image=image, break_glass=break_glass, receipt=receipt):
                result = subprocess.run(["bash", "-e", "-c", script], capture_output=True,
                    env={"DEPLOY_ENVIRONMENT": "prod", "SERVICE": service, "PRESERVE_LIVE": preserve, "LIVE_BASELINE": "{}",
                         "ROLLBACK_RECEIPT": receipt, "SOURCE_REF": "a" * 40, "CANDIDATE_DIGEST": image,
                         "BREAK_GLASS_LOCK": break_glass, "DRY_RUN": "true"})
                self.assertEqual(result.returncode, expected)
        dev = self.validation_script()
        result = subprocess.run(["bash", "-e", "-c", dev], capture_output=True, text=True,
            env={"DEPLOY_ENVIRONMENT": "development", "SERVICE": "batch-pipeline-worker", "PRESERVE_LIVE": "false",
                 "LIVE_BASELINE": "", "ROLLBACK_RECEIPT": "",
                 "SOURCE_REF": "a" * 40, "CANDIDATE_DIGEST": digest, "BREAK_GLASS_LOCK": "false", "DRY_RUN": "true"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("worker_dry_run requires prod", result.stderr)

    def test_dry_run_notifications_are_marked(self):
        for name in ("Generate deployment summary", "Notify deployment status on Telegram"):
            self.assertIn("DRY-RUN (no write)", self.step(name)["with"]["release_version"])
            self.assertIn(
                "(inputs.mode == 'worker-t4-repin' && inputs.t4_operation != 'apply')",
                self.step(name)["with"]["release_version"],
            )

    def test_dry_run_keeps_the_worker_release_lock(self):
        # Since 2026-12-02 the batch worker's prod lock is its own release (deploy-gke-batch-pipeline-worker-prod),
        # not prod-train; the ramp controller still holds while any run of this workflow is active.
        group = self.workflow["concurrency"]["group"]
        self.assertNotIn("'prod-train'", group)
        self.assertNotIn("worker_dry_run", group)  # the dry-run never escapes the worker's lock


if __name__ == "__main__":
    unittest.main()
