#!/usr/bin/env python3
"""Execute the protected Pusher image-only transition through live admission.

Production is the only admission surface. SCA-3161 closed the isolated rehearsal
route (GKE Warden's webhooks live in the managed control plane), so every probe
here is a `kubectl --dry-run=server` call against the live namespace. The single
live write is unchanged: the guarded JSON Patch of the Pusher container image.

Manual operations resolve their evidence and environment approvals from GitHub.
Automatic promotes consume the successful main development run that triggered
them and its exact Release Eligibility proof. All moves verify the last serving
receipt against the live Deployment and ready Pods before sending an image patch.
"""

from __future__ import annotations

import copy
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict
from datetime import datetime
from io import BytesIO
from zipfile import BadZipFile, ZipFile
from pathlib import Path

from pusher_image_rehearsal import (
    IMAGE,
    NAMESPACE,
    REPO,
    ROOT,
    SHA,
    SHARED,
    TARGET,
    Cluster,
    Refused,
    check_provenance,
    comparable,
    config_references,
    read_admission,
    read_json,
    require,
    run,
    version,
)

sys.path.insert(0, str(ROOT / "backend/scripts"))
sys.path.insert(0, str(ROOT / ".github/scripts"))
from pusher_canary_inverse import (
    INVERSE_HELPER_PATHS,
    PARITY_CLASSES,
    PARITY_EXCLUDED,
    PARITY_NORMALIZED,
    dependency_inventory,
    inventory_sha256,
    template_sha256,
)
import pusher_request_guard as request_guard
from pusher_release_receipt import (
    ReceiptError,
    config_fingerprint,
    pod_template_semantic_projection,
    validate_live_identity,
)
from verify_backend_release_admission import is_admitted_run
from verify_pusher_live_deployment_gate import GateError, capacity_evidence
from verify_pusher_promotion_evidence import _validate_canary, canonical_sha256

REQUIRED_FIXES = (
    "8609f6c25c6c4d6586dbc87c17e75e59a66b8f1f",  # #25779
    "b3e8f449964e0afd801305d5199fe7b9d9e784a2",  # #26249
)
ROLLOUT_TIMEOUT = 9600
REQUEST_DRAIN_MARGIN_SECONDS = 30
OLD_PODS_DRAINING = "pusher_previous_pods_draining"
RECEIPT_ARTIFACT = "pusher-image-only-receipt"
HELM_RECEIPT_ARTIFACT = "pusher-prod-deployment-receipt"
CANARY_ARTIFACT = "pusher-prod-canary-evidence"
INVERSE_ARTIFACT = "pusher-prod-canary-inverse-receipt"
PROMOTION_WORKFLOW = "gcp_backend_pusher.yml"
QUALIFICATION_WORKFLOW = "gcp_backend_pusher_auto_deploy.yml"
# The producer event of each workflow. The automatic development qualifier runs on
# a push to main; the protected promotion workflow is dispatched. Only the
# protected runs must be first attempts (the job refuses reruns itself); the
# qualifier keeps the same rule as verify_pusher_promotion_evidence.py.
WORKFLOW_EVENTS = {PROMOTION_WORKFLOW: "workflow_dispatch", QUALIFICATION_WORKFLOW: "push"}
QUALIFICATION_ARTIFACT = "pusher-dev-qualification"
FIRST_ATTEMPT_ONLY = frozenset({PROMOTION_WORKFLOW})
# A referenced preview or canary run is accepted only from a main revision whose
# evidence producers and verifiers are byte-identical to this run's revision.
CONTROL_PATHS = (
    ".github/workflows/gcp_backend_pusher.yml",
    ".github/scripts/pusher_image_only.py",
    ".github/scripts/pusher_canary_inverse.py",
    ".github/scripts/pusher_image_rehearsal.py",
    "backend/scripts/pusher_release_receipt.py",
    "backend/scripts/pusher_request_guard.py",
    "backend/cloud-run-guard.json",
    "backend/scripts/pusher_canary_from_live.py",
    "backend/scripts/pusher_prod_canary.py",
    "backend/scripts/listen_canary_routes.py",
    "backend/scripts/listen_canary_guard.py",
    "backend/scripts/pusher_semantic_probe.py",
    "backend/scripts/verify_pusher_promotion_evidence.py",
)
APPROVAL_ENVIRONMENT = "prod"
PACKET_FIELDS = frozenset(
    {
        "schema",
        "mode",
        "source_sha",
        "prior_image",
        "candidate_image",
        "qualification_run_id",
    }
)
BINDING_FIELDS = ("source_sha", "prior_image", "candidate_image", "qualification_run_id")
MODES = {"preview", "canary", "promote", "rollback"}
# Condition 1: a refused post-move inverse gets exactly one guarded reverse patch.
# Any other failure once the forward write was attempted goes through the same
# recovery: the single reverse when fresh preconditions are known, otherwise a
# HOLD. Nothing patches after a HOLD; the operator restores under Release custody.
REFUSED_INVERSE = "REFUSED_INVERSE"
UNCERTAIN_AFTER_WRITE = "UNCERTAIN_AFTER_WRITE"
REVERSE_OUTCOMES = ("not_attempted", "rejected_on_preconditions", "rejected", "unconfirmed", "succeeded")
RUNBOOK = "backend/docs/runbooks/pusher-image-preservation-proposal.md"
MANUAL_RESTORE_PATH = (
    f"Release prod-operator, per {RUNBOOK} (Manual recovery after a HOLD): confirm deployment/{TARGET} in "
    f"{NAMESPACE} still has the receipt's deployment_uid_before, and stop and escalate if it does not. "
    "List the rollout history and choose the revision whose pusher image is verified to read "
    f"{{baseline}}; restore only with kubectl -n {NAMESPACE} rollout undo deployment/{TARGET} "
    "--to-revision=<that verified revision>, never an unpinned undo. Then wait for rollout status and read back "
    "that digest on every ready pod and a clean deploy_status_report.py --env prod --include-gke --gke-service pusher. "
    "If the restore is refused or the readback differs, leave traffic as it is and escalate to Release."
)
# Same gate and arguments as the ordinary Pusher deploy success path (.github/AGENTS.md).
STATUS_REPORT = (
    sys.executable,
    "backend/scripts/deploy_status_report.py",
    "--env",
    "prod",
    "--include-gke",
    "--gke-service",
    "pusher",
)
STATUS_REPORT_TIMEOUT = 300


class Hold(Exception):
    """After the forward write, recovery could not prove the baseline; no further patch is safe."""


class Reversed(Exception):
    """After the forward write failed a gate, the one guarded reverse restored and verified the baseline."""


def pusher_container(obj, name):
    require(
        obj["apiVersion"] == "apps/v1"
        and obj["kind"] == "Deployment"
        and obj["metadata"]["namespace"] == NAMESPACE
        and obj["metadata"]["name"] == name
        and not obj["metadata"].get("deletionTimestamp"),
        "wrong_target",
    )
    containers = obj["spec"]["template"]["spec"]["containers"]
    matches = [index for index, container in enumerate(containers) if container["name"] == "pusher"]
    require(len(matches) == 1, "pusher_container_ambiguous")
    return matches[0]


def image_of(obj, name):
    return obj["spec"]["template"]["spec"]["containers"][pusher_container(obj, name)]["image"]


def with_image(obj, name, image):
    expected = copy.deepcopy(comparable(obj))
    expected["spec"]["template"]["spec"]["containers"][pusher_container(obj, name)]["image"] = image
    return expected


def guarded_image_patch(obj, name, expected, desired, *, allow_same=False):
    """The one patch shape. Preconditions are unchanged: UID, resourceVersion, container, old image."""
    require(
        IMAGE.fullmatch(expected) and IMAGE.fullmatch(desired) and (allow_same or expected != desired),
        "unpinned_image",
    )
    require(image_of(obj, name) == expected, "unexpected_current_image")
    uid, revision = version(obj)
    path = f"/spec/template/spec/containers/{pusher_container(obj, name)}"
    return [
        {"op": "test", "path": "/metadata/uid", "value": uid},
        {"op": "test", "path": "/metadata/resourceVersion", "value": revision},
        {"op": "test", "path": f"{path}/name", "value": "pusher"},
        {"op": "test", "path": f"{path}/image", "value": expected},
        {"op": "replace", "path": f"{path}/image", "value": desired},
    ]


def submit_image_patch(cluster, obj, name, expected, desired, *, dry_run, allow_same=False, attempts=3):
    """Submit the one guarded patch, re-reading before a read-only probe retry.

    The post-move inverse probe runs a fraction of a second after the forward patch,
    while the Deployment's status is still being written for the rollout that patch
    started. Its resourceVersion precondition then fails on a snapshot that is
    already stale, which is not an admission refusal: the 2026-11-28 promotion
    (runs 46148826874, 46150013617) reversed twice on exactly that race. A live
    write is never retried, and a probe that still fails after the bound fails
    closed as before.
    """

    current = obj
    for attempt in range(1, attempts + 1):
        patch = guarded_image_patch(current, name, expected, desired, allow_same=allow_same)
        mode = "--dry-run=server" if dry_run else "--dry-run=none"
        try:
            admitted = cluster.call(
                "patch",
                "deployment.apps",
                name,
                "--namespace",
                NAMESPACE,
                "--type=json",
                "--patch-file=/dev/stdin",
                mode,
                "-o",
                "json",
                reason="server_dry_run_rejected" if dry_run else "live_patch_unconfirmed_reconcile_before_retry",
                stdin=json.dumps(patch),
            )
        except Refused:
            if not dry_run or attempt == attempts:
                raise
            current = cluster.get("deployment.apps", name, namespace=NAMESPACE)
            continue
        require(
            admitted["metadata"]["uid"] == version(current)[0]
            and comparable(admitted) == with_image(current, name, desired),
            "admission_changed_more_than_image",
        )
        return admitted
    raise Refused("server_dry_run_rejected")


class ReadOnlyCluster:
    """Live production reads plus server-side admission dry-runs.

    There is deliberately no member that can issue a persistent patch: every
    probe passes `--dry-run=server` in code, and `call` refuses anything but
    reads. The preview and canary paths hold only this type.
    """

    def __init__(self, cluster):
        self._cluster = cluster

    def get(self, *args, **kwargs):
        return self._cluster.get(*args, **kwargs)

    def call(self, *args, **kwargs):
        require(bool(args) and args[0] in {"get", "api-resources", "version", "auth", "config"}, "preview_write_refused")
        return self._cluster.call(*args, **kwargs)

    def deployment(self, name=TARGET):
        return self.get("deployment.apps", name, namespace=NAMESPACE)

    def secret_version(self, *args, **kwargs):
        return self._cluster.secret_version(*args, **kwargs)

    def identity(self):
        return self._cluster.identity()

    def server(self):
        return self._cluster.server()

    def api_version(self):
        return self._cluster.api_version()

    def admission_resources(self):
        return self._cluster.admission_resources()

    def probe(self, obj, name, expected, desired, *, allow_same=False):
        return submit_image_patch(self._cluster, obj, name, expected, desired, dry_run=True, allow_same=allow_same)


def mark_write_attempt(marker, *, expected, desired):
    """Durably record that a live patch is about to be sent, before it is sent.

    If the process dies after the patch and before printing its receipt, the
    workflow's detector still sees this marker and pages UNCERTAIN_AFTER_WRITE.
    A marker that cannot be made durable refuses the write.
    """
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"expected": expected, "desired": desired}, sort_keys=True) + "\n"
        descriptor = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(descriptor, line.encode("utf-8"))
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        directory = os.open(marker.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except OSError:
        raise Refused("write_marker_unavailable") from None


class LiveWriter(ReadOnlyCluster):
    """The single guarded live patch. Only the promote and rollback paths hold it."""

    def __init__(self, cluster, marker):
        super().__init__(cluster)
        require(isinstance(marker, Path), "write_marker_unavailable")
        self._marker = marker

    def patch_image(self, obj, name, expected, desired):
        mark_write_attempt(self._marker, expected=expected, desired=desired)
        return submit_image_patch(self._cluster, obj, name, expected, desired, dry_run=False)


def dependency_versions(live, deployment):
    """Identity of every referenced ConfigMap/Secret, read without their content.

    The same reader the canary producer uses, so promote can compare the two.
    """
    pod_spec = deployment["spec"]["template"]["spec"]
    require(SHARED in {reference for reference, _ in config_references(pod_spec)}, "dependency_inventory_mismatch")
    return dependency_inventory(live, pod_spec, NAMESPACE)


def state(live):
    """The live custody snapshot the preview is reviewed against."""
    deployment = live.deployment()
    identity = live.identity()
    require(
        isinstance(identity, dict) and isinstance(identity.get("username"), str) and identity["username"],
        "effective_identity_missing",
    )
    admission, _ = read_admission(live, [])
    namespace = live.get("namespace", NAMESPACE)
    return {
        "deployment": version(deployment),
        "generation": deployment["metadata"]["generation"],
        "deployment_sha256": canonical_sha256(comparable(deployment)),
        "template_sha256": template_sha256(deployment),
        "namespace_uid": version(namespace)[0],
        "image": image_of(deployment, TARGET),
        "effective_user": identity["username"],
        "server_url": live.server(),
        "admission_sha256": canonical_sha256(admission),
        "dependencies": dependency_versions(live, deployment),
    }


def require_unchanged(live, before, expected_image):
    after = state(live)
    require(after == before and after["image"] == expected_image, "state_changed_while_verifying")
    return after


def summary(snapshot):
    return {
        "live_baseline": snapshot["deployment"],
        "effective_user": snapshot["effective_user"],
        "server_url": snapshot["server_url"],
        "namespace_uid": snapshot["namespace_uid"],
        "admission_sha256": snapshot["admission_sha256"],
        "dependencies_sha256": canonical_sha256(snapshot["dependencies"]),
    }


def evidence_binding(packet):
    """Receipt fields that tie every run to the exact candidate and source.

    The preview emits exactly these fields and promote compares exactly these
    fields, so one schema serves producer and consumer.
    """
    fields = {key: packet[key] for key in BINDING_FIELDS}
    return {"binding_sha256": canonical_sha256(fields), **fields}


def validate_packet(packet, mode, workflow_sha, run_id):
    """Condition 4: the packet carries run ids only, and its shape is exact for the mode.

    Review and approval are not packet fields: they are resolved from the GitHub
    API for every referenced run and for this run.
    """
    require(isinstance(packet, dict), "protected_evidence_mismatch")
    prior = packet.get("prior_image")
    references = {}
    if mode in {"canary", "promote"}:
        references = {"reviewed_preview": "reviewed_forward_preview_missing", "canary": "canary_evidence_missing"}
    if mode == "rollback":
        references = {"promotion": "protected_promotion_missing"}
    require(
        packet.get("schema") == 2
        and packet.get("mode") == mode
        and mode in MODES
        and set(packet) == PACKET_FIELDS | references.keys()
        and SHA.fullmatch(packet.get("source_sha") or "")
        and packet["source_sha"] != "0" * 40
        and IMAGE.fullmatch(prior or "")
        and IMAGE.fullmatch(packet.get("candidate_image") or "")
        and packet["candidate_image"].split("@")[1] != prior.split("@")[1]
        and type(packet.get("qualification_run_id")) is int
        and packet["qualification_run_id"] > 0,
        "protected_evidence_mismatch",
    )
    for key, reason in references.items():
        reference = packet[key]
        require(
            isinstance(reference, dict)
            and set(reference) == {"run_id"}
            and type(reference["run_id"]) is int
            and reference["run_id"] > 0
            and reference["run_id"] != run_id,
            reason,
        )
    if mode in {"canary", "promote"}:
        require(packet["reviewed_preview"]["run_id"] != packet["canary"]["run_id"], "protected_evidence_mismatch")
    dispatch = workflow_run_metadata(run_id, PROMOTION_WORKFLOW, expected_sha=workflow_sha, require_success=False)
    require(dispatch["status"] == "in_progress", "protected_run_unqualified")


def workflow_run_metadata(run_id, workflow_file, *, expected_sha=None, require_success=True, event=None):
    """Fetch one referenced run and prove it is this repo, this workflow, its producer event and source."""
    require(type(run_id) is int and run_id > 0, "invalid_evidence_run_id")
    require(workflow_file in WORKFLOW_EVENTS, "evidence_workflow_unknown")
    repo = f"repos/{REPO}"
    workflow_id = int(
        run(
            ["gh", "api", f"{repo}/actions/workflows/{workflow_file}", "--jq", ".id"],
            "evidence_workflow_unavailable",
        )
    )
    metadata = json.loads(run(["gh", "api", f"{repo}/actions/runs/{run_id}"], "evidence_run_unavailable"))
    attempt = metadata["run_attempt"]
    require(
        metadata["id"] == run_id
        and metadata["workflow_id"] == workflow_id
        and metadata["path"] == f".github/workflows/{workflow_file}"
        and metadata["event"] == (event or WORKFLOW_EVENTS[workflow_file])
        and metadata["head_branch"] == "main"
        and SHA.fullmatch(metadata["head_sha"] or "")
        and (expected_sha is None or metadata["head_sha"] == expected_sha)
        and type(attempt) is int
        and (attempt == 1 if workflow_file in FIRST_ATTEMPT_ONLY else attempt >= 1)
        and metadata["head_repository"]["full_name"] == REPO,
        "evidence_run_unqualified",
    )
    if require_success:
        require(metadata["status"] == "completed" and metadata["conclusion"] == "success", "evidence_run_not_successful")
    return metadata


def accepted_workflow_revision(revision, workflow_sha):
    """A referenced run's workflow revision is accepted only if its evidence code equals ours."""
    require(SHA.fullmatch(revision or "") and SHA.fullmatch(workflow_sha or ""), "evidence_workflow_revision_invalid")
    if revision == workflow_sha:
        return
    git = ["git", "-C", str(ROOT)]
    run([*git, "merge-base", "--is-ancestor", revision, workflow_sha], "evidence_workflow_revision_not_on_main")
    run([*git, "diff", "--quiet", revision, workflow_sha, "--", *CONTROL_PATHS], "evidence_workflow_revision_changed")


def run_approvals(run_id):
    """Approver logins of the run's prod-environment deployment review, from the GitHub API.

    `GET /repos/{owner}/{repo}/actions/runs/{run_id}/approvals` needs `actions: read`
    for GITHUB_TOKEN. Any rejected prod review, or no approved one, refuses.
    """
    require(type(run_id) is int and run_id > 0, "invalid_evidence_run_id")
    approvals = json.loads(
        run(["gh", "api", f"repos/{REPO}/actions/runs/{run_id}/approvals"], "environment_approvals_unavailable")
    )
    require(isinstance(approvals, list), "environment_approvals_unavailable")
    prod = [
        approval
        for approval in approvals
        if any(environment.get("name") == APPROVAL_ENVIRONMENT for environment in approval.get("environments") or [])
    ]
    require(bool(prod) and all(approval.get("state") == "approved" for approval in prod), "prod_environment_approval_missing")
    logins = sorted({approval["user"]["login"] for approval in prod})
    require(all(isinstance(login, str) and login for login in logins), "prod_environment_approval_missing")
    return logins


def download_receipt(run_id):
    require(type(run_id) is int and run_id > 0, "invalid_receipt_run_id")
    with tempfile.TemporaryDirectory(prefix="pusher-image-only-receipt-") as tmp:
        run(
            ["gh", "run", "download", str(run_id), "--repo", REPO, "-n", RECEIPT_ARTIFACT, "--dir", tmp],
            "protected_run_receipt_unavailable",
        )
        receipt = read_json(Path(tmp) / "receipt.json")
    require(receipt["status"] == "PASS" and receipt["run_id"] == run_id, "protected_run_receipt_refused")
    return receipt


def read_serving_artifact(artifact_id, filename):
    try:
        archive = subprocess.run(
            ["gh", "api", f"repos/{REPO}/actions/artifacts/{artifact_id}/zip"],
            check=True,
            capture_output=True,
            timeout=120,
        )
        with ZipFile(BytesIO(archive.stdout)) as files:
            return json.loads(files.read(filename)), "write-attempted" in files.namelist()
    except (BadZipFile, KeyError, ValueError, subprocess.SubprocessError) as error:
        raise Refused("serving_receipt_unavailable") from error


def latest_serving_receipt(current_run_id, *, recovery_live=None, result=None):
    """Resolve the newest recorded image move, independent of the proposed digest."""
    artifacts = []
    for name in (RECEIPT_ARTIFACT, HELM_RECEIPT_ARTIFACT):
        payload = json.loads(run(
            ["gh", "api", f"repos/{REPO}/actions/artifacts?name={name}&per_page=100"],
            "serving_receipt_inventory_unavailable",
        ))
        require(all(item["name"] == name for item in payload["artifacts"]), "serving_receipt_inventory_mismatch")
        artifacts.extend(payload["artifacts"])
    held = None
    for artifact in sorted(artifacts, key=lambda item: (item["created_at"], item["id"]), reverse=True):
        producer = artifact.get("workflow_run") or {}
        run_id = producer.get("id")
        if producer.get("head_branch") != "main" or run_id == current_run_id:
            continue
        artifact_id = artifact["id"]
        require(type(artifact_id) is int and artifact["expired"] is False, "serving_receipt_unavailable")
        if artifact["name"] == HELM_RECEIPT_ARTIFACT:
            baseline = helm_serving_receipt(run_id, artifact_id)
            if held is not None:
                return read_back_hold(recovery_live, held, baseline, result, status="REVERSED")
            return baseline | {"artifact_created_at": artifact["created_at"]}
        receipt, marker = read_serving_artifact(artifact_id, "receipt.json")
        status = receipt["status"]
        if not marker and not receipt.get("live_write_attempted"):
            require(status in {"PASS", "REFUSED"}, "serving_receipt_unresolved_write")
            continue
        if status == "HOLD":
            require(
                recovery_live is not None and held is None and marker
                and receipt.get("live_write_attempted") is True
                and receipt.get("mode") == "auto-promote"
                and receipt.get("stage") == "hold",
                "serving_receipt_unresolved_write",
            )
            held = receipt | {"artifact_id": artifact_id, "artifact_created_at": artifact["created_at"]}
            if receipt.get("hold_stage") == "reverse_preconditions_unproven":
                return read_back_candidate(recovery_live, held, run_id, result)
            require(
                receipt.get("reason") in (
                    UNCERTAIN_AFTER_WRITE, "PRODUCTION_REQUEST_GUARD_UNPROVEN", "PRODUCTION_REQUEST_GUARD_TRIP",
                )
                and receipt.get("hold_stage") == "reverse_serving_unverified"
                and receipt.get("reverse_patch") == "succeeded",
                "serving_receipt_unresolved_write",
            )
            verify_held_write(receipt, run_id, receipt["prior_image"])
            require(
                receipt["reverse_patched_deployment_uid"] == receipt["deployment_uid_before"],
                "serving_receipt_mismatch",
            )
            continue
        require(status in {"PASS", "REVERSED"}, "serving_receipt_unresolved_write")

        verify_image_only_receipt(receipt, run_id)
        if held is not None:
            return read_back_hold(recovery_live, held, receipt | {"artifact_id": artifact_id}, result, status="REVERSED")
        return receipt | {"artifact_id": artifact_id, "artifact_created_at": artifact["created_at"]}
    raise Refused("serving_receipt_missing")


def verify_held_write(receipt, run_id, expected_image):
    metadata = workflow_run_metadata(run_id, PROMOTION_WORKFLOW, require_success=False, event="workflow_run")
    uid = receipt["deployment_uid_before"]
    require(
        receipt["schema"] == 2 and receipt["run_id"] == run_id
        and receipt["workflow_sha"] == metadata["head_sha"]
        and metadata["status"] == "completed" and metadata["conclusion"] == "failure"
        and IMAGE.fullmatch(receipt["prior_image"]) and IMAGE.fullmatch(receipt["candidate_image"])
        and receipt["prior_image"] != receipt["candidate_image"]
        and receipt["binding_sha256"] == evidence_binding(receipt)["binding_sha256"]
        and uid == receipt["patched_deployment_uid"]
        and uid == receipt["deployment_uid_observed"]
        and receipt["serving_image_observed"] == expected_image,
        "serving_receipt_mismatch",
    )
    workflow_run_metadata(receipt["qualification_run_id"], QUALIFICATION_WORKFLOW, expected_sha=receipt["source_sha"])


def read_back_candidate(live, held, run_id, result):
    """SCA-8262 added a kill switch after forward verification but before the request guard finished."""
    guard = held.get("request_guard", {})
    require(
        held.get("reason") == "PRODUCTION_REQUEST_GUARD_UNPROVEN"
        and held.get("post_write_failure") == "production_request_guard_deployment_changed"
        and guard.get("verdict") == "UNPROVEN"
        and guard.get("incumbent_image") == held["prior_image"]
        and isinstance(guard.get("incumbent"), dict)
        and held.get("forward_server_dry_run") == "PASS"
        and held.get("live_inverse_server_dry_run") == "PASS"
        and held.get("reverse_patch") == "rejected_on_preconditions"
        and held.get("reverse_refusal") == "reverse_preconditions_changed"
        and held.get("requested_image") == held["candidate_image"],
        "serving_receipt_unresolved_write",
    )
    verify_held_write(held, run_id, held["candidate_image"])
    prior = held.get("hold_recovery", {})
    require(
        prior.get("status") == "REVERSED" and prior.get("deploy_status_report") == "PASS"
        and held["incumbent_receipt"] == {"run_id": prior["run_id"], "artifact_id": prior["artifact_id"]}
        and prior["serving_deployment_uid"] == held["deployment_uid_before"]
        and prior["serving_image"] == held["prior_image"],
        "serving_receipt_mismatch",
    )

    # Reconstruct the attested template on a copy. Only the image and this exact addition may differ.
    current = live.deployment()
    original = with_image(current, TARGET, held["prior_image"])
    container = original["spec"]["template"]["spec"]["containers"][pusher_container(original, TARGET)]
    switch = "PINECONE_NEW_OWNER_PARTITION_FAMILIES"
    matches = [entry for entry in container.get("env", []) if entry["name"] == switch]
    require(matches == [{"name": switch, "value": "off"}], "serving_receipt_live_mismatch")
    container["env"].remove(matches[0])
    require(template_sha256(original) == prior["serving_template_sha256"], "serving_receipt_live_mismatch")
    baseline = {
        "mode": held["mode"], "namespace_uid": held["namespace_uid"],
        "serving_image": held["candidate_image"], "serving_deployment_uid": held["deployment_uid_before"],
        "serving_template_sha256": template_sha256(current),
    }
    return read_back_hold(live, held, baseline, result, status="SERVING")


def read_back_hold(live, held, baseline, result, *, status):
    """Prove the current incumbent without a writer. Keep the failed source and window boundary."""
    image = baseline["serving_image"]
    before = state(live)
    if status == "REVERSED":
        # Only the immediately preceding approved Helm or image-only write can attest the template.
        require(
            held["incumbent_receipt"] == {"run_id": baseline["run_id"], "artifact_id": baseline["artifact_id"]}
            and image == held["prior_image"]
            and baseline["serving_deployment_uid"] == held["deployment_uid_before"]
            and before["namespace_uid"] == held["namespace_uid"],
            "serving_receipt_mismatch",
        )
    verify_incumbent(live, before, baseline, require_drained=True)
    changed = live.deployment()
    identity = verify_serving(live, before, changed, image, {})
    require_unchanged(live, before, image)
    recovery = {}
    if status == "SERVING":
        # Live traffic is already on the candidate. Only the pre-write sample
        # bound to the prior image can establish the relative latency baseline.
        incumbent = request_guard.Observation(**held["request_guard"]["incumbent"])
        verify_candidate_requests(live, before, changed, image, incumbent, recovery)
    result["hold_recovery"] = {
        **recovery,
        "status": status,
        "run_id": held["run_id"],
        "artifact_id": held["artifact_id"],
        "incumbent_receipt": held["incumbent_receipt"],
        "serving_image": image,
        "serving_deployment_uid": identity["deployment_uid"],
        "serving_template_sha256": before["template_sha256"],
        "serving_generation": identity["generation"],
        "ready_replicas": identity["ready_replicas"],
        "deploy_status_report": "PASS",
    }
    return held | result["hold_recovery"]


def verify_image_only_receipt(receipt, run_id):
    status, mode = receipt["status"], receipt["mode"]
    require("serving_template_sha256" in receipt, "serving_receipt_requires_rebaseline")
    automatic = mode == "auto-promote"
    metadata = workflow_run_metadata(
        run_id, PROMOTION_WORKFLOW, require_success=status == "PASS",
        event="workflow_run" if automatic else "workflow_dispatch",
    )
    reversed_write = status == "REVERSED"
    rollback = reversed_write or mode == "rollback"
    require(
        receipt["schema"] == 2
        and receipt["run_id"] == run_id
        and receipt["workflow_sha"] == metadata["head_sha"]
        and metadata["status"] == "completed"
        and mode in {"auto-promote", "promote", "rollback"}
        and IMAGE.fullmatch(receipt["prior_image"])
        and IMAGE.fullmatch(receipt["candidate_image"])
        and receipt["serving_image"] == receipt["prior_image" if rollback else "candidate_image"]
        and receipt["stage"] == ("reversed_after_write" if reversed_write else "complete")
        and receipt["deploy_status_report"] == "PASS"
        and receipt["binding_sha256"] == evidence_binding(receipt)["binding_sha256"]
        and (reversed_write or receipt["live_inverse_server_dry_run"] == "PASS")
        and (not reversed_write or receipt["reverse_patch"] == "succeeded")
        and (mode != "promote" or receipt["canary_inverse_receipt"] == "PASS"),
        "serving_receipt_mismatch",
    )
    workflow_run_metadata(receipt["qualification_run_id"], QUALIFICATION_WORKFLOW, expected_sha=receipt["source_sha"])
    if not automatic:
        run_approvals(run_id)


def helm_serving_receipt(run_id, artifact_id):
    """An approved and successfully attested full rollout can establish a fresh incumbent."""
    workflow_run_metadata(run_id, PROMOTION_WORKFLOW)
    run_approvals(run_id)
    receipt, _ = read_serving_artifact(artifact_id, "pusher-prod-deployment-receipt.json")
    identity = receipt["live_identity"]
    image = f"{receipt['image']['repository']}@{receipt['image']['digest']}"
    require(
        receipt["schema_version"] == 1
        and receipt["run_id"] == run_id
        and receipt["environment"] == "prod"
        and SHA.fullmatch(receipt["source_sha"])
        and IMAGE.fullmatch(image)
        and identity["namespace"] == NAMESPACE
        and identity["deployment_name"] == TARGET
        and receipt["live_pod_template_sha256"] == receipt["expected_pod_template_sha256"],
        "helm_serving_receipt_mismatch",
    )
    return receipt | {
        "mode": "helm",
        "run_id": run_id,
        "artifact_id": artifact_id,
        "serving_image": image,
        "serving_deployment_uid": identity["deployment_uid"],
    }


def verify_incumbent(live, before, receipt, *, require_drained=False):
    deployment = live.deployment()
    require(
        receipt["serving_image"] == before["image"]
        and receipt["serving_deployment_uid"] == before["deployment"][0],
        "serving_receipt_live_mismatch",
    )
    if receipt["mode"] == "helm":
        require(
            receipt["live_pod_template_sha256"]
            == canonical_sha256(pod_template_semantic_projection(deployment["spec"]["template"])),
            "serving_receipt_live_mismatch",
        )
    else:
        require(
            receipt["namespace_uid"] == before["namespace_uid"]
            and receipt["serving_template_sha256"] == before["template_sha256"],
            "serving_receipt_live_mismatch",
        )
    # The receipt binds serving identity. A concurrent Deployment update
    # invalidates this read independently, even when the receipt matches.
    require(version(deployment) == before["deployment"], "state_changed_while_verifying")
    return verify_ready(live, deployment, before["image"], require_drained=require_drained)


def wait_for_release_eligibility(source):
    deadline = time.monotonic() + 600
    while True:
        payload = json.loads(run(
            ["gh", "api", f"repos/{REPO}/actions/workflows/release-eligibility.yml/runs"
             f"?event=push&branch=main&head_sha={source}"],
            "release_eligibility_unavailable",
        ))
        runs = payload["workflow_runs"]
        if any(is_admitted_run(item, sha=source, repository=REPO, require_first_attempt=True) for item in runs):
            return
        require(
            not any(item["status"] == "completed" for item in runs) and time.monotonic() < deadline,
            "source_admission_failed",
        )
        time.sleep(15)


def automatic_packet(live):
    """Use the event only to select a run. Resolve its identity and evidence via GitHub."""
    run_id = int(os.environ["QUALIFICATION_RUN_ID"])
    source = os.environ["SOURCE_SHA"]
    workflow_run_metadata(run_id, QUALIFICATION_WORKFLOW, expected_sha=source)
    with tempfile.TemporaryDirectory(prefix="pusher-auto-qualification-") as tmp:
        run(
            ["gh", "run", "download", str(run_id), "--repo", REPO, "-n", QUALIFICATION_ARTIFACT, "--dir", tmp],
            "qualification_artifact_unavailable",
        )
        receipt = read_json(Path(tmp) / "pusher-dev-deployment-receipt.json")
    repository = receipt["image"]["repository"]
    require(repository in {"gcr.io/based-hardware-dev/pusher", "gcr.io/based-hardware-dev/backend-pusher"},
            "qualification_repository_mismatch")
    candidate = f"{repository.replace('/based-hardware-dev/', '/based-hardware/')}@{receipt['image']['digest']}"
    require(IMAGE.fullmatch(candidate), "qualification_digest_invalid")
    wait_for_release_eligibility(source)
    return {
        "source_sha": source,
        "prior_image": image_of(live.deployment(), TARGET),
        "candidate_image": candidate,
        "qualification_run_id": run_id,
    }


def download_canary(run_id):
    """Fetch the canonical canary evidence and its inverse receipt from the named run."""
    require(type(run_id) is int and run_id > 0, "invalid_canary_run")
    artifacts = {
        CANARY_ARTIFACT: {
            "evidence": "pusher-prod-canary-evidence.json",
            "deployment_receipt": "pusher-prod-canary-deployment-receipt.json",
            "semantic_receipt": "pusher-prod-canary-semantic-probe.json",
        },
        INVERSE_ARTIFACT: {"inverse_receipt": "pusher-prod-canary-inverse-receipt.json"},
    }
    result = {}
    for artifact, names in artifacts.items():
        with tempfile.TemporaryDirectory(prefix="pusher-canary-evidence-") as tmp:
            run(
                ["gh", "run", "download", str(run_id), "--repo", REPO, "-n", artifact, "--dir", tmp],
                "canary_artifact_unavailable",
            )
            result.update({key: read_json(Path(tmp) / name) for key, name in names.items()})
    return result


def check_qualification(packet, workflow_sha, result=None, *, publish=False):
    """Condition 4: the qualification run is fetched, then its artifact is re-verified.

    The qualified revision must already carry this revision's canary inverse helper,
    byte for byte: a qualification that predates it cannot back a canary that ran it.
    """
    metadata = workflow_run_metadata(
        packet["qualification_run_id"], QUALIFICATION_WORKFLOW, expected_sha=packet["source_sha"]
    )
    run(
        ["git", "-C", str(ROOT), "diff", "--quiet", metadata["head_sha"], workflow_sha, "--", *INVERSE_HELPER_PATHS],
        "qualification_predates_inverse_helper",
    )
    proof = {key: packet[key] for key in BINDING_FIELDS}
    if publish:
        run(
            [sys.executable, "backend/scripts/verify_pusher_promotion_evidence.py", "--admit-source",
             "--release-sha", packet["source_sha"], "--workflow-sha", workflow_sha],
            "automatic_source_controls_changed",
        )
    return check_provenance(proof, result, publish=publish)


def check_reviewed_preview(packet, result):
    """The preview run is fetched, its prod approval resolved, then its own receipt compared."""
    run_id = packet["reviewed_preview"]["run_id"]
    metadata = workflow_run_metadata(run_id, PROMOTION_WORKFLOW)
    accepted_workflow_revision(metadata["head_sha"], result["workflow_sha"])
    approvers = run_approvals(run_id)
    preview = download_receipt(run_id)
    require(
        preview["schema"] == 2
        and preview["mode"] == "preview"
        and preview["stage"] == "complete"
        and preview["status"] == "PASS"
        and preview["run_id"] == run_id
        and preview["workflow_sha"] == metadata["head_sha"]
        and preview["forward_server_dry_run"] == "PASS"
        and preview["live_baseline_server_dry_run"] == "PASS"
        and all(preview[key] == result[key] for key in ("binding_sha256", *BINDING_FIELDS)),
        "reviewed_forward_preview_missing",
    )
    result.setdefault("approvals", {})["preview"] = approvers
    result.update(reviewed_preview_run_id=run_id, reviewed_preview_workflow_sha=metadata["head_sha"])
    return preview


def check_canary(packet, result, qualification_receipt):
    """Condition 4: fetch the canary run, resolve its approval, then bind its evidence and inverse."""
    run_id = packet["canary"]["run_id"]
    metadata = workflow_run_metadata(run_id, PROMOTION_WORKFLOW)
    workflow_sha = metadata["head_sha"]
    accepted_workflow_revision(workflow_sha, result["workflow_sha"])
    approvers = run_approvals(run_id)
    artifacts = download_canary(run_id)
    deployment = artifacts["deployment_receipt"]
    require(
        deployment["image"]
        == {"repository": packet["candidate_image"].split("@")[0], "digest": packet["candidate_image"].split("@")[1]},
        "wrong_canary_image",
    )
    require(deployment["source_sha"] == packet["source_sha"], "canary_source_sha_mismatch")
    require(
        not _validate_canary(
            artifacts["evidence"],
            artifacts["semantic_receipt"],
            metadata,
            deployment,
            source_sha=packet["source_sha"],
            digest=packet["candidate_image"].split("@")[1],
            qualification_deployment_receipt_sha256=canonical_sha256(qualification_receipt),
            expected_canary_workflow_id=metadata["workflow_id"],
            expected_canary_run_id=run_id,
            expected_canary_workflow_sha=workflow_sha,
        ),
        "canonical_canary_refused",
    )
    check_canary_inverse(artifacts["inverse_receipt"], packet, deployment, workflow_sha)
    result.setdefault("approvals", {})["canary"] = approvers
    result.update(
        canary_run_id=run_id,
        canary_workflow_sha=workflow_sha,
        canary_evidence_sha256=canonical_sha256(artifacts["evidence"]),
        canary_inverse_receipt="PASS",
    )
    return artifacts


def check_canary_inverse(inverse, packet, deployment, workflow_sha):
    """Condition 2: the candidate→baseline dry-run ran on the isolated canary object."""
    live_identity = deployment["live_identity"]
    run_id = packet["canary"]["run_id"]
    parity = inverse.get("template_parity") if isinstance(inverse, dict) else None
    live = inverse.get("live_deployment") if isinstance(inverse, dict) else None
    require(
        isinstance(inverse, dict)
        and inverse.get("schema") == 1
        and inverse.get("status") == "PASS"
        and inverse.get("run_id") == run_id
        and inverse.get("workflow_sha") == workflow_sha
        and inverse.get("source_sha") == packet["source_sha"]
        and inverse.get("candidate_image") == packet["candidate_image"]
        and inverse.get("baseline_image") == packet["prior_image"]
        and inverse.get("mode") == "canary_only"
        and inverse.get("dry_run") == "server"
        and isinstance(parity, dict)
        and parity.get("live_deployment") == TARGET
        and parity.get("canary_deployment") == canary_target(run_id)
        and parity.get("excluded") == list(PARITY_EXCLUDED)
        and parity.get("normalized") == list(PARITY_NORMALIZED)
        and isinstance(parity.get("classes"), dict)
        and set(parity["classes"]) == set(PARITY_CLASSES)
        and all(value in {"equal", "differs"} for value in parity["classes"].values())
        and isinstance(inverse.get("dependencies"), dict)
        and set(inverse["dependencies"])
        == {"names", "runtime_config_map", "prestart_sha256", "startup_sha256", "probe_sha256", "shared_sha256", "stable"}
        # The full inventory, isolated runtime ConfigMap included, held from before
        # the canary's first pod through its probe.
        and inverse["dependencies"]["runtime_config_map"] == canary_config_map(run_id)
        and ["configmap", canary_config_map(run_id)] in inverse["dependencies"]["names"]
        and inverse["dependencies"]["stable"] is True
        and all(
            isinstance(inverse["dependencies"][key], str) and len(inverse["dependencies"][key]) == 64
            for key in ("prestart_sha256", "shared_sha256")
        )
        and inverse["dependencies"]["prestart_sha256"]
        == inverse["dependencies"]["startup_sha256"]
        == inverse["dependencies"]["probe_sha256"]
        and isinstance(live, dict)
        and set(live) == {"name", "uid", "template_sha256"}
        and live["name"] == TARGET
        and isinstance(live["uid"], str)
        and live["uid"]
        and inverse.get("deployment", {}).get("namespace") == NAMESPACE
        and inverse.get("deployment", {}).get("name") == canary_target(run_id)
        and inverse.get("deployment", {}).get("image") == packet["candidate_image"]
        and inverse.get("deployment", {}).get("uid") == live_identity.get("deployment_uid")
        and inverse.get("preconditions")
        == {
            "uid": inverse["deployment"]["uid"],
            "resourceVersion": inverse["deployment"]["resourceVersion"],
            "container": "pusher",
            "image": packet["candidate_image"],
        }
        and inverse.get("admitted_image") == packet["prior_image"],
        "canary_inverse_receipt_refused",
    )


def check_effective_environment(live, artifacts, before, result):
    """Finding 5: the canary's startup inputs must equal what the live Pusher will start with.

    The canary ran against a freshly rendered isolated ConfigMap and a freshly
    rendered template; an image-only promote keeps the live ConfigMap and template.
    Reuses the canary-to-production ConfigMap hash of the regular Helm path
    (verify_pusher_promotion_evidence.py) and the canary's redacted template
    parity, and requires the live template to be the one that parity measured.
    Referenced Secrets and ConfigMaps must keep the metadata identity (UID and
    resourceVersion) the canary saw at startup and at probe time, so a rotation
    between canary and promote refuses. Only `equal`/`differs` per input class is
    recorded.
    """
    deployment = live.deployment()
    inverse = artifacts["inverse_receipt"]
    config_map = live.get("configmap", SHARED[1], namespace=NAMESPACE)
    classes = {
        "runtime_config_map": (
            "equal"
            if config_fingerprint(config_map, expected_name=SHARED[1]) == artifacts["deployment_receipt"]["config_sha256"]
            else "differs"
        ),
        "pod_template": (
            "equal" if all(value == "equal" for value in inverse["template_parity"]["classes"].values()) else "differs"
        ),
        "dependency_versions": (
            "equal"
            if inventory_sha256(before["dependencies"], exclude=SHARED) == inverse["dependencies"]["shared_sha256"]
            else "differs"
        ),
        "live_template_since_canary": (
            "equal"
            if inverse["live_deployment"]
            == {"name": TARGET, "uid": version(deployment)[0], "template_sha256": template_sha256(deployment)}
            else "differs"
        ),
    }
    result["effective_environment"] = classes
    require(all(value == "equal" for value in classes.values()), "effective_environment_differs")


def canary_target(run_id):
    return f"prod-omi-pusher-canary-{run_id}"


def canary_config_map(run_id):
    return f"prod-omi-backend-config-canary-{run_id}"


def verify_canary_cleanup(cluster, run_id):
    names = (canary_target(run_id), f"prod-omi-listener-canary-{run_id}")
    for kind in ("deployment.apps", "service"):
        for name in names:
            require(cluster.get(kind, name, namespace=NAMESPACE, optional=True) is None, "canary_cleanup_incomplete")
    for pod in cluster.get("pods", namespace=NAMESPACE)["items"]:
        require(not pod["metadata"]["name"].startswith(names), "canary_pods_still_present")


def check_capacity(cluster, current, admitted):
    autoscaler = cluster.get("configmap", "cluster-autoscaler-status", namespace="kube-system", optional=True)
    failures, _ = capacity_evidence(
        admitted,
        current,
        cluster.get("nodes")["items"],
        cluster.call("get", "pods", "--all-namespaces", "-o", "json")["items"],
        (autoscaler or {}).get("data", {}).get("status"),
    )
    require(not failures, "live_preserved_template_has_insufficient_capacity")


def deploy_status_report(*, strict):
    """Run the shared deploy-status report; strict on success paths, diagnostic after a failure."""
    try:
        completed = subprocess.run(
            STATUS_REPORT,
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            # The receipt is the only stdout payload; the report goes to the job log.
            stdout=sys.stderr,
            stderr=sys.stderr,
            check=False,
            timeout=STATUS_REPORT_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired):
        if strict:
            raise
        return
    require(not strict or completed.returncode == 0, "deploy_status_report_failed")


def rollout_pods(cluster, deployment):
    deployment_uid = version(deployment)[0]
    owned = [
        rs
        for rs in cluster.get("replicasets.apps", namespace=NAMESPACE)["items"]
        if owned_by(rs, "Deployment", {deployment_uid})
    ]
    # Same selection as the Deployment controller: template equality ignoring the hash label.
    template = pod_template(deployment)
    current = [rs for rs in owned if pod_template(rs) == template]
    require(len(current) == 1, "pusher_new_replicaset_unresolved")
    new_uid = version(current[0])[0]
    old_uids = {version(rs)[0] for rs in owned} - {new_uid}
    pods = cluster.get("pods", namespace=NAMESPACE)["items"]
    new_pods = [pod for pod in pods if owned_by(pod, "ReplicaSet", {new_uid})]
    old_pods = [pod for pod in pods if owned_by(pod, "ReplicaSet", old_uids)]
    return current[0], new_pods, old_pods


def verify_ready(cluster, deployment, image, *, name=TARGET, require_drained=False):
    """Judge readiness on the ReplicaSet the Deployment controller treats as new.

    Terminating pods can belong to earlier ReplicaSets or to the new one after
    an HPA scale-down. Only active pods count toward readiness.
    """
    replica_set, new_pods, old_pods = rollout_pods(cluster, deployment)
    new_active = [pod for pod in new_pods if not pod["metadata"].get("deletionTimestamp")]
    old_active = [pod for pod in old_pods if not pod["metadata"].get("deletionTimestamp")]
    replicas = deployment["spec"]["replicas"]
    require(
        deployment["status"]["updatedReplicas"] == replicas == len(new_active)
        and not old_active
        and all(pod["status"]["phase"] == "Running" for pod in new_active),
        "pusher_replica_replacement_incomplete",
    )
    # Only older ReplicaSets can serve a different image during the request window.
    require(not require_drained or not old_pods, OLD_PODS_DRAINING)
    repository, digest = image.split("@")
    identity = validate_live_identity(
        deployment,
        {"items": new_active},
        namespace=NAMESPACE,
        repository=repository,
        digest=digest,
        expected_deployment_name=name,
    )
    identity["replicaset_uid"] = version(replica_set)[0]
    return identity


def owned_by(obj, kind, uids):
    return any(
        owner.get("controller") is True and owner["kind"] == kind and owner["uid"] in uids
        for owner in obj["metadata"].get("ownerReferences", [])
    )


def pod_template(obj):
    template = copy.deepcopy(obj["spec"]["template"])
    template.get("metadata", {}).get("labels", {}).pop("pod-template-hash", None)
    return template


def verify_serving(live, before, changed, image, result):
    """Wait for the rollout and prove the new ReplicaSet is the serving one."""
    try:
        run(
            [
                *live._cluster.command,
                "rollout",
                "status",
                f"deployment/{TARGET}",
                "-n",
                NAMESPACE,
                f"--timeout={ROLLOUT_TIMEOUT}s",
            ],
            "rollout_unconfirmed",
            timeout=ROLLOUT_TIMEOUT + 30,
        )
    except (Refused, subprocess.TimeoutExpired):
        deploy_status_report(strict=False)
        raise
    deployed = live.deployment()
    patched_uid = version(changed)[0]
    # HPA scaling bumps generation without changing the patched pod template.
    require(
        version(deployed)[0] == patched_uid == before["deployment"][0],
        "deployment_replaced_after_patch",
    )
    require(
        image_of(deployed, TARGET) == image and template_sha256(deployed) == template_sha256(changed),
        "deployment_template_changed_after_patch",
    )
    identity = verify_ready(live, deployed, image)
    require(identity["deployment_uid"] == patched_uid, "deployment_replaced_after_patch")
    after = state(live)
    require(
        after["namespace_uid"] == before["namespace_uid"]
        and after["dependencies"] == before["dependencies"]
        and after["effective_user"] == before["effective_user"],
        "custody_changed_during_rollout",
    )
    result["stage"] = "deploy_status_report"
    deploy_status_report(strict=True)
    return identity


def log_request_failure(error):
    # Commands, captured output and failed value conversions can contain payloads.
    if isinstance(error, subprocess.CalledProcessError):
        message = f"monitoring command exited with status {error.returncode}"
    elif isinstance(error, subprocess.TimeoutExpired):
        message = f"monitoring command timed out after {error.timeout}s"
    elif isinstance(error, subprocess.SubprocessError):
        message = "monitoring command failed"
    elif isinstance(error, json.JSONDecodeError):
        message = error.msg
    elif isinstance(error, UnicodeError):
        message = "invalid monitoring response encoding"
    elif isinstance(error, ValueError) and str(error).startswith("could not convert string to float"):
        message = "invalid numeric monitoring sample"
    else:
        message = str(error)
    detail = message.splitlines()[0][:200] if message else "no detail"
    print(f"Pusher request guard: {type(error).__name__}: {detail}", file=sys.stderr)


def observe_requests(start, identity, *, survivors=None):
    try:
        _, _, pod_hash = request_guard.rollout_template(identity)
        if survivors is not None:
            return request_guard.observe_candidate(start, pod_hash, {pod["name"] for pod in identity["pods"]}, survivors)
        return request_guard.observe(start, request_guard.window_pods(identity, start))
    except request_guard.PodCohortError as error:
        log_request_failure(error)
        raise Refused("production_request_guard_cohort_or_template_mismatch") from error
    except request_guard.NoRequestRows as error:
        log_request_failure(error)
        raise Refused("production_request_guard_no_rows") from error
    except (IndexError, KeyError, TypeError, ValueError, OSError, OverflowError, subprocess.SubprocessError) as error:
        log_request_failure(error)
        raise Refused("production_request_guard_telemetry_unavailable") from error


def incumbent_requests(receipt, identity):
    end = int(time.time() - request_guard.SETTLE_SECONDS) // 60 * 60
    start = end - request_guard.WINDOW_SECONDS
    first_proven = datetime.fromisoformat(receipt["artifact_created_at"].replace("Z", "+00:00")).timestamp()
    previous_guard = receipt.get("request_guard", {})
    if receipt.get("status") == "PASS" and previous_guard.get("verdict") == "PASS":
        # A previous automatic rollout proved that its entire candidate window
        # served this digest. The artifact is uploaded after that window ends.
        first_proven = previous_guard["candidate"]["start"]
    require(start >= first_proven, "production_request_guard_incumbent_window_not_ready")
    observed = observe_requests(start, identity)
    require(
        observed.errors <= request_guard.WINDOW_SECONDS * request_guard.MAX_5XX_PER_SECOND,
        "production_request_guard_incumbent_unhealthy",
    )
    return observed


def wait_for_request_drain(live, changed, candidate):
    """Exclude the previous ReplicaSet's terminating connections from the sample."""
    # Kubernetes defaults an omitted pod termination grace period to 30 seconds.
    grace = changed["spec"]["template"]["spec"].get("terminationGracePeriodSeconds", 30)
    deadline = time.monotonic() + grace + REQUEST_DRAIN_MARGIN_SECONDS
    while True:
        current = live.deployment()
        require(
            version(current)[0] == version(changed)[0] and template_sha256(current) == template_sha256(changed),
            "production_request_guard_deployment_changed",
        )
        try:
            return verify_ready(live, current, candidate, require_drained=True)
        except Refused as error:
            if str(error) != OLD_PODS_DRAINING or time.monotonic() >= deadline:
                raise
            time.sleep(5)


def check_candidate_state(live, before, changed, candidate):
    # Status updates and HPA writes change resourceVersion and generation.
    after = state(live)
    require(
        after["deployment"][0] == before["deployment"][0] == version(changed)[0]
        and after["template_sha256"] == template_sha256(changed)
        and after["image"] == candidate
        and all(after[key] == before[key] for key in (
            "namespace_uid", "dependencies", "effective_user", "server_url", "admission_sha256",
        )),
        "production_request_guard_deployment_changed",
    )


def candidate_survivors(live, changed, candidate, initial):
    """Check observed images without treating the current pod list as the cohort."""
    replica_set, pods, old_pods = rollout_pods(live, changed)
    require(
        version(replica_set)[0] == initial["replicaset_uid"]
        and replica_set["spec"]["template"]["metadata"]["labels"]["pod-template-hash"] == initial["pod_template_hash"],
        "production_request_guard_cohort_or_template_mismatch",
    )
    require(not old_pods, OLD_PODS_DRAINING)
    survivors = set()
    digest = candidate.split("@")[1]
    for pod in pods:
        # Replacements can still be starting. Reject foreign images without
        # requiring every replacement to have a running, ready container.
        images = [c["image"] for c in pod["spec"]["containers"] if c["name"] == "pusher"]
        require(images == [candidate], "production_request_guard_foreign_image")
        for status in pod.get("status", {}).get("containerStatuses", []):
            if status["name"] == "pusher" and status.get("imageID"):
                require(status["imageID"].endswith("@" + digest), "production_request_guard_foreign_image")
        if not pod["metadata"].get("deletionTimestamp"):
            survivors.add(pod["metadata"]["name"])
    return survivors


def verify_candidate_requests(live, before, changed, candidate, incumbent, result):
    initial = wait_for_request_drain(live, changed, candidate)
    # Start on the next minute so no terminating incumbent connection can
    # complete inside the candidate's measured intervals.
    start = math.floor(time.time() / 60) * 60 + 60
    time.sleep(max(0, start + request_guard.WINDOW_SECONDS + request_guard.SETTLE_SECONDS - time.time()))
    check_candidate_state(live, before, changed, candidate)
    survivors = candidate_survivors(live, changed, candidate, initial)
    observation = observe_requests(start, initial, survivors=survivors)
    check_candidate_state(live, before, changed, candidate)
    result["request_guard"] = request_guard.score(incumbent, observation)
    require(result["request_guard"]["verdict"] == "PASS", "production_request_guard_trip")


def execute(mode, packet, live, result, *, writer=None):
    """Run one operation. `live` is read-only; only promote and rollback receive a writer."""
    automatic = mode == "auto-promote"
    require((writer is not None) == (mode in {"promote", "auto-promote", "rollback"}), "invalid_execution_binding")
    result["stage"] = "verify_incumbent_baseline"
    receipt = latest_serving_receipt(result["run_id"], recovery_live=live if automatic else None, result=result)
    before = state(live)
    candidate, prior = packet["candidate_image"], packet["prior_image"]
    require(before["image"] == (candidate if mode == "rollback" else prior), "observed_image_changed")
    incumbent_identity = verify_incumbent(live, before, receipt, require_drained=automatic)
    result.update(
        summary(before),
        deployment_uid_before=before["deployment"][0],
        incumbent_receipt={"run_id": receipt["run_id"], "artifact_id": receipt["artifact_id"]},
    )
    if mode == "rollback":
        return rollback(packet, live, writer, result, before=before)
    if automatic:
        if candidate == prior:
            # Duplicate development runs can qualify the already serving digest.
            result["serving_image"] = prior
            return
        require(packet["source_sha"] != receipt["source_sha"], "automatic_source_already_attempted")
        run(
            ["git", "merge-base", "--is-ancestor", receipt["source_sha"], packet["source_sha"]],
            "automatic_source_superseded",
        )

    result["stage"] = "verify_qualified_candidate"
    for fix in REQUIRED_FIXES:
        run(["git", "merge-base", "--is-ancestor", fix, packet["source_sha"]], "required_gcs_fix_missing")
    qualification_receipt = check_qualification(packet, result["workflow_sha"], result, publish=automatic)
    if mode in {"canary", "promote"}:
        result["stage"] = "verify_canary_evidence"
        artifacts = check_canary(packet, result, qualification_receipt)

    if mode in {"canary", "promote"}:
        result["stage"] = "verify_reviewed_preview"
        preview = check_reviewed_preview(packet, result)
        require(before["deployment"] == preview["live_baseline"], "reviewed_baseline_changed")
        result["stage"] = "compare_effective_environment"
        check_effective_environment(live, artifacts, before, result)

    baseline = live.deployment()
    result["stage"] = "server_dry_run_forward"
    admitted = live.probe(baseline, TARGET, prior, candidate)
    result["forward_server_dry_run"] = "PASS"
    result["stage"] = "server_dry_run_baseline_self"
    # Current-state rollback evidence: today's admission accepts the baseline
    # object. Warden evaluates the object, so the oldObject difference between
    # this dry-run and a real restore does not change the verdict (scoped ruling).
    live.probe(baseline, TARGET, prior, prior, allow_same=True)
    result["live_baseline_server_dry_run"] = "PASS"
    result["rollback_evidence"] = "baseline_self_server_dry_run"
    require_unchanged(live, before, prior)
    if mode in {"preview", "canary"}:
        return

    if not automatic:
        verify_canary_cleanup(live, result["canary_run_id"])
    result["stage"] = "check_live_surge_capacity"
    check_capacity(live, baseline, admitted)
    if automatic:
        result["stage"] = "verify_incumbent_request_metrics"
        incumbent = incumbent_requests(receipt, incumbent_identity)
        result["request_guard_metric"] = request_guard.METRIC
    require_unchanged(live, before, prior)

    # From here on the forward write has been attempted. Every exception, not only an
    # admission refusal, goes through recovery: there is no path back to main()'s
    # generic evidence error, and nothing retries the forward write.
    result.update(stage="live_patch_attempted", live_write_attempted=True, reverse_patch="not_attempted")
    try:
        changed = writer.patch_image(baseline, TARGET, prior, candidate)
        result.update(patch_observed=version(changed), patched_deployment_uid=version(changed)[0], requested_image=candidate)
        result["stage"] = "read_post_move_state"
        after = live.deployment()
        require(
            version(after)[0] == before["deployment"][0] and image_of(after, TARGET) == candidate,
            "live_candidate_not_persisted",
        )
        result["stage"] = "server_dry_run_post_move_inverse"
        live.probe(after, TARGET, candidate, prior)
    except Exception as error:
        if isinstance(error, Refused) and result["stage"] == "server_dry_run_post_move_inverse":
            # Admission answered and refused the inverse (or changed more than the image).
            result.update(live_inverse_server_dry_run="REFUSED", inverse_refusal=str(error))
            recover(live, writer, before, candidate, result, trigger=REFUSED_INVERSE)
        else:
            # The write, the post-write read or the probe did not answer: outcome unknown.
            result.update(live_inverse_server_dry_run="UNPROVEN", post_write_failure=categorical(error))
            recover(live, writer, before, candidate, result, trigger=UNCERTAIN_AFTER_WRITE)
    result["live_inverse_server_dry_run"] = "PASS"

    result["stage"] = "verify_serving"
    try:
        identity = verify_serving(live, before, changed, candidate, result)
    except Exception as error:
        result["post_write_failure"] = categorical(error)
        if automatic:
            recover(live, writer, before, candidate, result, trigger=UNCERTAIN_AFTER_WRITE)
        hold(live, result, "forward_serving_unverified", reason=UNCERTAIN_AFTER_WRITE)
    if automatic:
        result["stage"] = "verify_candidate_request_metrics"
        try:
            verify_candidate_requests(live, before, changed, candidate, incumbent, result)
        except Exception as error:
            failure = categorical(error)
            result["post_write_failure"] = failure
            result.setdefault("request_guard", {
                "verdict": "UNPROVEN", "incumbent_image": before["image"], "incumbent": asdict(incumbent),
            })
            trigger = "PRODUCTION_REQUEST_GUARD_TRIP" if failure == "production_request_guard_trip" else "PRODUCTION_REQUEST_GUARD_UNPROVEN"
            recover(live, writer, before, candidate, result, trigger=trigger)
    result.update(
        deploy_status_report="PASS",
        serving_image=candidate,
        serving_template_sha256=template_sha256(changed),
        serving_deployment_uid=identity["deployment_uid"],
        serving_generation=identity["generation"],
        ready_replicas=identity["ready_replicas"],
    )


def categorical(error):
    """A receipt-safe label: Refused reasons are categorical; anything else is its type only."""
    return str(error) if isinstance(error, Refused) else f"unexpected_{type(error).__name__}"


def hold(live, result, hold_stage, *, reason):
    """End in a HOLD with the observed state. Nothing after this point may patch."""
    try:
        observed = live.deployment()
        observed_uid, observed_image = version(observed)[0], image_of(observed, TARGET)
    except Exception:  # The hold must be reported even if the read fails.
        observed_uid, observed_image = "unread", "unread"
    result.update(
        stage="hold",
        hold_stage=hold_stage,
        reason=reason,
        manual_restore_path=MANUAL_RESTORE_PATH.format(baseline=result["prior_image"]),
        deployment_uid_observed=observed_uid,
        serving_image_observed=observed_image,
    )
    deploy_status_report(strict=False)
    raise Hold(reason)


def recover(live, writer, before, candidate, result, *, trigger):
    """After a failed post-write gate: the one reverse if fresh preconditions are known, else HOLD."""
    result["stage"] = "recover_after_write"
    try:
        observed = live.deployment()
        known = version(observed)[0] == before["deployment"][0] and image_of(observed, TARGET) == candidate
    except Exception as error:
        result["post_write_failure"] = result.get("post_write_failure") or categorical(error)
        hold(live, result, "post_write_state_unread", reason=UNCERTAIN_AFTER_WRITE)
    if not known:
        result["reverse_patch"] = "rejected_on_preconditions"
        hold(live, result, "post_write_state_unexpected", reason=UNCERTAIN_AFTER_WRITE)
    reverse_once(live, writer, before, candidate, result, trigger=trigger)


def reverse_once(live, writer, before, candidate, result, *, trigger):
    """Condition 1: exactly one guarded reverse patch after the forward write failed a gate.

    Fresh preconditions: the Deployment is re-read immediately before the patch, so
    it tests the same UID, the current resourceVersion, the pusher container and the
    candidate image. On success the baseline rollout and readiness are verified and
    the run reports REVERSED (still a failed promote). Any failure of the patch or
    of that verification is a HOLD with no further patch.
    """
    prior = before["image"]
    result["stage"] = "reverse_after_write"
    try:
        fresh = live.deployment()
        require(
            version(fresh)[0] == before["deployment"][0]
            and image_of(fresh, TARGET) == candidate
            and template_sha256(with_image(fresh, TARGET, prior)) == before["template_sha256"],
            "reverse_preconditions_changed",
        )
    except Exception as error:
        result.update(reverse_patch="rejected_on_preconditions", reverse_refusal=categorical(error))
        hold(live, result, "reverse_preconditions_unproven", reason=trigger)
    try:
        reversed_obj = writer.patch_image(fresh, TARGET, candidate, prior)
        result.update(
            reverse_patch="succeeded",
            reverse_patch_observed=version(reversed_obj),
            reverse_patched_deployment_uid=version(reversed_obj)[0],
        )
    except Exception as error:  # Any outcome but a confirmed reverse is uncertain: hold.
        result.update(
            reverse_patch="rejected" if isinstance(error, Refused) else "unconfirmed",
            reverse_refusal=categorical(error),
        )
        hold(live, result, "reverse_patch_failed", reason=trigger)
    try:
        result["stage"] = "verify_reverse_serving"
        identity = verify_serving(live, before, reversed_obj, prior, result)
    except Exception as error:
        result["reverse_refusal"] = categorical(error)
        hold(live, result, "reverse_serving_unverified", reason=trigger)
    result.update(
        stage="reversed_after_write",
        reason=f"{trigger}_REVERSED",
        deploy_status_report="PASS",
        serving_image=prior,
        serving_template_sha256=template_sha256(reversed_obj),
        serving_deployment_uid=identity["deployment_uid"],
        serving_generation=identity["generation"],
        ready_replicas=identity["ready_replicas"],
    )
    raise Reversed(f"{trigger}_REVERSED")


def rollback(packet, live, writer, result, *, before):
    prior = packet["prior_image"]
    candidate = packet["candidate_image"]
    result["stage"] = "verify_protected_promotion"
    run_id = packet["promotion"]["run_id"]
    promotion = download_receipt(run_id)
    require(
        promotion["mode"] in {"promote", "auto-promote"}
        and all(promotion[key] == value for key, value in evidence_binding(packet).items()),
        "protected_promotion_mismatch",
    )
    verify_image_only_receipt(promotion, run_id)
    require(
        before["deployment"][0] == promotion["serving_deployment_uid"]
        and before["namespace_uid"] == promotion["namespace_uid"]
        and before["template_sha256"] == promotion["serving_template_sha256"]
        and result["dependencies_sha256"] == promotion["dependencies_sha256"],
        "protected_promotion_state_changed",
    )
    result["promotion_run_id"] = run_id
    result["stage"] = "verify_baseline_registry"
    digest = run(
        ["gcloud", "container", "images", "describe", prior, "--format=value(image_summary.digest)"],
        "baseline_registry_unavailable",
    ).strip()
    require(digest == prior.split("@")[1], "baseline_registry_mismatch")
    result["stage"] = "observe_candidate"
    deployment = live.deployment()
    require(version(deployment) == before["deployment"], "state_changed_while_verifying")
    result["stage"] = "server_dry_run_inverse"
    live.probe(deployment, TARGET, candidate, prior)
    result["live_inverse_server_dry_run"] = "PASS"
    require_unchanged(live, before, candidate)
    result.update(stage="live_patch_attempted", live_write_attempted=True, reverse_patch="not_attempted")
    try:
        changed = writer.patch_image(deployment, TARGET, candidate, prior)
        result.update(patch_observed=version(changed), patched_deployment_uid=version(changed)[0], requested_image=prior)
        result["stage"] = "verify_serving"
        identity = verify_serving(live, before, changed, prior, result)
    except Exception as error:
        # Rollback is itself the reverse; a failure after its write is never retried.
        result["post_write_failure"] = categorical(error)
        hold(live, result, "rollback_unverified", reason=UNCERTAIN_AFTER_WRITE)
    result.update(
        deploy_status_report="PASS",
        serving_image=prior,
        serving_template_sha256=template_sha256(changed),
        serving_deployment_uid=identity["deployment_uid"],
        serving_generation=identity["generation"],
        ready_replicas=identity["ready_replicas"],
    )


def main():
    result = {"schema": 2, "status": "REFUSED", "stage": "read_protected_evidence"}
    try:
        mode = os.environ["IMAGE_ONLY_MODE"]
        workflow_sha = os.environ["GITHUB_WORKFLOW_SHA"]
        run_id = int(os.environ["GITHUB_RUN_ID"])
        result.update(mode=mode, workflow_sha=workflow_sha, run_id=run_id)
        automatic = mode == "auto-promote"
        if automatic:
            require(os.environ["GITHUB_EVENT_NAME"] == "workflow_run", "invalid_automatic_event")
            dispatch = workflow_run_metadata(
                run_id, PROMOTION_WORKFLOW, expected_sha=workflow_sha, require_success=False, event="workflow_run",
            )
            require(dispatch["status"] == "in_progress", "protected_run_unqualified")
        else:
            packet = json.loads(os.environ["PUSHER_IMAGE_ONLY_EVIDENCE"])
            validate_packet(packet, mode, workflow_sha, run_id)
            result["approvals"] = {"current": run_approvals(run_id)}
            require(
                packet["source_sha"] == os.environ["SOURCE_SHA"]
                and packet["candidate_image"].split("@")[1] == os.environ["REQUESTED_DIGEST"]
                and packet["qualification_run_id"] == int(os.environ["QUALIFICATION_RUN_ID"]),
                "dispatch_evidence_mismatch",
            )
        raw = Cluster(Path(os.environ["KUBECONFIG"]), os.environ["LIVE_CONTEXT"], isolated=False)
        live = ReadOnlyCluster(raw)
        if automatic:
            packet = automatic_packet(live)
        result.update(evidence_binding(packet))
        writer = (
            LiveWriter(raw, Path(os.environ["PUSHER_IMAGE_ONLY_WRITE_MARKER"]))
            if mode in {"promote", "auto-promote", "rollback"} else None
        )
        execute(mode, packet, live, result, writer=writer)
        result.update(status="PASS", stage="complete")
    except Hold as error:
        result.update(status="HOLD", reason=str(error))
    except Reversed as error:
        result.update(status="REVERSED", reason=str(error))
    except Refused as error:
        result["reason"] = str(error)
    except (ReceiptError, GateError):
        result["reason"] = "canary_readiness_or_capacity_unproven"
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        IndexError,
        subprocess.TimeoutExpired,
    ):
        result["reason"] = "missing_invalid_or_unavailable_evidence"
    except Exception as error:  # The receipt must always be printed.
        result["reason"] = f"unexpected_{type(error).__name__}"
    if result.get("live_write_attempted") and result["status"] not in {"PASS", "HOLD", "REVERSED"}:
        # Defence in depth: execute() routes every post-write failure to recovery, but a
        # write that was attempted must never end as an ordinary refusal that nobody pages.
        result.update(
            status="HOLD",
            post_write_failure=result.get("reason"),
            reason=UNCERTAIN_AFTER_WRITE,
            hold_stage=result.get("hold_stage") or "unhandled_after_write",
            manual_restore_path=MANUAL_RESTORE_PATH.format(baseline=result["prior_image"]),
        )
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
