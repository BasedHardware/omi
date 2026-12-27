#!/usr/bin/env python3
"""Validate the immutable Pusher artifact selected from a dev qualification run.

The production workflow downloads a small, non-secret attestation artifact from
the selected development Pusher deployment run.  This verifier binds the digest
to that successful run's immutable source identity before the workflow can copy
the image to the production registry or mutate the production Helm release.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import functools
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import yaml

DIGEST_RE = re.compile(r"^sha256:[a-f0-9]{64}$")
SHA_RE = re.compile(r"^[a-f0-9]{40}$")
IMAGE_RE = re.compile(r"^[a-z0-9](?:[a-z0-9._/-]*[a-z0-9])?@sha256:[a-f0-9]{64}$")
SCHEMA_VERSION = 2
RECEIPT_SCHEMA_VERSION = 1
ROOT = Path(__file__).resolve().parents[2]
DEPLOYMENT_RECEIPT_FIELDS = {
    "schema_version",
    "environment",
    "recorded_at",
    "run_id",
    "source_sha",
    "image",
    "rendered_chart_sha256",
    "config_sha256",
    "expected_pod_template_sha256",
    "live_pod_template_sha256",
    "live_identity",
}
CONFIG_PROJECTION_FIELDS = ("rendered_config_sha256", "preserved_config_sha256")
PREROLL_CONFIG_PROJECTION_FIELDS = ("prior_rendered_config_sha256", "prior_preserved_config_sha256")
# The composed runtime env registry carries every service's flags, so hashing
# its bytes made any unrelated flag ruling invalidate every dev qualification.
# The contract binds only the Pusher projection of it (see
# pusher_runtime_env_projection); the YAML sources compose into this file and
# CI keeps it in sync with them.
RUNTIME_ENV_MANIFEST = ROOT / "backend/deploy/runtime_env.yaml"
RUNTIME_ENV_ENVIRONMENTS = ("dev", "prod")
RUNTIME_ENV_SCALAR_KEYS = ("gcp_project", "compute_project", "data_plane_project", "runtime_gcp_project", "region")
CONTRACT_FILES = (
    ROOT / "backend/scripts/pusher_release_receipt.py",
    ROOT / "backend/scripts/pusher_semantic_probe.py",
    ROOT / "backend/scripts/pusher_prod_canary.py",
    ROOT / "backend/scripts/listen_canary_routes.py",
    ROOT / "backend/scripts/listen_canary_guard.py",
    ROOT / "backend/scripts/verify_pusher_live_alert_route.py",
    ROOT / "backend/scripts/runtime_env_capability_contracts.py",
    ROOT / "backend/scripts/runtime_env_validation/manifest.py",
    ROOT / "backend/scripts/validate-backend-runtime-env.py",
    ROOT / "backend/config/memory_rollout.py",
    ROOT / "backend/scripts/verify_pusher_promotion_evidence.py",
    ROOT / "backend/testing/release_fixtures/transcription-release-probe.json",
    ROOT / "backend/testing/release_fixtures/transcription-release-probe.wav",
    ROOT / ".github/workflows/gcp_backend_pusher_auto_deploy.yml",
    ROOT / ".github/workflows/gcp_backend_pusher.yml",
)


# Include the workflow entry points and their shared imports and subprocesses.
# test_pusher_auto_deploy_paths.py checks the workflow entry points against this list.
# Runtime env is compared semantically through the shared Pusher projection.
CONTROL_PATHS = (
    "backend/scripts/pusher_*.py",
    "backend/scripts/verify_pusher_*.py",
    "backend/scripts/admit_role_image.py",
    "backend/scripts/census_age_retirement.py",
    "backend/scripts/cloud_run_scope.py",
    "backend/scripts/deploy-backend-config.sh",
    "backend/scripts/deploy_status_report.py",
    "backend/scripts/firebase_release_probe_token.py",
    "backend/scripts/firestore_field_indexes.py",
    "backend/scripts/firestore_workflow_policy.py",
    "backend/scripts/guard_eval.py",
    "backend/scripts/listen_canary_guard.py",
    "backend/scripts/listen_canary_routes.py",
    "backend/scripts/monitoring_scope.py",
    "backend/scripts/provision_monitoring_alerts.py",
    "backend/scripts/reconcile_firestore_indexes.py",
    "backend/scripts/redis_pager_route.py",
    "backend/scripts/render_backend_runtime_env.py",
    "backend/scripts/render_gke_backend_config.py",
    "backend/scripts/resolve_service_images.py",
    "backend/scripts/runtime_env_canary_ops.py",
    "backend/scripts/runtime_env_capability_contracts.py",
    "backend/scripts/runtime_env_compat.py",
    "backend/scripts/runtime_env_durable_dispatch_contracts.py",
    "backend/scripts/runtime_env_memory_contract.py",
    "backend/scripts/runtime_env_parakeet_contract.py",
    "backend/scripts/runtime_env_validation",
    "backend/scripts/runtime_image_contracts.py",
    "backend/scripts/runtime_image_dependencies.py",
    "backend/scripts/serving_has.py",
    "backend/scripts/serving_revision.py",
    "backend/scripts/sync_backfill_routing.py",
    "backend/scripts/train_readback.py",
    "backend/scripts/validate-backend-runtime-env.py",
    "backend/scripts/validate_object_lake_bucket_contract.py",
    "backend/cloud-run-guard.json",
    "backend/config/memory_rollout.py",
    # Pure policy modules imported by the deployment validators/renderers.
    "backend/config/prerecorded_stt.py",
    "backend/config/stt_provider_policy.py",
    "backend/config/live_stt_gpu_fleet.py",
    "backend/config/plan_catalog_generated.py",
    "backend/config/refactor_switches.py",
    "backend/utils/pusher_storage_budget.py",
    "backend/utils/metrics.py",
    "backend/charts/pusher",
    # Pusher mode reads only this export for the prepublish and postrollout
    # checks. The other exports, fleet gate and mute timings belong to fleet/import mode.
    "backend/charts/monitoring/alerts/pusher-finalization.json",
    "backend/charts/backend-listen/dev_omi_backend_listen_values.yaml",
    "backend/charts/backend-listen/prod_omi_backend_listen_values.yaml",
    "backend/charts/monitoring/kube-prometheus-stack/dev_omi_monitoring_values.yaml",
    "backend/charts/monitoring/dashboards/gke/pusher.json",
    "config/diarization-cohort-stages.json",
    "backend/testing/release_fixtures",
    ".github/scripts/verify_backend_release_admission.py",
    ".github/scripts/pusher_image_only.py",
    # The canary inverse helper and its only first-party import. The canary job
    # runs them from the workflow-control revision; admission keeps the runtime
    # checkout's copies byte-identical so the receipt's producer is unambiguous.
    ".github/scripts/pusher_canary_inverse.py",
    ".github/scripts/pusher_image_rehearsal.py",
    ".github/workflows/gcp_backend_pusher.yml",
    ".github/workflows/gcp_backend_pusher_auto_deploy.yml",
    ".github/workflows/release-eligibility.yml",
    ".github/actions/release-eligibility",
    ".github/actions/firestore-readiness",
    ".github/actions/deployment-summary",
    ".github/actions/deployment-notifier",
)


class EvidenceError(ValueError):
    """The selected development run cannot prove a safe promotion."""


def load_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise EvidenceError(f"could not read JSON evidence {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise EvidenceError(f"{path}: expected a JSON object")
    return value


def canonical_sha256(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def pusher_runtime_env_projection(manifest_path: Path = RUNTIME_ENV_MANIFEST) -> dict[str, Any]:
    """Return the slice of the composed runtime env that Pusher deploys with.

    That is the Pusher service block plus the shared backend ConfigMap, which
    the prod job writes before Helm and the Pusher pod envFroms wholesale.
    """

    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    manifest = yaml.load(manifest_path.read_text(encoding="utf-8"), Loader=loader)  # noqa: S506 - safe loader
    environments = manifest.get("environments") if isinstance(manifest, dict) else None
    if not isinstance(environments, dict):
        raise EvidenceError(f"{manifest_path}: missing environments mapping")
    projection: dict[str, Any] = {"schema_version": manifest.get("schema_version")}
    for name in RUNTIME_ENV_ENVIRONMENTS:
        environment = environments.get(name)
        gke = environment.get("gke") if isinstance(environment, dict) else None
        if not isinstance(gke, dict) or not isinstance(gke.get("pusher"), dict):
            raise EvidenceError(f"{manifest_path}: environments.{name}.gke.pusher is missing")
        if not isinstance(gke.get("config_map"), dict):
            raise EvidenceError(f"{manifest_path}: environments.{name}.gke.config_map is missing")
        projection[name] = {
            "pusher": gke["pusher"],
            "config_map": gke["config_map"],
            **{key: environment.get(key) for key in RUNTIME_ENV_SCALAR_KEYS},
        }
    return projection


@functools.lru_cache(maxsize=4)
def _pusher_runtime_env_sha256(manifest_path: Path) -> str:
    # Cached as an immutable digest: the registry is large and validate() runs per phase.
    return canonical_sha256(pusher_runtime_env_projection(manifest_path))


def contract_fingerprint(manifest_path: Path = RUNTIME_ENV_MANIFEST, *, root: Path = ROOT) -> str:
    files = {}
    for path in CONTRACT_FILES:
        relative = path.relative_to(ROOT)
        candidate = root / relative
        files[str(relative)] = hashlib.sha256(candidate.read_bytes()).hexdigest()
    return canonical_sha256(
        {
            "files": files,
            "pusher_runtime_env": _pusher_runtime_env_sha256(manifest_path),
        }
    )


def _timestamp(value: Any, label: str, errors: list[str]) -> datetime | None:
    if not isinstance(value, str):
        errors.append(f"{label} must be an RFC3339 timestamp")
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        errors.append(f"{label} must be an RFC3339 timestamp")
        return None
    if parsed.tzinfo is None:
        errors.append(f"{label} must include a timezone")
        return None
    return parsed.astimezone(timezone.utc)


def _validate_semantic_probe(probe: Any, *, source_sha: Any, digest: Any, deployment_receipt_sha256: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(probe, dict):
        return ["semantic probe evidence is missing"]
    if probe.get("status") != "PASS":
        return ["semantic probe status must be PASS; NOT_RUN, failure, and missing evidence block production"]
    expected_fields = {
        "schema_version",
        "status",
        "evidence_id",
        "candidate",
        "window",
        "samples",
        "synthetic_uid_class",
        "producer_observation",
        "consumer_readback",
        "live_segment_window",
    }
    if not expected_fields <= set(probe) or set(probe) - expected_fields - {"word_counts"}:
        errors.append("semantic probe evidence has an unexpected schema")
    if "word_counts" in probe:
        word_counts = probe["word_counts"]
        if (
            not isinstance(word_counts, dict)
            or set(word_counts) != {"live", "expected"}
            or any(
                not isinstance(word_counts.get(key), int)
                or isinstance(word_counts.get(key), bool)
                or word_counts[key] < 1
                for key in ("live", "expected")
            )
        ):
            errors.append("semantic probe word_counts must contain positive live and expected integers")
    if probe.get("schema_version") != 1:
        errors.append("semantic probe evidence must use schema_version=1")
    if probe.get("synthetic_uid_class") != "firebase_release_probe":
        errors.append("semantic probe must use the isolated Firebase release-probe principal")
    if probe.get("producer_observation") != {"status": "PASS", "candidate_pod_count": 1}:
        errors.append("semantic probe must observe the run on an exact candidate Pusher pod")
    if probe.get("consumer_readback") != {"status": "PASS"}:
        errors.append("semantic probe must complete authenticated durable consumer read-back")
    if not isinstance(probe.get("evidence_id"), str) or not probe["evidence_id"].strip():
        errors.append("semantic probe evidence_id must be non-empty")
    candidate = probe.get("candidate") if isinstance(probe.get("candidate"), dict) else {}
    if candidate != {
        "source_sha": source_sha,
        "image_digest": digest,
        "deployment_receipt_sha256": deployment_receipt_sha256,
    }:
        errors.append("semantic probe candidate does not match the exact deployed candidate receipt")
    window = probe.get("window") if isinstance(probe.get("window"), dict) else {}
    if set(window) != {"started_at", "ended_at", "closed_at"}:
        errors.append("semantic probe window must declare started_at, ended_at, and closed_at")
    started = _timestamp(window.get("started_at"), "semantic probe started_at", errors)
    ended = _timestamp(window.get("ended_at"), "semantic probe ended_at", errors)
    closed = _timestamp(window.get("closed_at"), "semantic probe closed_at", errors)
    if started is not None and ended is not None and closed is not None and not (started < ended <= closed):
        errors.append("semantic probe window must be closed after its complete observation interval")
    if closed is not None and closed > datetime.now(timezone.utc):
        errors.append("semantic probe closed_at cannot be in the future")
    samples = probe.get("samples") if isinstance(probe.get("samples"), dict) else {}
    if set(samples) != {"attempted", "succeeded", "failed"}:
        errors.append("semantic probe samples must declare attempted, succeeded, and failed")
    attempted = samples.get("attempted")
    succeeded = samples.get("succeeded")
    failed = samples.get("failed")
    if (
        not isinstance(attempted, int)
        or isinstance(attempted, bool)
        or attempted < 1
        or succeeded != attempted
        or failed != 0
    ):
        errors.append("semantic probe PASS requires at least one sample, all successful and none failed")
    live_segment_window = probe.get("live_segment_window") if isinstance(probe.get("live_segment_window"), dict) else {}
    if set(live_segment_window) != {"matched", "segment_text_chars"}:
        errors.append("semantic probe live_segment_window must declare matched and segment_text_chars")
    if not isinstance(live_segment_window.get("matched"), bool):
        errors.append("semantic probe live_segment_window.matched must be a boolean")
    segment_text_chars = live_segment_window.get("segment_text_chars")
    if not isinstance(segment_text_chars, int) or isinstance(segment_text_chars, bool) or segment_text_chars < 0:
        errors.append("semantic probe live_segment_window.segment_text_chars must be a non-negative integer")
    return errors


def _validate_canary(
    canary: Any,
    semantic_evidence: dict[str, Any],
    canary_run: dict[str, Any],
    canary_deployment_receipt: dict[str, Any],
    *,
    source_sha: Any,
    digest: Any,
    qualification_deployment_receipt_sha256: Any,
    expected_canary_workflow_id: int,
    expected_canary_run_id: int,
    expected_canary_workflow_sha: str,
) -> list[str]:
    errors: list[str] = []
    if not isinstance(canary, dict):
        return ["production canary evidence is missing"]
    if canary.get("status") != "PASS":
        return ["production canary status must be PASS; unattributable or NOT_RUN evidence blocks promotion"]
    expected_fields = {
        "schema_version",
        "status",
        "evidence_id",
        "candidate",
        "window",
        "sessions",
        "outcomes",
        "approval_run_id",
        "protected_environment",
        "deployment_identity",
        "semantic_evidence_sha256",
    }
    if set(canary) != expected_fields:
        errors.append("production canary evidence has an unexpected schema")
    if canary.get("schema_version") != 1:
        errors.append("production canary evidence must use schema_version=1")
    if canary.get("approval_run_id") != expected_canary_run_id:
        errors.append("production canary approval_run_id does not match the selected protected run")
    if canary.get("protected_environment") != "prod":
        errors.append("production canary evidence must be generated under the prod environment")
    candidate = canary.get("candidate") if isinstance(canary.get("candidate"), dict) else {}
    if candidate != {
        "source_sha": source_sha,
        "image_digest": digest,
        "qualification_deployment_receipt_sha256": qualification_deployment_receipt_sha256,
        "canary_deployment_receipt_sha256": canonical_sha256(canary_deployment_receipt),
    }:
        errors.append("production canary evidence does not match the exact candidate receipt")
    canary_image = (
        canary_deployment_receipt.get("image") if isinstance(canary_deployment_receipt.get("image"), dict) else {}
    )
    pusher_identity = (
        canary_deployment_receipt.get("live_identity")
        if isinstance(canary_deployment_receipt.get("live_identity"), dict)
        else {}
    )
    identity = canary.get("deployment_identity") if isinstance(canary.get("deployment_identity"), dict) else {}
    listener_identity = identity.get("listener") if isinstance(identity.get("listener"), dict) else {}
    pusher_pods = pusher_identity.get("pods")
    if (
        canary_deployment_receipt.get("environment") != "prod"
        or canary_deployment_receipt.get("run_id") != expected_canary_run_id
        or canary_deployment_receipt.get("source_sha") != source_sha
        or canary_image.get("digest") != digest
        or identity.get("pusher") != pusher_identity
        or pusher_identity.get("namespace") != "prod-omi-backend"
        or pusher_identity.get("replicas") != 1
        or pusher_identity.get("ready_replicas") != 1
        or pusher_identity.get("deployment_name") != f"prod-omi-pusher-canary-{expected_canary_run_id}"
        or not isinstance(pusher_pods, list)
        or len(pusher_pods) != 1
        or any(
            not isinstance(pod, dict)
            or set(pod) != {"name", "uid", "image_id"}
            or not isinstance(pod.get("name"), str)
            or not pod["name"]
            or not isinstance(pod.get("uid"), str)
            or not pod["uid"]
            or not isinstance(pod.get("image_id"), str)
            or not pod["image_id"].endswith(f"@{digest}")
            for pod in pusher_pods
        )
    ):
        errors.append("production canary does not prove one exact isolated candidate Pusher pod")
    if (
        listener_identity.get("ordinary_service_selector_excluded") is not True
        or listener_identity.get("pusher_url_class") != "isolated_cluster_service"
        or listener_identity.get("deployment_name") != f"prod-omi-listener-canary-{expected_canary_run_id}"
        or not isinstance(listener_identity.get("runtime_image"), str)
        or "@sha256:" not in listener_identity["runtime_image"]
        or not listener_identity.get("deployment_uid")
        or not listener_identity.get("pod_uid")
        or not isinstance(listener_identity.get("service_selectors_evaluated"), int)
        or isinstance(listener_identity.get("service_selectors_evaluated"), bool)
        or listener_identity["service_selectors_evaluated"] < 1
        or not isinstance(listener_identity.get("service_selector_snapshot_sha256"), str)
        or not DIGEST_RE.fullmatch(listener_identity["service_selector_snapshot_sha256"])
    ):
        errors.append("production canary does not prove an isolated digest-pinned listener clone")
    if not isinstance(canary.get("semantic_evidence_sha256"), str) or not DIGEST_RE.fullmatch(
        canary["semantic_evidence_sha256"]
    ):
        errors.append("production canary must bind its exact semantic evidence")
    elif canary["semantic_evidence_sha256"] != canonical_sha256(semantic_evidence):
        errors.append("production canary semantic evidence hash does not match the supplied probe receipt")
    errors.extend(
        _validate_semantic_probe(
            semantic_evidence,
            source_sha=source_sha,
            digest=digest,
            deployment_receipt_sha256=canonical_sha256(canary_deployment_receipt),
        )
    )
    if not isinstance(canary.get("evidence_id"), str) or not canary["evidence_id"].strip():
        errors.append("production canary evidence_id must be non-empty")
    window = canary.get("window") if isinstance(canary.get("window"), dict) else {}
    started = _timestamp(window.get("started_at"), "production canary started_at", errors)
    ended = _timestamp(window.get("ended_at"), "production canary ended_at", errors)
    closed = _timestamp(window.get("closed_at"), "production canary closed_at", errors)
    if set(window) != {"started_at", "ended_at", "closed_at"}:
        errors.append("production canary window must declare started_at, ended_at, and closed_at")
    if started is not None and ended is not None and closed is not None and not (started < ended <= closed):
        errors.append("production canary window must be closed after its complete observation interval")
    if closed is not None and closed > datetime.now(timezone.utc):
        errors.append("production canary closed_at cannot be in the future")
    sessions = canary.get("sessions") if isinstance(canary.get("sessions"), dict) else {}
    attributed = sessions.get("attributed")
    if set(sessions) != {"attributed", "unattributed"}:
        errors.append("production canary sessions must declare attributed and unattributed counts")
    if (
        not isinstance(attributed, int)
        or isinstance(attributed, bool)
        or attributed < 1
        or sessions.get("unattributed") != 0
    ):
        errors.append("production canary PASS requires attributable sessions and zero unattributed sessions")
    outcomes = canary.get("outcomes") if isinstance(canary.get("outcomes"), dict) else {}
    if set(outcomes) != {"evaluated", "terminal_success", "terminal_failure", "pending"}:
        errors.append("production canary outcomes must declare evaluated and every terminal or pending class")
    evaluated = outcomes.get("evaluated")
    counted_outcomes = [outcomes.get(name) for name in ("terminal_success", "terminal_failure", "pending")]
    if (
        not isinstance(evaluated, int)
        or isinstance(evaluated, bool)
        or evaluated < 1
        or any(not isinstance(value, int) or isinstance(value, bool) or value < 0 for value in counted_outcomes)
        or sum(counted_outcomes) != evaluated
        or outcomes.get("terminal_success") != evaluated
        or outcomes.get("terminal_failure") != 0
        or outcomes.get("pending") != 0
    ):
        errors.append("production canary PASS requires complete accounting with every outcome terminal-successful")
    if isinstance(attributed, int) and not isinstance(attributed, bool) and isinstance(evaluated, int):
        if attributed != evaluated:
            errors.append("production canary must evaluate every and only attributable candidate session")
    if canary_run.get("id") != expected_canary_run_id:
        errors.append("selected canary workflow API result does not match the requested run id")
    if canary_run.get("workflow_id") != expected_canary_workflow_id:
        errors.append("production canary receipt was not emitted by the protected Pusher workflow")
    if canary_run.get("event") != "workflow_dispatch" or canary_run.get("head_branch") != "main":
        errors.append("production canary receipt must come from a protected main workflow dispatch")
    if canary_run.get("status") not in {"in_progress", "completed"}:
        errors.append("production canary receipt run is not active or successfully completed")
    if canary_run.get("status") == "completed" and canary_run.get("conclusion") != "success":
        errors.append("production canary receipt run did not complete successfully")
    workflow_sha = expected_canary_workflow_sha or source_sha
    if not isinstance(workflow_sha, str) or not SHA_RE.fullmatch(workflow_sha) or workflow_sha == "0" * 40:
        errors.append("expected canary workflow source must be a full nonzero lowercase SHA")
    if canary_run.get("head_sha") != workflow_sha:
        if expected_canary_workflow_sha:
            errors.append("production canary run does not match the trusted workflow source")
        else:
            errors.append("production canary receipt run source does not match the checked-out production source")
    return errors


def _validate_final_deployment(
    final_receipt: Any,
    canary_receipt: dict[str, Any],
    *,
    source_sha: Any,
    digest: Any,
    repository: Any,
    run_id: int,
    preroll_receipt: Any = None,
    forward_config_sha256: str | None = None,
) -> list[str]:
    errors: list[str] = []
    if not isinstance(final_receipt, dict):
        return ["final production deployment receipt is missing"]
    if final_receipt.get("schema_version") != RECEIPT_SCHEMA_VERSION:
        errors.append(f"final deployment receipt must use schema_version={RECEIPT_SCHEMA_VERSION}")
    final_fields = set(final_receipt)
    extended_fields = DEPLOYMENT_RECEIPT_FIELDS | set(CONFIG_PROJECTION_FIELDS)
    if final_fields not in (DEPLOYMENT_RECEIPT_FIELDS, extended_fields):
        errors.append("final deployment receipt has an unexpected schema")
    image = final_receipt.get("image") if isinstance(final_receipt.get("image"), dict) else {}
    identity = final_receipt.get("live_identity") if isinstance(final_receipt.get("live_identity"), dict) else {}
    if final_receipt.get("environment") != "prod" or final_receipt.get("source_sha") != source_sha:
        errors.append("final deployment receipt does not match the checked-out production source")
    if image != {"repository": repository, "digest": digest}:
        errors.append("final deployment receipt does not match the exact promoted image")
    if final_receipt.get("run_id") != run_id:
        errors.append("final deployment receipt was not recorded by the protected canary run")
    if final_receipt.get("expected_pod_template_sha256") != final_receipt.get("live_pod_template_sha256"):
        errors.append("final production PodTemplate does not match the expected render")
    if (
        identity.get("namespace") != "prod-omi-backend"
        or identity.get("deployment_name") != "prod-omi-pusher"
        or not isinstance(identity.get("replicas"), int)
        or isinstance(identity.get("replicas"), bool)
        or identity.get("replicas", 0) < 1
        or identity.get("ready_replicas") != identity.get("replicas")
        or identity.get("observed_generation") != identity.get("generation")
        or not isinstance(identity.get("pods"), list)
        or len(identity.get("pods", [])) != identity.get("replicas")
        or any(
            not isinstance(pod, dict) or not str(pod.get("image_id", "")).endswith(f"@{digest}")
            for pod in identity.get("pods", [])
        )
    ):
        errors.append("final deployment receipt does not prove the fully ready shared production Pusher")
    projection, projection_errors = _receipt_projection(final_receipt, "final deployment receipt")
    errors.extend(projection_errors)
    if projection is not None:
        canary_rendered = canary_receipt.get("rendered_config_sha256")
        if canary_rendered is None:
            canary_rendered = canary_receipt.get("config_sha256")
        if not DIGEST_RE.fullmatch(str(canary_rendered or "")):
            errors.append("isolated canary-qualified ConfigMap lacks an exact rendered sha256 digest")
        elif projection["rendered_config_sha256"] != canary_rendered:
            errors.append("final production ConfigMap does not match the isolated canary-qualified ConfigMap")
        prior_projection, prior_errors = _preroll_projection(preroll_receipt)
        errors.extend(prior_errors)
        if prior_projection is not None:
            if projection["preserved_config_sha256"] != prior_projection["prior_preserved_config_sha256"]:
                errors.append("final production ConfigMap preserved non-rendered keys changed from the pre-roll state")
        elif (
            isinstance(preroll_receipt, dict)
            and DIGEST_RE.fullmatch(str(preroll_receipt.get("prior_config_sha256") or ""))
            and (
                final_receipt.get("config_sha256") == preroll_receipt.get("prior_config_sha256")
                or (
                    forward_config_sha256 is not None
                    and DIGEST_RE.fullmatch(forward_config_sha256)
                    and final_receipt.get("config_sha256") == forward_config_sha256
                )
            )
        ):
            # Legacy pre-roll receipt without projection digests: exact whole-map equality
            # with either the pre-roll state or the authenticated forward pre-rollback state
            # proves every key, rendered or preserved, stayed unchanged.
            pass
        else:
            errors.append(
                "final production ConfigMap preserved keys require the pre-roll receipt digest "
                "or an unchanged whole-map pre-roll or forward hash"
            )
    elif final_receipt.get("config_sha256") != canary_receipt.get("config_sha256"):
        errors.append("final production ConfigMap does not match the isolated canary-qualified ConfigMap")
    return errors


def _verify_qualified_source_closure(
    qualified_sha: str,
    checked_out_sha: str,
    checkout_repository: Path,
    image_repository: Any = "",
) -> list[str]:
    closure_script = ROOT / "backend/scripts/verify_pusher_source_closure.py"
    command = [sys.executable, str(closure_script)]
    # Plan B B3: a qualification naming the backend-pusher role image compares
    # that image's closure (Dockerfile.roles pusher target), not the fat one.
    if isinstance(image_repository, str) and image_repository:
        command += ["--image-repository", image_repository]
    try:
        closure = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        return [f"could not derive the Pusher source closure: {exc}"]
    if closure.returncode != 0:
        return [f"could not derive the Pusher source closure (exit {closure.returncode})"]
    paths = closure.stdout.split()
    if not paths:
        return ["Pusher source closure derivation returned no paths"]
    try:
        ancestry = subprocess.run(
            ["git", "-C", str(checkout_repository), "merge-base", "--is-ancestor", qualified_sha, checked_out_sha],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        return [f"could not check qualified source ancestry in the production checkout: {exc}"]
    if ancestry.returncode == 1:
        return [
            f"qualified development source {qualified_sha} is not an ancestor of the checked-out "
            f"production source {checked_out_sha}"
        ]
    if ancestry.returncode != 0:
        return [
            f"could not check qualified source ancestry in the production checkout (git exit {ancestry.returncode})"
        ]
    try:
        diff = subprocess.run(
            ["git", "-C", str(checkout_repository), "diff", "--quiet", qualified_sha, checked_out_sha, "--", *paths],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        return [f"could not compare the Pusher source closure: {exc}"]
    if diff.returncode == 1:
        return [
            f"Pusher image source or chart changed between qualified source {qualified_sha} and checked-out "
            f"production source {checked_out_sha}; run a new development qualification"
        ]
    if diff.returncode != 0:
        return [f"could not compare the Pusher source closure (git exit {diff.returncode})"]
    return []


def validate(
    evidence: dict[str, Any],
    deployment_receipt: dict[str, Any],
    canary_evidence: dict[str, Any],
    canary_run: dict[str, Any],
    run: dict[str, Any],
    *,
    expected_digest: str,
    expected_repository: str | tuple[str, ...] | list[str],
    expected_workflow_id: int,
    expected_run_id: int,
    expected_canary_workflow_id: int,
    expected_canary_run_id: int,
    expected_canary_source_sha: str = "",
    expected_canary_workflow_sha: str = "",
    expected_qualification_source_sha: str = "",
    canary_deployment_receipt: dict[str, Any] | None = None,
    canary_semantic_evidence: dict[str, Any] | None = None,
    final_deployment_receipt: dict[str, Any] | None = None,
    expected_final_repository: str = "",
    require_canary: bool = True,
    require_final: bool = False,
    checkout_repository: Path = ROOT,
    contract_root: Path | None = None,
    preroll_receipt: dict[str, Any] | None = None,
    forward_config_sha256: str | None = None,
) -> list[str]:
    """Return every missing immutable-promotion proof without exposing secrets."""

    errors: list[str] = []
    # Plan B B3: the development qualification may name the fat ``pusher`` image
    # or its ``backend-pusher`` role image; the receipt must name the same one.
    admitted_repositories = (
        (expected_repository,) if isinstance(expected_repository, str) else tuple(expected_repository)
    )
    expected_fields = {
        "schema_version",
        "qualification_status",
        "environment",
        "image_digest",
        "image_repository",
        "run_id",
        "source_sha",
        "workflow",
        "rendered_chart_sha256",
        "config_sha256",
        "expected_pod_template_sha256",
        "live_pod_template_sha256",
        "deployment_receipt_sha256",
        "contract_sha256",
        "semantic_probe",
    }
    if set(evidence) != expected_fields:
        errors.append("qualification evidence has an unexpected schema")
    if evidence.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"qualification evidence must use schema_version={SCHEMA_VERSION}")
    if evidence.get("qualification_status") != "PASS":
        errors.append("qualification status must be PASS; BLOCKED evidence cannot promote")
    if evidence.get("environment") != "development":
        errors.append("qualification evidence must be from the development environment")
    if evidence.get("workflow") != "gcp_backend_pusher_auto_deploy.yml":
        errors.append("qualification evidence must be emitted by the automatic dev Pusher workflow")

    digest = evidence.get("image_digest")
    if not isinstance(digest, str) or not DIGEST_RE.fullmatch(digest):
        errors.append("qualification evidence must contain an exact sha256 image_digest")
    elif digest != expected_digest:
        errors.append("requested production digest does not match development qualification evidence")
    if not DIGEST_RE.fullmatch(expected_digest):
        errors.append("requested production digest must be an exact sha256 digest")

    qualified_repository = evidence.get("image_repository")
    if qualified_repository not in admitted_repositories:
        errors.append("qualification evidence repository is not an admitted development Pusher registry")
    if evidence.get("run_id") != expected_run_id:
        errors.append("qualification evidence run_id does not match the selected workflow run")

    source_sha = evidence.get("source_sha")
    if not isinstance(source_sha, str) or not SHA_RE.fullmatch(source_sha):
        errors.append("qualification evidence must contain a full lowercase source SHA")
    if expected_qualification_source_sha:
        if not SHA_RE.fullmatch(expected_qualification_source_sha) or expected_qualification_source_sha == "0" * 40:
            errors.append("explicit qualification source must be a full nonzero lowercase SHA")
        if source_sha != expected_qualification_source_sha:
            errors.append("explicit release source does not match the development qualification source")
    if run.get("id") != expected_run_id:
        errors.append("selected workflow API result does not match the requested run id")
    if run.get("workflow_id") != expected_workflow_id:
        errors.append("selected workflow run is not the automatic dev Pusher workflow")
    if run.get("event") != "push" or run.get("head_branch") != "main":
        errors.append("selected workflow run must be a main push qualification")
    if run.get("status") != "completed" or run.get("conclusion") != "success":
        errors.append("selected workflow run did not complete successfully")
    if isinstance(source_sha, str) and run.get("head_sha") != source_sha:
        errors.append("qualification evidence source SHA does not match the successful workflow run")
    receipt_sha256 = canonical_sha256(deployment_receipt)
    if evidence.get("deployment_receipt_sha256") != receipt_sha256:
        errors.append("qualification evidence does not bind the exact deployment receipt")
    if deployment_receipt.get("schema_version") != RECEIPT_SCHEMA_VERSION:
        errors.append(f"deployment receipt must use schema_version={RECEIPT_SCHEMA_VERSION}")
    if set(deployment_receipt) not in (
        DEPLOYMENT_RECEIPT_FIELDS,
        DEPLOYMENT_RECEIPT_FIELDS | set(CONFIG_PROJECTION_FIELDS),
    ):
        errors.append("deployment receipt has an unexpected schema")
    elif set(deployment_receipt) == DEPLOYMENT_RECEIPT_FIELDS | set(CONFIG_PROJECTION_FIELDS):
        _, projection_errors = _receipt_projection(deployment_receipt, "deployment receipt")
        errors.extend(projection_errors)
    if deployment_receipt.get("environment") != "development":
        errors.append("deployment receipt must describe development")
    receipt_image = deployment_receipt.get("image") if isinstance(deployment_receipt.get("image"), dict) else {}
    if receipt_image != {"repository": qualified_repository, "digest": expected_digest}:
        errors.append("deployment receipt image does not match the exact qualified candidate")
    if deployment_receipt.get("source_sha") != source_sha or deployment_receipt.get("run_id") != expected_run_id:
        errors.append("deployment receipt source or run does not match qualification evidence")
    for field in ("rendered_chart_sha256", "config_sha256"):
        value = evidence.get(field)
        if not isinstance(value, str) or not DIGEST_RE.fullmatch(value):
            errors.append(f"qualification evidence must contain an exact {field}")
        elif deployment_receipt.get(field) != value:
            errors.append(f"qualification evidence {field} contradicts the live deployment receipt")
    expected_template_sha = evidence.get("expected_pod_template_sha256")
    live_template_sha = evidence.get("live_pod_template_sha256")
    if (
        not isinstance(expected_template_sha, str)
        or not DIGEST_RE.fullmatch(expected_template_sha)
        or live_template_sha != expected_template_sha
        or deployment_receipt.get("expected_pod_template_sha256") != expected_template_sha
        or deployment_receipt.get("live_pod_template_sha256") != live_template_sha
    ):
        errors.append("qualification evidence does not prove expected and live Pusher PodTemplate semantic equality")
    live_identity = deployment_receipt.get("live_identity")
    if not isinstance(live_identity, dict):
        errors.append("deployment receipt does not prove a fully ready live candidate identity")
    else:
        replicas = live_identity.get("replicas")
        pods = live_identity.get("pods")
        if (
            not isinstance(replicas, int)
            or isinstance(replicas, bool)
            or replicas < 1
            or live_identity.get("ready_replicas") != replicas
            or live_identity.get("observed_generation") != live_identity.get("generation")
            or live_identity.get("namespace") != "dev-omi-backend"
            or live_identity.get("deployment_name") != "dev-omi-pusher"
            or not isinstance(live_identity.get("deployment_uid"), str)
            or not live_identity["deployment_uid"]
            or not isinstance(pods, list)
            or len(pods) != replicas
            or any(
                not isinstance(pod, dict)
                or set(pod) != {"name", "uid", "image_id"}
                or not isinstance(pod.get("name"), str)
                or not pod["name"]
                or not isinstance(pod.get("uid"), str)
                or not pod["uid"]
                or not isinstance(pod.get("image_id"), str)
                or not pod["image_id"].endswith(f"@{expected_digest}")
                for pod in pods
            )
        ):
            errors.append("deployment receipt does not prove a fully ready live candidate identity")
    historical_root = contract_root or ROOT
    historical_manifest = historical_root / "backend/deploy/runtime_env.yaml"
    if evidence.get("contract_sha256") != contract_fingerprint(historical_manifest, root=historical_root):
        errors.append(
            "qualification evidence contract does not match the current promotion contract; "
            "a promotion script, workflow, or the Pusher runtime env changed since the dev qualification, "
            "so select a dev qualification run from the current main"
        )
    errors.extend(
        _validate_semantic_probe(
            evidence.get("semantic_probe"),
            source_sha=source_sha,
            digest=digest,
            deployment_receipt_sha256=receipt_sha256,
        )
    )
    if (require_canary or require_final) and (
        not isinstance(expected_canary_source_sha, str) or not SHA_RE.fullmatch(expected_canary_source_sha)
    ):
        errors.append("expected canary source must be a full lowercase SHA naming the checked-out production source")
    if require_canary:
        errors.extend(
            _validate_canary(
                canary_evidence,
                canary_semantic_evidence or {},
                canary_run,
                canary_deployment_receipt or {},
                source_sha=expected_canary_source_sha,
                digest=digest,
                qualification_deployment_receipt_sha256=receipt_sha256,
                expected_canary_workflow_id=expected_canary_workflow_id,
                expected_canary_run_id=expected_canary_run_id,
                expected_canary_workflow_sha=expected_canary_workflow_sha,
            )
        )
    if require_final:
        errors.extend(
            _validate_final_deployment(
                final_deployment_receipt,
                canary_deployment_receipt or {},
                source_sha=expected_canary_source_sha,
                digest=digest,
                repository=expected_final_repository,
                run_id=expected_canary_run_id,
                preroll_receipt=preroll_receipt,
                forward_config_sha256=forward_config_sha256,
            )
        )
    if (
        (require_canary or require_final)
        and isinstance(source_sha, str)
        and SHA_RE.fullmatch(source_sha)
        and isinstance(expected_canary_source_sha, str)
        and SHA_RE.fullmatch(expected_canary_source_sha)
        and source_sha != expected_canary_source_sha
    ):
        errors.extend(
            _verify_qualified_source_closure(
                source_sha,
                expected_canary_source_sha,
                checkout_repository,
                image_repository=evidence.get("image_repository"),
            )
        )
    return errors


class SourceAdmissionError(ValueError):
    """Source cannot run under the selected deployment controls."""


def _git(repository: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(repository), *arguments], capture_output=True, text=True, check=False)


def _runtime_policy(repository: Path, sha: str) -> dict:
    manifest = _git(repository, "show", f"{sha}:backend/deploy/runtime_env.yaml")
    if manifest.returncode:
        raise SourceAdmissionError("could not read the Pusher runtime policy at the selected commit")
    with tempfile.TemporaryDirectory(prefix="pusher-runtime-policy-") as directory:
        path = Path(directory) / "runtime_env.yaml"
        path.write_text(manifest.stdout, encoding="utf-8")
        try:
            return pusher_runtime_env_projection(path)
        except (ValueError, TypeError, KeyError, AttributeError, yaml.YAMLError) as exc:
            raise SourceAdmissionError("could not validate the Pusher runtime policy") from exc


def admit_source(repository: Path, *, release_sha: str, workflow_sha: str) -> str:
    """Return the runtime SHA; blank preserves the immutable main dispatch source."""
    source_sha = release_sha or workflow_sha
    for label, sha in (("workflow", workflow_sha), ("release", source_sha)):
        if not SHA_RE.fullmatch(sha) or sha == "0" * 40:
            raise SourceAdmissionError(f"{label} SHA must be a full nonzero lowercase commit SHA")
        if _git(repository, "cat-file", "-t", sha).stdout.strip() != "commit":
            raise SourceAdmissionError(f"{label} SHA is not a known commit")
    head = _git(repository, "rev-parse", "HEAD")
    if head.returncode or head.stdout.strip() != workflow_sha:
        raise SourceAdmissionError("source admission must run from the immutable workflow-control checkout")
    for older, newer in ((workflow_sha, "origin/main"), (source_sha, workflow_sha)):
        if _git(repository, "merge-base", "--is-ancestor", older, newer).returncode:
            raise SourceAdmissionError("release and workflow source must be merged ancestors of fresh origin/main")
    for older, newer in ((source_sha, workflow_sha), (workflow_sha, "origin/main")):
        compared = _git(repository, "diff", "--quiet", older, newer, "--", *CONTROL_PATHS)
        if compared.returncode:
            raise SourceAdmissionError(
                "Pusher deployment controls changed or could not be compared; select a fresh source and qualification"
            )
    main_sha = _git(repository, "rev-parse", "origin/main").stdout.strip()
    policies = {sha: _runtime_policy(repository, sha) for sha in {source_sha, workflow_sha, main_sha}}
    if policies[source_sha] != policies[workflow_sha] or policies[workflow_sha] != policies[main_sha]:
        raise SourceAdmissionError("Pusher runtime policy changed; select a fresh source and qualification")
    return source_sha


ROLLBACK_PACKET_FIELDS = {
    "schema",
    "forward_run_id",
    "forward_repository",
    "forward_source_sha",
    "forward_digest",
    "forward_deployment_uid",
    "prior_source_sha",
    "prior_qualification_run_id",
    "prior_digest",
    "prior_deployment_uid",
    "prior_generation",
    "prior_template_sha256",
    "prior_live_config_sha256",
    "prior_policy_sha256",
    "traffic_distribution",
}
ROLLBACK_POLICY_EXPECTED = {
    "AUDIO_CANONICAL_REGIONAL_WAL_PERCENT": "1",
    "AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED": "true",
    "BUCKET_AUDIO_CANONICAL_REGIONAL": "omi-audio-canonical-uc1",
    "BUCKET_AUDIO_DERIVED": "omi-audio-derived-uc1",
}
ROLLBACK_RAW_LIVE_PERCENT_KEY = "AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT"
PUSHER_WORKFLOW_PATH = ".github/workflows/gcp_backend_pusher.yml"
PREROLL_RECEIPT_BASE_FIELDS = {
    "schema",
    "run_id",
    "run_attempt",
    "workflow_path",
    "event",
    "head_branch",
    "head_repository",
    "workflow_sha",
    "forward_source_sha",
    "forward_digest",
    "forward_repository",
    "prior_image_digest",
    "prior_config_sha256",
    "prior_deployment_uid",
    "prior_generation",
    "prior_template_sha256",
}
PREROLL_RECEIPT_FIELDS = PREROLL_RECEIPT_BASE_FIELDS | set(PREROLL_CONFIG_PROJECTION_FIELDS)
FORWARD_MUTATION_STEPS = (
    "Admit checked-out production source and image identity",
    "Select development-qualified Pusher digest for production",
    "Deploy Pusher to GKE cluster using Helm",
    "Record exact live production Pusher deployment receipt",
)


def config_map_fingerprint(config_map: dict[str, Any]) -> str:
    data = config_map.get("data") if isinstance(config_map.get("data"), dict) else {}
    binary = config_map.get("binaryData") if isinstance(config_map.get("binaryData"), dict) else {}
    return canonical_sha256({"data": data, "binaryData": binary})


def workflow_rendered_config_map_keys(
    manifest_path: Path = RUNTIME_ENV_MANIFEST, environment: str = "prod"
) -> tuple[str, ...]:
    """Keys the deployment workflow renders into the shared backend ConfigMap.

    The workflow applies a rendered ConfigMap through kubectl apply, which keeps
    any out-of-band keys already on the live map. Verifiers compare those rendered
    keys against the canary and require every other key to stay unchanged before
    and after the transition.
    """
    if environment not in RUNTIME_ENV_ENVIRONMENTS:
        raise ValueError(f"unsupported runtime environment {environment!r}")
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    try:
        manifest = yaml.load(manifest_path.read_text(encoding="utf-8"), Loader=loader)  # noqa: S506 - safe loader
    except OSError as exc:
        raise ValueError(f"could not read the runtime env manifest: {exc}") from exc
    environments = manifest.get("environments") if isinstance(manifest, dict) else None
    environment_config = environments.get(environment) if isinstance(environments, dict) else None
    gke = environment_config.get("gke") if isinstance(environment_config, dict) else None
    config_map = gke.get("config_map") if isinstance(gke, dict) else None
    entries = config_map.get("entries") if isinstance(config_map, dict) else None
    if not isinstance(entries, dict) or not entries:
        return ()
    return tuple(sorted(str(key) for key in entries))


def config_map_projection_fingerprints(config_map: dict[str, Any], *, rendered_keys: tuple[str, ...]) -> dict[str, str]:
    """Digest the whole ConfigMap and its workflow-rendered and preserved key sets."""
    if not isinstance(config_map, dict):
        raise ValueError("ConfigMap JSON must be an object")
    data = config_map.get("data") if isinstance(config_map.get("data"), dict) else {}
    binary = config_map.get("binaryData") if isinstance(config_map.get("binaryData"), dict) else {}
    rendered = set(rendered_keys)

    def fingerprint(data_items: dict[str, Any], binary_items: dict[str, Any]) -> str:
        return canonical_sha256({"data": data_items, "binaryData": binary_items})

    return {
        "config_sha256": fingerprint(data, binary),
        "rendered_config_sha256": fingerprint(
            {key: value for key, value in data.items() if key in rendered},
            {key: value for key, value in binary.items() if key in rendered},
        ),
        "preserved_config_sha256": fingerprint(
            {key: value for key, value in data.items() if key not in rendered},
            {key: value for key, value in binary.items() if key not in rendered},
        ),
    }


def workflow_rendered_config_map_keys_for_manifests(
    manifest_paths: tuple[Path, ...] | list[Path], environment: str = "prod"
) -> tuple[str, ...]:
    keys: set[str] = set()
    for path in manifest_paths:
        keys.update(workflow_rendered_config_map_keys(path, environment))
    return tuple(sorted(keys))


def workflow_config_map_projection_fingerprints(
    config_map: dict[str, Any],
    *,
    environment: str = "prod",
    manifest_path: Path | None = None,
    manifest_paths: tuple[Path, ...] | list[Path] | None = None,
) -> dict[str, str]:
    paths = list(manifest_paths) if manifest_paths else [manifest_path or (ROOT / "backend/deploy/runtime_env.yaml")]
    return config_map_projection_fingerprints(
        config_map, rendered_keys=workflow_rendered_config_map_keys_for_manifests(paths, environment)
    )


def last_applied_config_map_keys(config_map: Any) -> tuple[str, ...]:
    """Keys the previous kubectl apply managed, from the ConfigMap's last-applied annotation."""
    if not isinstance(config_map, dict):
        return ()
    metadata = config_map.get("metadata") if isinstance(config_map.get("metadata"), dict) else {}
    annotations = metadata.get("annotations") if isinstance(metadata.get("annotations"), dict) else {}
    raw = annotations.get("kubectl.kubernetes.io/last-applied-configuration")
    if not isinstance(raw, str) or not raw.strip():
        return ()
    try:
        document = json.loads(raw)
    except (TypeError, ValueError):
        return ()
    if not isinstance(document, dict):
        return ()
    keys: set[str] = set()
    for field in ("data", "binaryData"):
        values = document.get(field)
        if isinstance(values, dict):
            keys.update(str(key) for key in values)
    return tuple(sorted(keys))


def _receipt_projection(holder: Any, label: str) -> tuple[dict[str, str] | None, list[str]]:
    if not isinstance(holder, dict):
        return None, []
    present = [field for field in CONFIG_PROJECTION_FIELDS if field in holder]
    if not present:
        return None, []
    if len(present) != len(CONFIG_PROJECTION_FIELDS):
        return None, [f"{label} ConfigMap projection is incomplete"]
    errors: list[str] = []
    for field in CONFIG_PROJECTION_FIELDS:
        if not DIGEST_RE.fullmatch(str(holder.get(field) or "")):
            errors.append(f"{label} {field} is not an exact sha256 digest")
    if errors:
        return None, errors
    return {field: str(holder[field]) for field in CONFIG_PROJECTION_FIELDS}, []


def _preroll_projection(holder: Any) -> tuple[dict[str, str] | None, list[str]]:
    if not isinstance(holder, dict):
        return None, []
    present = [field for field in PREROLL_CONFIG_PROJECTION_FIELDS if field in holder]
    if not present:
        return None, []
    if len(present) != len(PREROLL_CONFIG_PROJECTION_FIELDS):
        return None, ["pre-roll receipt ConfigMap projection is incomplete"]
    errors: list[str] = []
    for field in PREROLL_CONFIG_PROJECTION_FIELDS:
        if not DIGEST_RE.fullmatch(str(holder.get(field) or "")):
            errors.append(f"pre-roll receipt {field} is not an exact sha256 digest")
    if errors:
        return None, errors
    return {field: str(holder[field]) for field in PREROLL_CONFIG_PROJECTION_FIELDS}, []


def deployment_template_sha256(deployment: dict[str, Any]) -> str:
    template = ((deployment.get("spec") or {}).get("template")) if isinstance(deployment, dict) else None
    if not isinstance(template, dict):
        raise ValueError("Deployment has no spec.template")
    return canonical_sha256(template)


def rollback_policy_errors(manifest_path: Path) -> list[str]:
    """The recorded pre-roll Pusher policy must declare raw-live, WAL, both buckets and its enable switch."""
    try:
        projection = pusher_runtime_env_projection(manifest_path)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, yaml.YAMLError) as exc:
        return [f"could not read the pre-roll Pusher runtime policy: {exc}"]
    pusher_env = ((projection.get("prod") or {}).get("pusher") or {}).get("env") or {}
    errors = []
    for key, expected in ROLLBACK_POLICY_EXPECTED.items():
        entry = pusher_env.get(key)
        value = entry.get("value") if isinstance(entry, dict) else None
        if value != expected:
            errors.append(f"pre-roll Pusher policy {key} must be {expected!r}, got {value!r}")
    entry = pusher_env.get(ROLLBACK_RAW_LIVE_PERCENT_KEY)
    value = entry.get("value") if isinstance(entry, dict) else None
    if not isinstance(value, str) or not value.isdigit() or not 0 <= int(value) <= 100:
        errors.append(
            f"pre-roll Pusher policy {ROLLBACK_RAW_LIVE_PERCENT_KEY} must declare a percentage 0-100, got {value!r}"
        )
    return errors


def _rollback_policy_sha256(repository: Path, sha: str) -> str:
    shown = _git(repository, "show", f"{sha}:backend/deploy/runtime_env.yaml")
    if shown.returncode:
        raise SourceAdmissionError("could not read the pre-roll Pusher runtime policy")
    with tempfile.TemporaryDirectory(prefix="pusher-rollback-policy-") as directory:
        path = Path(directory) / "runtime_env.yaml"
        path.write_text(shown.stdout, encoding="utf-8")
        errors = rollback_policy_errors(path)
        if errors:
            raise SourceAdmissionError("; ".join(errors))
        return canonical_sha256(pusher_runtime_env_projection(path))


def _validate_rollback_packet(packet: Any, expected_digest: str, expected_qualification_run_id: int) -> None:
    if not isinstance(packet, dict) or set(packet) != ROLLBACK_PACKET_FIELDS:
        raise SourceAdmissionError("rollback packet has an unexpected schema")
    for key in ("forward_source_sha", "prior_source_sha"):
        if not SHA_RE.fullmatch(str(packet.get(key) or "")):
            raise SourceAdmissionError(f"rollback packet {key} must be a full commit SHA")
    if packet["forward_source_sha"] == packet["prior_source_sha"]:
        raise SourceAdmissionError("rollback packet forward and prior sources must differ")
    for key in ("forward_digest", "prior_digest"):
        if not DIGEST_RE.fullmatch(str(packet.get(key) or "")):
            raise SourceAdmissionError(f"rollback packet {key} must be an exact sha256 digest")
    if packet["forward_digest"] == packet["prior_digest"]:
        raise SourceAdmissionError("rollback packet forward and prior digests must differ")
    if packet["prior_digest"] != expected_digest:
        raise SourceAdmissionError("rollback packet prior digest does not match the dispatched digest")
    if (
        type(packet["prior_qualification_run_id"]) is not int
        or packet["prior_qualification_run_id"] != expected_qualification_run_id
    ):
        raise SourceAdmissionError("rollback packet qualification run does not match the dispatched qualification run")
    if type(packet.get("forward_run_id")) is not int or packet["forward_run_id"] <= 0:
        raise SourceAdmissionError("rollback packet forward_run_id must be a positive run id")
    if not isinstance(packet.get("forward_repository"), str) or not IMAGE_RE.fullmatch(
        f"{packet['forward_repository']}@{packet['forward_digest']}"
    ):
        raise SourceAdmissionError("rollback packet forward_repository is malformed")
    for key in ("forward_deployment_uid", "prior_deployment_uid"):
        if not isinstance(packet.get(key), str) or not packet[key]:
            raise SourceAdmissionError(f"rollback packet {key} is missing")
    if packet["forward_deployment_uid"] != packet["prior_deployment_uid"]:
        raise SourceAdmissionError("rollback packet prior UID must equal the forward Deployment UID")
    if type(packet.get("prior_generation")) is not int or packet["prior_generation"] <= 0:
        raise SourceAdmissionError("rollback packet prior_generation must be a positive integer")
    for key in ("prior_template_sha256", "prior_live_config_sha256", "prior_policy_sha256"):
        if not DIGEST_RE.fullmatch(str(packet.get(key) or "")):
            raise SourceAdmissionError(f"rollback packet {key} must be an exact sha256 digest")
    if packet["schema"] != 1 or packet["traffic_distribution"] != "":
        raise SourceAdmissionError("rollback packet must restore an empty Service trafficDistribution (no PreferClose)")


def admit_rollback(
    repository: Path,
    *,
    release_sha: str,
    workflow_sha: str,
    packet: Any,
    expected_digest: str,
    expected_qualification_run_id: int,
) -> str:
    """Admit the recorded pre-roll source separately from independently pinned current controls."""
    _validate_rollback_packet(packet, expected_digest, expected_qualification_run_id)
    for label, sha in (("workflow", workflow_sha), ("release", release_sha)):
        if not SHA_RE.fullmatch(sha) or sha == "0" * 40:
            raise SourceAdmissionError(f"{label} SHA must be a full nonzero lowercase commit SHA")
        if _git(repository, "cat-file", "-t", sha).stdout.strip() != "commit":
            raise SourceAdmissionError(f"{label} SHA is not a known commit")
    head = _git(repository, "rev-parse", "HEAD")
    if head.returncode or head.stdout.strip() != workflow_sha:
        raise SourceAdmissionError("rollback admission must run from the immutable workflow-control checkout")
    for older, newer in ((workflow_sha, "origin/main"), (release_sha, "origin/main")):
        if _git(repository, "merge-base", "--is-ancestor", older, newer).returncode:
            raise SourceAdmissionError("rollback and control sources must be merged ancestors of fresh origin/main")
    if packet["prior_source_sha"] != release_sha:
        raise SourceAdmissionError("rollback packet prior source does not match the admitted release source")
    compared = _git(repository, "diff", "--quiet", workflow_sha, "origin/main", "--", *CONTROL_PATHS)
    if compared.returncode:
        raise SourceAdmissionError("Pusher deployment controls are not current with origin/main")
    main_sha = _git(repository, "rev-parse", "origin/main").stdout.strip()
    if _runtime_policy(repository, workflow_sha) != _runtime_policy(repository, main_sha):
        raise SourceAdmissionError("Pusher runtime policy is not current with origin/main")
    policy_sha = _rollback_policy_sha256(repository, release_sha)
    if packet["prior_policy_sha256"] != policy_sha:
        raise SourceAdmissionError("rollback packet prior_policy_sha256 does not match the pre-roll source policy")
    return release_sha


def _steps_by_name(jobs_json: Any) -> dict[str, str]:
    if not isinstance(jobs_json, dict) or not isinstance(jobs_json.get("jobs"), list):
        raise ValueError("forward jobs JSON has no jobs list")
    deploy = next((job for job in jobs_json["jobs"] if isinstance(job, dict) and job.get("name") == "deploy"), None)
    if not isinstance(deploy, dict):
        raise ValueError("forward run has no deploy job")
    return {
        str(step.get("name")): str(step.get("conclusion"))
        for step in (deploy.get("steps") or [])
        if isinstance(step, dict)
    }


def build_preroll_receipt(
    deployment: Any,
    configmap: Any,
    *,
    run_id: int,
    run_attempt: int,
    workflow_sha: str,
    forward_source_sha: str,
    forward_digest: str,
    forward_repository: str,
    manifest_path: Path = RUNTIME_ENV_MANIFEST,
) -> dict[str, Any]:
    """Capture only non-sensitive digests and identity from the live pre-roll Deployment and ConfigMap."""
    if not isinstance(deployment, dict) or not isinstance(configmap, dict):
        raise SourceAdmissionError("pre-roll live Deployment or ConfigMap is missing")
    meta = deployment.get("metadata") if isinstance(deployment.get("metadata"), dict) else {}
    uid, generation = meta.get("uid"), meta.get("generation")
    if not isinstance(uid, str) or not uid or type(generation) is not int or generation <= 0:
        raise SourceAdmissionError("pre-roll Deployment identity is incomplete")
    containers = (((deployment.get("spec") or {}).get("template") or {}).get("spec") or {}).get("containers") or []
    pusher = next((item for item in containers if isinstance(item, dict) and item.get("name") == "pusher"), None)
    image = str((pusher or {}).get("image") or "")
    prior_digest = image.partition("@")[2]
    if not DIGEST_RE.fullmatch(prior_digest):
        raise SourceAdmissionError("pre-roll Deployment image digest is missing")
    if (configmap.get("metadata") or {}).get("name") != "prod-omi-backend-config":
        raise SourceAdmissionError("pre-roll shared ConfigMap identity is not prod-omi-backend-config")
    if not isinstance(configmap.get("data"), dict):
        raise SourceAdmissionError("pre-roll shared ConfigMap data is missing")
    try:
        target_keys = workflow_rendered_config_map_keys(manifest_path, "prod")
        # Keys managed by the previous apply are not preserved out-of-band state even
        # when the target manifest adds or removes them. The last-applied annotation
        # records that prior rendered key set; union it with the target manifest.
        rendered_keys = tuple(sorted(set(target_keys) | set(last_applied_config_map_keys(configmap))))
        fingerprints = config_map_projection_fingerprints(configmap, rendered_keys=rendered_keys)
    except (OSError, ValueError) as exc:
        raise SourceAdmissionError(f"could not compute pre-roll ConfigMap projections: {exc}") from exc
    receipt = {
        "schema": 1,
        "run_id": run_id,
        "run_attempt": run_attempt,
        "workflow_path": PUSHER_WORKFLOW_PATH,
        "event": "workflow_dispatch",
        "head_branch": "main",
        "head_repository": "BasedHardware/omi",
        "workflow_sha": workflow_sha,
        "forward_source_sha": forward_source_sha,
        "forward_digest": forward_digest,
        "forward_repository": forward_repository,
        "prior_image_digest": prior_digest,
        "prior_config_sha256": fingerprints["config_sha256"],
        "prior_rendered_config_sha256": fingerprints["rendered_config_sha256"],
        "prior_preserved_config_sha256": fingerprints["preserved_config_sha256"],
        "prior_deployment_uid": uid,
        "prior_generation": generation,
        "prior_template_sha256": deployment_template_sha256(deployment),
    }
    for key in ("workflow_sha", "forward_source_sha"):
        if not SHA_RE.fullmatch(receipt[key]):
            raise SourceAdmissionError(f"pre-roll receipt {key} must be a full commit SHA")
    for key in (
        "forward_digest",
        "prior_image_digest",
        "prior_config_sha256",
        "prior_rendered_config_sha256",
        "prior_preserved_config_sha256",
        "prior_template_sha256",
    ):
        if not DIGEST_RE.fullmatch(receipt[key]):
            raise SourceAdmissionError(f"pre-roll receipt {key} must be an exact sha256 digest")
    if type(run_id) is not int or run_id <= 0 or run_attempt != 1:
        raise SourceAdmissionError("pre-roll receipt binds a signed run id and first attempt only")
    if not IMAGE_RE.fullmatch(f"{forward_repository}@{forward_digest}"):
        raise SourceAdmissionError("pre-roll receipt forward repository/digest is malformed")
    return receipt


def verify_preroll_receipt(packet: Any, run_json: Any, receipt: Any) -> list[str]:
    """Authenticate the actual pre-roll ConfigMap/deployment identity against the planned rollback baseline."""
    errors: list[str] = []
    try:
        if not isinstance(receipt, dict) or set(receipt) not in (
            PREROLL_RECEIPT_BASE_FIELDS,
            PREROLL_RECEIPT_FIELDS,
        ):
            return ["pre-roll digest-only receipt is missing or has unexpected fields"]
        if set(receipt) == PREROLL_RECEIPT_FIELDS:
            _, projection_errors = _preroll_projection(receipt)
            errors.extend(projection_errors)
        for key, expected in (
            ("schema", 1),
            ("run_id", packet["forward_run_id"]),
            ("run_attempt", 1),
            ("workflow_path", PUSHER_WORKFLOW_PATH),
            ("event", "workflow_dispatch"),
            ("head_branch", "main"),
            ("head_repository", "BasedHardware/omi"),
            ("workflow_sha", run_json.get("head_sha")),
            ("forward_source_sha", packet["forward_source_sha"]),
            ("forward_digest", packet["forward_digest"]),
            ("forward_repository", packet["forward_repository"]),
            ("prior_image_digest", packet["prior_digest"]),
            ("prior_config_sha256", packet["prior_live_config_sha256"]),
            ("prior_deployment_uid", packet["prior_deployment_uid"]),
            ("prior_generation", packet["prior_generation"]),
            ("prior_template_sha256", packet["prior_template_sha256"]),
        ):
            if receipt.get(key) != expected:
                errors.append(f"pre-roll receipt {key} does not match the authenticated forward transition")
        if receipt.get("prior_deployment_uid") != packet["forward_deployment_uid"]:
            errors.append("pre-roll receipt prior Deployment UID does not equal the forward UID")
        for key in ("prior_config_sha256", "prior_template_sha256", "prior_image_digest"):
            if not DIGEST_RE.fullmatch(str(receipt.get(key) or "")):
                errors.append(f"pre-roll receipt {key} is not an exact sha256 digest")
        for key in ("workflow_sha", "forward_source_sha"):
            if not SHA_RE.fullmatch(str(receipt.get(key) or "")):
                errors.append(f"pre-roll receipt {key} is not a full commit SHA")
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        errors.append(f"could not verify pre-roll receipt: {exc}")
    return errors


def _write_preroll_receipt_main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment-json", type=Path, required=True)
    parser.add_argument("--configmap-json", type=Path, required=True)
    parser.add_argument("--service-json", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--run-id", type=int, required=True)
    parser.add_argument("--run-attempt", type=int, required=True)
    parser.add_argument("--workflow-sha", required=True)
    parser.add_argument("--forward-source-sha", required=True)
    parser.add_argument("--forward-digest", required=True)
    parser.add_argument("--forward-repository", required=True)
    parser.add_argument("--manifest", type=Path, default=RUNTIME_ENV_MANIFEST)
    args = parser.parse_args(arguments)
    try:
        service = load_json(args.service_json)
        if not isinstance(service, dict) or (service.get("metadata") or {}).get("name") != "prod-omi-pusher":
            raise SourceAdmissionError("pre-roll live Service identity is missing")
        receipt = build_preroll_receipt(
            load_json(args.deployment_json),
            load_json(args.configmap_json),
            run_id=args.run_id,
            run_attempt=args.run_attempt,
            workflow_sha=args.workflow_sha,
            forward_source_sha=args.forward_source_sha,
            forward_digest=args.forward_digest,
            forward_repository=args.forward_repository,
            manifest_path=args.manifest,
        )
        args.output.write_text(__import__("json").dumps(receipt, sort_keys=True, separators=(",", ":")))
    except (OSError, EvidenceError, SourceAdmissionError, ValueError) as exc:
        print(f"FAIL: {exc}")
        return 1
    print("OK: wrote digest-only pre-roll receipt.")
    return 0


def verify_forward_artifact(
    packet: Any, run_json: Any, jobs_json: Any, receipt: Any, canary_receipt: Any, preroll_receipt: Any = None
) -> list[str]:
    """Match forward workflow run/jobs, selected production artifact and pre-roll receipt before any execution."""
    errors: list[str] = []
    errors.extend(verify_preroll_receipt(packet, run_json, preroll_receipt))
    try:
        for key, expected in (
            ("path", PUSHER_WORKFLOW_PATH),
            ("event", "workflow_dispatch"),
            ("head_branch", "main"),
            ("run_attempt", 1),
            ("status", "completed"),
        ):
            if run_json.get(key) != expected:
                errors.append(f"forward workflow run {key} does not match {expected}")
        if run_json.get("id") != packet["forward_run_id"]:
            errors.append("forward workflow run id does not match the rollback packet")
        if run_json.get("conclusion") not in {"success", "failure"}:
            errors.append("forward workflow run conclusion is not terminal")
        if (run_json.get("head_repository") or {}).get("full_name") != "BasedHardware/omi":
            errors.append("forward workflow run is not in BasedHardware/omi")
        steps = _steps_by_name(jobs_json)
        for name in FORWARD_MUTATION_STEPS:
            if steps.get(name) != "success":
                errors.append(f"forward deploy step {name!r} did not succeed")
        if receipt is None:
            if steps.get("Upload protected production Pusher canary evidence") != "success":
                errors.append("forward run has neither deployment receipt nor canary evidence upload")
            canary_image = (
                canary_receipt.get("image")
                if isinstance(canary_receipt, dict) and isinstance(canary_receipt.get("image"), dict)
                else {}
            )
            if not (
                isinstance(canary_receipt, dict)
                and canary_receipt.get("schema_version") == 1
                and canary_receipt.get("environment") == "prod"
                and canary_receipt.get("run_id") == packet["forward_run_id"]
                and canary_receipt.get("source_sha") == packet["forward_source_sha"]
                and canary_image.get("repository") == packet["forward_repository"]
                and canary_image.get("digest") == packet["forward_digest"]
            ):
                errors.append(
                    "forward canary deployment receipt is missing, development-only, or does not match run, source, repository and digest"
                )
        else:
            if steps.get("Upload exact live production Pusher deployment receipt") != "success":
                errors.append("forward deployment receipt upload did not succeed")
            if receipt.get("schema_version") != 1 or receipt.get("environment") != "prod":
                errors.append("forward deployment receipt has an unexpected schema or environment")
            if receipt.get("run_id") != packet["forward_run_id"]:
                errors.append("forward deployment receipt run_id does not match the rollback packet")
            if receipt.get("source_sha") != packet["forward_source_sha"]:
                errors.append("forward deployment receipt source does not match the rollback packet")
            image = receipt.get("image") if isinstance(receipt.get("image"), dict) else {}
            if image.get("repository") != packet["forward_repository"]:
                errors.append("forward deployment receipt repository does not match the rollback packet")
            if image.get("digest") != packet["forward_digest"]:
                errors.append("forward deployment receipt digest does not match the rollback packet")
            live_identity = receipt.get("live_identity") if isinstance(receipt.get("live_identity"), dict) else {}
            if live_identity.get("deployment_uid") != packet["forward_deployment_uid"]:
                errors.append("forward deployment receipt UID does not match the rollback packet")
            if receipt.get("live_pod_template_sha256") != receipt.get("expected_pod_template_sha256"):
                errors.append("forward deployment receipt template mismatch")
            if not DIGEST_RE.fullmatch(str(receipt.get("live_pod_template_sha256") or "")):
                errors.append("forward deployment receipt lacks a template sha256")
            if not DIGEST_RE.fullmatch(str(receipt.get("config_sha256") or "")):
                errors.append("forward deployment receipt lacks a ConfigMap sha256")
            _, projection_errors = _receipt_projection(receipt, "forward deployment receipt")
            errors.extend(projection_errors)
        if isinstance(canary_receipt, dict):
            _, canary_projection_errors = _receipt_projection(canary_receipt, "forward canary receipt")
            errors.extend(canary_projection_errors)
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        errors.append(f"could not verify forward artifact evidence: {exc}")
    return errors


def verify_forward_receipt(
    packet: Any,
    run_json: Any,
    jobs_json: Any,
    receipt: Any,
    live_receipt: Any,
    deployment: Any,
    service: Any,
    *,
    forward_config_sha256: str | None = None,
    forward_template_sha256: str | None = None,
    forward_generation: int | None = None,
    canary_receipt: Any = None,
    preroll_receipt: Any = None,
) -> list[str]:
    """Bind rollback to independently verified forward transition evidence and the re-recorded live state."""
    errors: list[str] = []
    errors.extend(verify_forward_artifact(packet, run_json, jobs_json, receipt, canary_receipt, preroll_receipt))
    try:
        reference = receipt if isinstance(receipt, dict) else live_receipt
        canary_config = canary_receipt.get("config_sha256") if isinstance(canary_receipt, dict) else None
        if receipt is None and not DIGEST_RE.fullmatch(str(canary_config or "")):
            errors.append("forward canary receipt lacks an authenticated ConfigMap sha256")
        forward_config = receipt.get("config_sha256") if receipt is not None else canary_config
        forward_template = (
            receipt.get("live_pod_template_sha256")
            if receipt is not None
            else (forward_template_sha256 or live_receipt.get("live_pod_template_sha256"))
        )
        if receipt is not None:
            if receipt.get("schema_version") != 1 or receipt.get("environment") != "prod":
                errors.append("forward deployment receipt has an unexpected schema or environment")
            if receipt.get("run_id") != packet["forward_run_id"]:
                errors.append("forward deployment receipt run_id does not match the rollback packet")
            if receipt.get("source_sha") != packet["forward_source_sha"]:
                errors.append("forward deployment receipt source does not match the rollback packet")
            image = receipt.get("image") if isinstance(receipt.get("image"), dict) else {}
            if image.get("repository") != packet["forward_repository"]:
                errors.append("forward deployment receipt repository does not match the rollback packet")
            if image.get("digest") != packet["forward_digest"]:
                errors.append("forward deployment receipt digest does not match the rollback packet")
            live_identity = receipt.get("live_identity") if isinstance(receipt.get("live_identity"), dict) else {}
            if live_identity.get("deployment_uid") != packet["forward_deployment_uid"]:
                errors.append("forward deployment receipt UID does not match the rollback packet")
            if receipt.get("live_pod_template_sha256") != receipt.get("expected_pod_template_sha256"):
                errors.append("forward deployment receipt template mismatch")
            if not DIGEST_RE.fullmatch(str(receipt.get("live_pod_template_sha256") or "")):
                errors.append("forward deployment receipt lacks a template sha256")
            if not DIGEST_RE.fullmatch(str(receipt.get("config_sha256") or "")):
                errors.append("forward deployment receipt lacks a ConfigMap sha256")
        else:
            identity = live_receipt.get("live_identity") if isinstance(live_receipt.get("live_identity"), dict) else {}
            image = live_receipt.get("image") if isinstance(live_receipt.get("image"), dict) else {}
            if (
                live_receipt.get("schema_version") != 1
                or live_receipt.get("environment") != "prod"
                or live_receipt.get("run_id") != packet["forward_run_id"]
                or live_receipt.get("source_sha") != packet["forward_source_sha"]
                or image.get("repository") != packet["forward_repository"]
                or image.get("digest") != packet["forward_digest"]
                or identity.get("deployment_uid") != packet["forward_deployment_uid"]
                or live_receipt.get("live_pod_template_sha256") != live_receipt.get("expected_pod_template_sha256")
                or not DIGEST_RE.fullmatch(str(live_receipt.get("config_sha256") or ""))
            ):
                errors.append("re-recorded live receipt cannot independently authenticate the forward transition")
        ref_identity = reference.get("live_identity") if isinstance(reference.get("live_identity"), dict) else {}
        live_identity = live_receipt.get("live_identity") if isinstance(live_receipt.get("live_identity"), dict) else {}
        for key in ("deployment_uid", "generation", "namespace", "deployment_name"):
            if live_identity.get(key) != ref_identity.get(key):
                errors.append(f"live Deployment {key} drifted from the forward deployment evidence")
        if live_identity.get("deployment_uid") != packet["forward_deployment_uid"]:
            errors.append("live Deployment UID does not match the rollback packet")
        generation = live_identity.get("generation")
        if type(generation) is not int or generation <= packet["prior_generation"]:
            errors.append("live Deployment generation did not advance past the recorded prior generation")
        if forward_generation is not None:
            if type(forward_generation) is not int or generation != forward_generation:
                errors.append("live Deployment generation drifted from the first authenticated forward generation")
        if forward_template != live_receipt.get("live_pod_template_sha256"):
            errors.append("live Deployment template drifted from the forward deployment evidence")
        meta = deployment.get("metadata") if isinstance(deployment.get("metadata"), dict) else {}
        if meta.get("uid") != packet["forward_deployment_uid"]:
            errors.append("live Deployment JSON UID drifted")
        if meta.get("generation") != generation:
            errors.append("live Deployment JSON generation drifted")
        try:
            if deployment_template_sha256(deployment) == packet["prior_template_sha256"]:
                errors.append("live Deployment template equals the recorded prior template (no forward mutation)")
        except ValueError as exc:
            errors.append(str(exc))
        containers = (((deployment.get("spec") or {}).get("template") or {}).get("spec") or {}).get("containers") or []
        pusher = next((item for item in containers if item.get("name") == "pusher"), None)
        if not isinstance(pusher, dict) or not str(pusher.get("image", "")).endswith("@" + packet["forward_digest"]):
            errors.append("live Deployment image does not match the forward digest")
        if (service.get("spec") or {}).get("trafficDistribution") not in (None, ""):
            errors.append("live Pusher Service trafficDistribution drifted from the recorded empty state")
        config_hash = live_receipt.get("config_sha256")
        forward_evidence = receipt if isinstance(receipt, dict) else canary_receipt
        live_projection, live_projection_errors = _receipt_projection(live_receipt, "live deployment receipt")
        errors.extend(live_projection_errors)
        forward_projection, forward_projection_errors = _receipt_projection(
            forward_evidence, "forward deployment evidence"
        )
        errors.extend(forward_projection_errors)
        preroll_projection, preroll_projection_errors = _preroll_projection(preroll_receipt)
        errors.extend(preroll_projection_errors)
        legacy_forward_receipt = isinstance(receipt, dict) and forward_projection is None
        legacy_forward_evidence = isinstance(forward_evidence, dict) and forward_projection is None
        if live_projection is not None:
            if legacy_forward_receipt:
                # A pre-projection forward deployment receipt records the whole-map digest.
                if config_hash != receipt.get("config_sha256"):
                    errors.append("live ConfigMap drifted from the forward deployment evidence")
            elif legacy_forward_evidence:
                # A pre-projection canary receipt may be either the rendered-only map
                # (ordinary deploy) or a copy of the live whole map (canary-only path).
                legacy_forward_sha = (forward_evidence or {}).get("config_sha256")
                if (
                    config_hash != legacy_forward_sha
                    and live_projection["rendered_config_sha256"] != legacy_forward_sha
                ):
                    errors.append("live ConfigMap drifted from the forward deployment evidence")
            else:
                forward_rendered = (
                    forward_projection.get("rendered_config_sha256")
                    if forward_projection is not None
                    else (forward_evidence or {}).get("config_sha256")
                )
                if not DIGEST_RE.fullmatch(str(forward_rendered or "")):
                    errors.append("forward deployment evidence lacks an exact rendered ConfigMap sha256")
                elif live_projection["rendered_config_sha256"] != forward_rendered:
                    errors.append("live ConfigMap workflow-rendered keys drifted from the forward deployment evidence")
            if preroll_projection is not None:
                if live_projection["preserved_config_sha256"] != preroll_projection["prior_preserved_config_sha256"]:
                    errors.append("live ConfigMap preserved non-rendered keys drifted from the pre-roll state")
            elif legacy_forward_receipt:
                # Whole-map equality with the authenticated forward receipt is already required above.
                pass
            elif (
                isinstance(preroll_receipt, dict)
                and config_hash == preroll_receipt.get("prior_config_sha256")
                and config_hash == packet["prior_live_config_sha256"]
            ):
                # Legacy pre-roll receipt without projection digests: an unchanged whole-map
                # hash proves every key, rendered or preserved, stayed preserved.
                pass
            else:
                errors.append(
                    "pre-roll receipt lacks the preserved ConfigMap digest needed to verify live non-rendered keys"
                )
        else:
            if forward_projection is not None:
                errors.append("live deployment receipt lacks the ConfigMap projection digests")
            if config_hash != forward_config:
                errors.append("live ConfigMap drifted from the forward deployment evidence")
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        errors.append(f"could not verify forward deployment evidence: {exc}")
    return errors


def verify_rollback_restored(
    packet: Any, deployment: Any, service: Any, configmap: Any, *, forward_generation: int, forward_config_sha256: str
) -> list[str]:
    """Verify the automatic restore: prior image, template and explicit env policy restored; shared map unchanged."""
    errors: list[str] = []
    try:
        meta = deployment.get("metadata") if isinstance(deployment.get("metadata"), dict) else {}
        if meta.get("uid") != packet["forward_deployment_uid"]:
            errors.append("restored Deployment UID does not match the recorded prior/forward UID")
        if type(meta.get("generation")) is not int or meta["generation"] <= forward_generation:
            errors.append("restored Deployment generation must be strictly greater than the forward generation")
        if deployment_template_sha256(deployment) != packet["prior_template_sha256"]:
            errors.append("restored Deployment template does not equal the recorded prior template")
        containers = (((deployment.get("spec") or {}).get("template") or {}).get("spec") or {}).get("containers") or []
        pusher = next((item for item in containers if item.get("name") == "pusher"), None)
        if not isinstance(pusher, dict) or not str(pusher.get("image", "")).endswith("@" + packet["prior_digest"]):
            errors.append("restored Deployment image does not match the prior digest")
        env = {item.get("name"): item.get("value") for item in (pusher or {}).get("env", []) if isinstance(item, dict)}
        for key, expected in ROLLBACK_POLICY_EXPECTED.items():
            if env.get(key) != expected:
                errors.append(f"restored explicit env {key} must be {expected!r}, got {env.get(key)!r}")
        # Raw-live follows the recorded pre-roll source's own manifest (SCA-10870); the exact restored
        # template hash above pins its value, so no fixed percentage is required here.
        raw_live = env.get(ROLLBACK_RAW_LIVE_PERCENT_KEY)
        if not isinstance(raw_live, str) or not raw_live.isdigit() or not 0 <= int(raw_live) <= 100:
            errors.append(
                f"restored explicit env {ROLLBACK_RAW_LIVE_PERCENT_KEY} must be a percentage 0-100, got {raw_live!r}"
            )
        if (service.get("spec") or {}).get("trafficDistribution") not in (None, ""):
            errors.append("restored Pusher Service re-added trafficDistribution")
        if not DIGEST_RE.fullmatch(forward_config_sha256):
            errors.append("forward ConfigMap hash is not an exact sha256 digest")
        elif config_map_fingerprint(configmap) != forward_config_sha256:
            errors.append("restored rollout changed the shared ConfigMap hash")
    except (AttributeError, KeyError, StopIteration, TypeError, ValueError) as exc:
        errors.append(f"could not verify restored Pusher state: {exc}")
    return errors


def _verify_rollback_restored_main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rollback-packet", type=Path, required=True)
    parser.add_argument("--deployment-json", type=Path, required=True)
    parser.add_argument("--service-json", type=Path, required=True)
    parser.add_argument("--configmap-json", type=Path, required=True)
    parser.add_argument("--forward-generation", type=int, required=True)
    parser.add_argument("--forward-config-sha256", required=True)
    args = parser.parse_args(arguments)
    try:
        errors = verify_rollback_restored(
            load_json(args.rollback_packet),
            load_json(args.deployment_json),
            load_json(args.service_json),
            load_json(args.configmap_json),
            forward_generation=args.forward_generation,
            forward_config_sha256=args.forward_config_sha256,
        )
    except (OSError, EvidenceError) as exc:
        errors = [str(exc)]
    if errors:
        for failure in errors:
            print(f"FAIL: {failure}")
        return 1
    print("OK: restored Pusher image, template, explicit env policy and shared ConfigMap are exact.")
    return 0


def _verify_forward_artifact_main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rollback-packet", type=Path, required=True)
    parser.add_argument("--forward-run-json", type=Path, required=True)
    parser.add_argument("--forward-jobs-json", type=Path, required=True)
    parser.add_argument("--forward-receipt", type=Path)
    parser.add_argument("--forward-canary-receipt", type=Path)
    parser.add_argument("--forward-preroll-receipt", type=Path)
    args = parser.parse_args(arguments)
    try:
        errors = verify_forward_artifact(
            load_json(args.rollback_packet),
            load_json(args.forward_run_json),
            load_json(args.forward_jobs_json),
            load_json(args.forward_receipt) if args.forward_receipt else None,
            load_json(args.forward_canary_receipt) if args.forward_canary_receipt else None,
            load_json(args.forward_preroll_receipt) if args.forward_preroll_receipt else None,
        )
    except (OSError, EvidenceError) as exc:
        errors = [str(exc)]
    if errors:
        for failure in errors:
            print(f"FAIL: {failure}")
        return 1
    print("OK: forward workflow run, jobs and production artifact match the rollback packet before execution.")
    return 0


def _verify_rollback_evidence_main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rollback-packet", type=Path, required=True)
    parser.add_argument("--forward-run-json", type=Path, required=True)
    parser.add_argument("--forward-jobs-json", type=Path, required=True)
    parser.add_argument("--forward-receipt", type=Path)
    parser.add_argument("--live-receipt", type=Path, required=True)
    parser.add_argument("--deployment-json", type=Path, required=True)
    parser.add_argument("--service-json", type=Path, required=True)
    parser.add_argument("--forward-config-sha256", default="")
    parser.add_argument("--forward-template-sha256", default="")
    parser.add_argument("--forward-generation", type=int)
    parser.add_argument("--forward-canary-receipt", type=Path)
    parser.add_argument("--forward-preroll-receipt", type=Path, required=True)
    args = parser.parse_args(arguments)
    try:
        errors = verify_forward_receipt(
            load_json(args.rollback_packet),
            load_json(args.forward_run_json),
            load_json(args.forward_jobs_json),
            load_json(args.forward_receipt) if args.forward_receipt else None,
            load_json(args.live_receipt),
            load_json(args.deployment_json),
            load_json(args.service_json),
            forward_config_sha256=args.forward_config_sha256 or None,
            forward_template_sha256=args.forward_template_sha256 or None,
            forward_generation=args.forward_generation,
            canary_receipt=(load_json(args.forward_canary_receipt) if args.forward_canary_receipt else None),
            preroll_receipt=load_json(args.forward_preroll_receipt),
        )
    except (OSError, EvidenceError) as exc:
        errors = [str(exc)]
    if errors:
        for failure in errors:
            print(f"FAIL: {failure}")
        return 1
    print("OK: rollback matches the verified forward transition evidence and live state.")
    return 0


def _admit_rollback_main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, default=Path("."))
    parser.add_argument("--release-sha", required=True)
    parser.add_argument("--workflow-sha", required=True)
    parser.add_argument("--rollback-packet", type=Path, required=True)
    parser.add_argument("--expected-digest", required=True)
    parser.add_argument("--expected-qualification-run-id", type=int, required=True)
    args = parser.parse_args(arguments)
    try:
        admit_rollback(
            args.repository,
            release_sha=args.release_sha,
            workflow_sha=args.workflow_sha,
            packet=load_json(args.rollback_packet),
            expected_digest=args.expected_digest,
            expected_qualification_run_id=args.expected_qualification_run_id,
        )
    except (OSError, EvidenceError, SourceAdmissionError) as exc:
        print(f"Pusher rollback admission failed: {exc}", file=sys.stderr)
        return 1
    print(args.release_sha)
    return 0


def _admit_source_main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, default=Path("."))
    parser.add_argument("--release-sha", default="")
    parser.add_argument("--workflow-sha", required=True)
    args = parser.parse_args(arguments)
    try:
        source_sha = admit_source(args.repository, release_sha=args.release_sha, workflow_sha=args.workflow_sha)
    except (OSError, SourceAdmissionError) as exc:
        print(f"Pusher source admission failed: {exc}", file=sys.stderr)
        return 1
    print(source_sha)
    return 0


def main() -> int:
    if sys.argv[1:2] == ["--admit-source"]:
        return _admit_source_main(sys.argv[2:])
    if sys.argv[1:2] == ["--admit-rollback"]:
        return _admit_rollback_main(sys.argv[2:])
    if sys.argv[1:2] == ["--verify-rollback-evidence"]:
        return _verify_rollback_evidence_main(sys.argv[2:])
    if sys.argv[1:2] == ["--verify-forward-artifact"]:
        return _verify_forward_artifact_main(sys.argv[2:])
    if sys.argv[1:2] == ["--write-preroll-receipt"]:
        return _write_preroll_receipt_main(sys.argv[2:])
    if sys.argv[1:2] == ["--verify-rollback-restored"]:
        return _verify_rollback_restored_main(sys.argv[2:])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--deployment-receipt", type=Path, required=True)
    parser.add_argument("--phase", choices=("qualification", "canary", "final"), default="canary")
    parser.add_argument("--canary-evidence", type=Path)
    parser.add_argument("--canary-deployment-receipt", type=Path)
    parser.add_argument("--canary-semantic-evidence", type=Path)
    parser.add_argument("--canary-run-json", type=Path)
    parser.add_argument("--final-deployment-receipt", type=Path)
    parser.add_argument("--preroll-receipt", type=Path)
    parser.add_argument("--forward-config-sha256", default="")
    parser.add_argument("--expected-final-repository", default="")
    parser.add_argument("--run-json", type=Path, required=True)
    parser.add_argument("--expected-digest", required=True)
    parser.add_argument(
        "--expected-repository",
        required=True,
        help="admitted development registries, comma-separated (pusher, backend-pusher)",
    )
    parser.add_argument("--expected-workflow-id", type=int, required=True)
    parser.add_argument("--expected-run-id", type=int, required=True)
    parser.add_argument("--expected-canary-workflow-id", type=int, default=0)
    parser.add_argument("--expected-canary-run-id", type=int, default=0)
    parser.add_argument("--expected-canary-source-sha", default="")
    parser.add_argument(
        "--expected-canary-workflow-sha", default="", help="trusted dispatch GITHUB_SHA, not runtime source"
    )
    parser.add_argument("--expected-qualification-source-sha", default="")
    parser.add_argument("--contract-root", default="")
    args = parser.parse_args()

    try:
        failures = validate(
            load_json(args.evidence),
            load_json(args.deployment_receipt),
            load_json(args.canary_evidence) if args.canary_evidence else {},
            load_json(args.canary_run_json) if args.canary_run_json else {},
            load_json(args.run_json),
            expected_digest=args.expected_digest,
            expected_repository=tuple(item for item in args.expected_repository.split(",") if item),
            expected_workflow_id=args.expected_workflow_id,
            expected_run_id=args.expected_run_id,
            expected_canary_workflow_id=args.expected_canary_workflow_id,
            expected_canary_run_id=args.expected_canary_run_id,
            expected_canary_source_sha=args.expected_canary_source_sha,
            expected_canary_workflow_sha=args.expected_canary_workflow_sha,
            expected_qualification_source_sha=args.expected_qualification_source_sha,
            canary_deployment_receipt=(
                load_json(args.canary_deployment_receipt) if args.canary_deployment_receipt else None
            ),
            canary_semantic_evidence=(
                load_json(args.canary_semantic_evidence) if args.canary_semantic_evidence else None
            ),
            final_deployment_receipt=(
                load_json(args.final_deployment_receipt) if args.final_deployment_receipt else None
            ),
            expected_final_repository=args.expected_final_repository,
            require_canary=args.phase in {"canary", "final"},
            require_final=args.phase == "final",
            contract_root=Path(args.contract_root) if args.contract_root else None,
            preroll_receipt=load_json(args.preroll_receipt) if args.preroll_receipt else None,
            forward_config_sha256=args.forward_config_sha256 or None,
        )
    except EvidenceError as exc:
        failures = [str(exc)]
    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        return 1
    print("OK: selected Pusher candidate has exact deployment, semantic-probe, and attributable-canary evidence.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
