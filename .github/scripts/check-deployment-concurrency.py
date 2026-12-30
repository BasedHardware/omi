#!/usr/bin/env python3
"""Enforce target-scoped serialization for persistent deployment writers.

This is intentionally a narrow, stdlib-only structural policy check. Actionlint
validates workflow syntax, but it cannot prove that separate workflow entry
points which mutate the same remote resource resolve to the same concurrency
group.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = ROOT / "backend"
DEPLOY_BACKEND_STACK_ACTION = ROOT / ".github/actions/deploy-backend-stack/action.yml"
BACKEND_DEPLOY_WORKFLOWS = frozenset({"gcp_backend.yml", "gcp_backend_auto_dev.yml"})
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))
if str(ROOT / ".github" / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / ".github" / "scripts"))

from check_admin_deploy_scope_admission import LOCK_GROUP as ADMIN_LOCK_GROUP  # noqa: E402
from scripts.firestore_workflow_policy import (  # noqa: E402
    has_direct_firestore_mutation,
    reconciliation_invocations,
)
from workflow_composite_contract import (  # noqa: E402
    block_has_active_deploy_backend_stack_uses,
    composite_action_step_lines,
    expand_deploy_job_block_at_active_uses,
    line_has_active_deploy_backend_stack_uses,
)

WORKFLOWS = ROOT / ".github" / "workflows"


@dataclass(frozen=True)
class LockContract:
    group: str


# Group strings are a deployment API: manual and automatic entry points for a
# shared target must keep resolving to the same value. Keep this explicit so a
# new deploy writer cannot silently bypass the audited lock graph.
LOCK_CONTRACTS = {
    "gcp_incluster_guards.yml": LockContract("deploy-incluster-guards-${{ github.event.inputs.environment }}"),
    "desktop_backend_auto_dev.yml": LockContract("desktop-backend-auto-dev"),
    "desktop_backend_prod.yml": LockContract("desktop-backend-prod"),
    "desktop_backend_recover_prod.yml": LockContract("desktop-backend-prod"),
    "gcp_admin.yml": LockContract(ADMIN_LOCK_GROUP),
    "gcp_app.yml": LockContract(
        "deploy-cloud-run-omi-web-app-${{ github.event_name == 'workflow_dispatch' && github.event.inputs.environment || github.ref == 'refs/heads/development' && 'development' || github.ref == 'refs/heads/main' && 'prod' || format('nondeploy-{0}', github.run_id) }}"
    ),
    "gcp_backend.yml": LockContract(
        "${{ github.event.inputs.environment == 'prod' && github.event.inputs.mode == 'build-only' && format('build-backend-prod-{0}', github.event.inputs.release_sha) || github.event.inputs.environment == 'prod' && (github.event.inputs.mode == 'listend-image-only' || github.event.inputs.mode == 'workerd-image-only' || github.event.inputs.mode == 'apid-image-only') && format('build-{0}-prod-{1}', github.event.inputs.mode, github.event.inputs.release_sha) || github.event.inputs.environment == 'prod' && (github.event.inputs.mode == 'apid-install' || github.event.inputs.mode == 'apid-rollback' || github.event.inputs.mode == 'workerd-install' || github.event.inputs.mode == 'workerd-rollback' || github.event.inputs.mode == 'workerd-install-batchshadow' || github.event.inputs.mode == 'workerd-rollback-batchshadow') && 'deploy-gke-apid-workerd-prod' || github.event.inputs.environment == 'prod' && github.event.inputs.break_glass_lock != 'true' && 'deploy-backend-cloud-run-prod' || format('deploy-backend-stack-{0}', github.event.inputs.environment) }}"
    ),
    # Create-only schema reconciliation owns its own domain. See
    # validate_firestore_schema_lock_isolation for why it must not be in the
    # backend-stack group.
    "gcp_firestore_indexes.yml": LockContract(
        "firestore-schema-${{ github.event.inputs.environment }}"
    ),
    "gcp_backend_auto_dev.yml": LockContract("deploy-backend-stack-development"),
    "gcp_cloud_run_metrics_egress.yml": LockContract(
        "deploy-cloud-run-metrics-egress-${{ github.event.inputs.environment || 'prod' }}"
    ),
    "gcp_backend_listen_helm.yml": LockContract(
        "${{ github.event.inputs.environment == 'prod' && github.event.inputs.break_glass_lock != 'true' && 'deploy-gke-backend-prod' || format('deploy-backend-stack-{0}', github.event.inputs.environment || 'development') }}"
    ),
    "gcp_backend_pusher.yml": LockContract(
        "${{ github.event_name == 'workflow_run' && 'deploy-gke-pusher-prod' || github.event.inputs.environment == 'prod' && github.event.inputs.break_glass_lock != 'true' && (github.event.inputs.service || 'pusher') != 'llm-gateway' && (github.event.inputs.pusher_canary_only == 'true' || (github.event.inputs.pusher_image_only || 'disabled') != 'disabled') && 'deploy-gke-pusher-prod' || github.event.inputs.environment == 'prod' && github.event.inputs.break_glass_lock != 'true' && 'deploy-gke-backend-prod' || (github.event.inputs.service || 'pusher') == 'llm-gateway' && format('deploy-backend-stack-{0}', github.event.inputs.environment) || format('deploy-gke-pusher-{0}', github.event.inputs.environment) }}"
    ),
    "gcp_backend_pusher_auto_deploy.yml": LockContract("deploy-gke-pusher-development"),
    "gcp_diarizer.yml": LockContract(
        "${{ github.event.inputs.environment == 'prod' && github.event.inputs.mode == 'publish-only' && format('publish-batch-pipeline-worker-prod-{0}', github.event.inputs.branch) || format('deploy-gke-{0}-{1}', github.event.inputs.service || 'diarizer', github.event.inputs.environment) }}"
    ),
    "gcp_frontend.yml": LockContract(
        "deploy-cloud-run-frontend-${{ github.event_name == 'workflow_dispatch' && github.event.inputs.environment || github.ref == 'refs/heads/development' && 'development' || github.ref == 'refs/heads/main' && 'prod' || format('nondeploy-{0}', github.run_id) }}"
    ),
    "gcp_frame_request_retention_job.yml": LockContract(
        "deploy-frame-request-retention-${{ github.event.inputs.environment }}"
    ),
    "gcp_llm_gateway.yml": LockContract(
        "${{ github.event.inputs.environment == 'prod' && github.event.inputs.break_glass_lock != 'true' && github.event.inputs.skip_backend_secrets == 'true' && 'deploy-gke-llm-gateway-prod' || github.event.inputs.environment == 'prod' && github.event.inputs.break_glass_lock != 'true' && 'deploy-gke-backend-prod' || format('deploy-backend-stack-{0}', github.event.inputs.environment) }}"
    ),
    "gcp_day3_reengagement_email_job.yml": LockContract(
        "deploy-cloud-run-day3-reengagement-email-job-${{ github.event.inputs.environment }}"
    ),
    "gcp_day3_reengagement_email_job_auto_dev.yml": LockContract(
        "deploy-cloud-run-day3-reengagement-email-job-development"
    ),
    "gcp_finops_unit_cost_job.yml": LockContract(
        "${{ inputs.operation == 'margin_scheduler' && 'margin-scheduler-prod' || format('deploy-cloud-run-finops-unit-cost-job-{0}', github.event.inputs.environment) }}"
    ),
    "gcp_models.yml": LockContract("deploy-gke-vad-${{ github.event.inputs.environment }}"),
    "gcp_notifications_job.yml": LockContract(
        "deploy-cloud-run-notifications-job-${{ github.event.inputs.environment }}"
    ),
    "gcp_x_connector_sync_job.yml": LockContract(
        "deploy-cloud-run-x-connector-sync-job-${{ github.event.inputs.environment }}"
    ),
    "gcp_parakeet.yml": LockContract("${{ format('deploy-gke-parakeet-{0}', github.event.inputs.environment) }}"),
    "config_train.yml": LockContract(
        "${{ github.event.inputs.environment == 'prod' && github.event.inputs.break_glass_lock != 'true' && 'deploy-backend-cloud-run-prod' || format('deploy-backend-stack-{0}', github.event.inputs.environment) }}"
    ),
    "gcp_personas.yml": LockContract(
        "deploy-cloud-run-omi-web-${{ github.event_name == 'workflow_dispatch' && github.event.inputs.environment || github.ref == 'refs/heads/development' && 'development' || github.ref == 'refs/heads/main' && 'prod' || format('nondeploy-{0}', github.run_id) }}"
    ),
    "gcp_plugins.yml": LockContract("deploy-cloud-run-plugins-${{ github.event.inputs.environment }}"),
    "sync_ledger_fence_cutover.yml": LockContract(
        "${{ github.event.inputs.environment == 'prod' && github.event.inputs.break_glass_lock != 'true' && 'deploy-backend-cloud-run-prod' || format('deploy-backend-stack-{0}', github.event.inputs.environment) }}"
    ),
}


RUN_SCOPED_EXEMPTIONS: dict[str, str] = {}

READ_ONLY_WORKFLOW_EXEMPTIONS: dict[str, str] = {}

# Firestore index creation and explicitly confirmed field exemption are schema
# migrations, not ordinary deploy work.
# Keep a single auditable writer so backend readiness can stay read-only.
FIRESTORE_SCHEMA_WRITERS = frozenset({"gcp_firestore_indexes.yml"})

# The manual pusher workflow routes its default pusher service and its
# llm-gateway compatibility mode to different lock domains. The default pusher
# development rendering is asserted explicitly rather than trying to evaluate
# the full GitHub expression with a partial string replacement.
DEVELOPMENT_GROUP_OVERRIDES = {
    "gcp_backend_pusher.yml": "deploy-gke-pusher-development",
}


WRITER_MARKERS = (
    "google-github-actions/deploy-cloudrun@",
    "google-github-actions/get-gke-credentials@",
    "gcloud run services update-traffic",
    "gcloud run services update ",
    "gcloud run deploy ",
    "gcloud run jobs deploy ",
    "gcloud run jobs update ",
    "backend/scripts/ops_train.py apply",
    # Pauses queues and prepares/promotes Cloud Run revisions (sync ledger fence cutover).
    "backend/scripts/sync_ledger_fence_cutover.py activate-",
)
PUBLIC_BUILD_DEPLOY_ACTION = "uses: ./.github/actions/deploy-public-build"

PUSHER_CHART_MARKER = "backend/charts/pusher"
PUSHER_CONFIGMAP_PREFLIGHT = (
    "kubectl -n ${{ vars.ENV }}-omi-backend get configmap " "${{ vars.ENV }}-omi-backend-config >/dev/null"
)
PUSHER_REFERENCE_PREFLIGHT = "backend/scripts/verify_pusher_config_references.py"

# The automatic backend deploy is triggered by a completed Release Eligibility
# workflow, not by the source push itself. The source-admission job publishes
# the SHA only after proving it is still current, same-repository main; retain
# that output expression so release-vector gates cannot bypass admission with
# workflow_run or workflow execution context SHAs.
AUTO_DEPLOY_ADMITTED_SHA = '${{ inputs.admitted_sha }}'


class PolicyError(ValueError):
    pass


def parse_top_level_concurrency(text: str) -> dict[str, str] | None:
    """Return scalar fields from a workflow-level concurrency mapping."""

    lines = text.splitlines()
    try:
        start = next(index for index, line in enumerate(lines) if line == "concurrency:")
    except StopIteration:
        return None

    fields: dict[str, str] = {}
    for line in lines[start + 1 :]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" "):
            break
        if not line.startswith("  ") or line.startswith("    ") or ":" not in line:
            continue
        key, value = line.strip().split(":", 1)
        fields[key] = value.strip()
    return fields


def job_block(text: str, job: str) -> list[str] | None:
    """Return one top-level job's YAML lines using its fixed indentation."""

    lines = text.splitlines()
    try:
        start = next(index for index, line in enumerate(lines) if line == f"  {job}:")
    except StopIteration:
        return None

    block: list[str] = []
    for line in lines[start + 1 :]:
        if line and not line.startswith("    "):
            break
        block.append(line)
    return block


def uses_deploy_backend_stack(block: list[str] | None) -> bool:
    if block is None:
        return False
    return block_has_active_deploy_backend_stack_uses(block)


def backend_deploy_contract_text(name: str, workflow_text: str) -> str:
    deploy = job_block(workflow_text, "deploy")
    base = "\n".join(deploy or [])
    if name in BACKEND_DEPLOY_WORKFLOWS and uses_deploy_backend_stack(deploy):
        action_text = DEPLOY_BACKEND_STACK_ACTION.read_text(encoding="utf-8")
        return expand_deploy_job_block_at_active_uses(deploy or [], action_text)
    return base


def backend_deploy_job_steps(name: str, workflow_text: str) -> list[list[str]]:
    deploy = job_block(workflow_text, "deploy")
    if deploy is None:
        return []
    if name in BACKEND_DEPLOY_WORKFLOWS and uses_deploy_backend_stack(deploy):
        return deploy_job_steps(composite_action_step_lines(DEPLOY_BACKEND_STACK_ACTION.read_text(encoding="utf-8")))
    return deploy_job_steps(deploy)


def validate_lock(name: str, text: str, contract: LockContract) -> list[str]:
    errors: list[str] = []
    if name == "gcp_firestore_indexes.yml":
        # Schema checks must not reserve the writer lock while waiting for an
        # unrelated PR/push job. Preserve the same per-environment writer API.
        if parse_top_level_concurrency(text) is not None:
            errors.append(f"{name}: read-only checks must not hold workflow-level concurrency")
        writers = {
            "reconcile_composite_indexes": contract.group,
            "reconcile_development_composite_indexes": "firestore-schema-development",
            "apply_field_exemptions": "firestore-schema-prod",
            "prune_composite_indexes": "firestore-schema-prod",
        }
        for job, group in writers.items():
            block = job_block(text, job) or []
            fields = parse_top_level_concurrency("\n".join(line[4:] for line in block)) or {}
            if fields.get("group") != group or fields.get("cancel-in-progress") != "false":
                errors.append(f"{name}: {job} requires noncancelling job lock {group!r}")
        for job in re.findall(r"^  ([A-Za-z_][A-Za-z_0-9]*):$", text.split("\njobs:", 1)[-1], re.M):
            block = "\n".join(job_block(text, job) or [])
            if job not in writers and has_firestore_index_writer(block):
                errors.append(f"{name}: unaudited schema writer job {job!r}")
            if job not in writers and parse_top_level_concurrency("\n".join(line[4:] for line in block.splitlines())):
                errors.append(f"{name}: read-only job {job!r} must not reserve writer concurrency")
        return errors
    concurrency = parse_top_level_concurrency(text)
    if concurrency is None:
        return [f"{name}: missing workflow-level concurrency block"]

    actual_group = concurrency.get("group")
    if actual_group != contract.group:
        errors.append(f"{name}: concurrency group must be {contract.group!r}, got {actual_group!r}")
    if concurrency.get("cancel-in-progress") != "false":
        errors.append(f"{name}: deploy locks must use cancel-in-progress: false")
    return errors


def validate_auto_deploy_acceptance(name: str, text: str) -> list[str]:
    """Keep exact admitted-source acceptance in the locked deploy job before promotion."""

    contract = backend_deploy_contract_text(name, text)
    if job_block(text, "deploy") is None:
        return [f"{name}: missing deploy job"]
    required_markers = (
        "Capture exact no-traffic candidate URLs",
        "$DEPLOY_CONTROL_SCRIPTS/run_dev_candidate_acceptance.py",
        "--candidate",
        '--commit-sha "${{ inputs.admitted_sha }}"',
        '--deploy-run-id "${{ github.run_id }}"',
        '--deploy-run-attempt "${{ github.run_attempt }}"',
        "--environment",
        "Shift Cloud Run traffic to validated revisions",
    )
    errors = [
        f"{name}: candidate acceptance missing {marker!r}"
        for marker in required_markers
        if marker not in contract
    ]
    smoke_index = contract.find("run_dev_candidate_acceptance.py")
    promotion_index = contract.find("Shift Cloud Run traffic")
    if smoke_index < 0 or promotion_index < 0 or smoke_index >= promotion_index:
        errors.append(f"{name}: candidate acceptance must run before traffic promotion")
    if job_block(text, "verify") is not None:
        errors.append(f"{name}: candidate acceptance must not run in a post-promotion verify job")
    return errors


def validate_serving_release_vector(name: str, text: str) -> list[str]:
    """Require a post-promotion, all-tier vector check in each full backend deploy."""

    contract = backend_deploy_contract_text(name, text)
    if job_block(text, "deploy") is None:
        return [f"{name}: missing deploy job"]
    promotion_index = contract.find("Shift Cloud Run traffic to validated revisions")
    verifier_index = contract.find("Verify serving backend release vector")
    errors: list[str] = []
    if promotion_index < 0:
        errors.append(f"{name}: missing Cloud Run traffic promotion")
    if verifier_index < 0:
        errors.append(f"{name}: missing post-promotion release-vector verification")
    elif verifier_index <= promotion_index:
        errors.append(f"{name}: release-vector verification must run after traffic promotion")

    verifier_step = next(
        (step for step in backend_deploy_job_steps(name, text) if "Verify serving backend release vector" in "\n".join(step)),
        [],
    )
    verifier_text = "\n".join(verifier_step)
    if not any(
        marker in verifier_text
        for marker in ("backend/scripts/verify_backend_release_vector.py", "$DEPLOY_CONTROL_SCRIPTS/verify_backend_release_vector.py")
    ):
        errors.append(f"{name}: release-vector verification must use the canonical verifier")
    if "--environment" not in verifier_text:
        errors.append(f"{name}: release-vector verification must bind an environment")
    if name == "gcp_backend.yml":
        if "inputs.deploy_targets" not in verifier_text or "--cloud-run-only" not in verifier_text:
            errors.append(f"{name}: cloud-run-only promotion must use the Cloud Run-only release-vector contract")
    return errors


def validate_phase_aware_backend_promotion(name: str, text: str) -> list[str]:
    """Keep the Cloud Run candidate boundary ahead of GKE and traffic mutations."""

    contract = backend_deploy_contract_text(name, text)
    if job_block(text, "deploy") is None:
        return [f"{name}: missing deploy job"]
    steps = backend_deploy_job_steps(name, text)

    def step_index(marker: str) -> int:
        return next((index for index, step in enumerate(steps) if marker in "\n".join(step)), -1)

    errors: list[str] = []
    candidate_index = step_index("Accept no-traffic Cloud Run candidate")
    snapshot_index = step_index("Capture Cloud Run pre-promotion traffic snapshot")
    promotion_index = step_index("Shift Cloud Run traffic to validated revisions")
    serving_vector_index = step_index("Verify serving backend release vector")
    production_smoke_index = step_index("Smoke promoted production serving API")
    restore_steps = [
        (index, "\n".join(step))
        for index, step in enumerate(steps)
        if "Restore Cloud Run traffic snapshot after failed promotion" in "\n".join(step)
    ]
    restore_text = "\n".join(text for _, text in restore_steps)
    profile_marker = (
        "inputs.deploy_profile == 'manual'"
        if name == "gcp_backend.yml"
        else "inputs.deploy_profile == 'auto-dev'"
    )
    profile_restore = [text for _, text in restore_steps if profile_marker in text]
    restore_index = next((index for index, text in restore_steps if profile_marker in text), -1)
    required_restore_parts = (
        "steps.cloud-run-traffic-snapshot.outcome == 'success'",
        "steps.shift-cloud-run-traffic.outcome == 'failure'",
        "steps.verify-serving-release-vector.outcome == 'failure'",
    )
    if not profile_restore or not all(part in "\n".join(profile_restore) for part in required_restore_parts):
        errors.append(f"{name}: traffic restoration must run after a failed promotion when its snapshot exists")
    if name == "gcp_backend.yml" and not any(
        "steps.smoke-promoted-production-serving-api.outcome == 'failure'" in step for step in profile_restore
    ):
        errors.append(f"{name}: traffic restoration must include failed production serving smoke")
    if name == "gcp_backend_auto_dev.yml" and any(
        "steps.smoke-promoted-production-serving-api.outcome == 'failure'" in step for step in profile_restore
    ):
        errors.append(f"{name}: traffic restoration must not require production serving smoke")

    if not profile_restore:
        restore_index = -1
    required_steps = {
        "candidate acceptance": candidate_index,
        "pre-promotion traffic snapshot": snapshot_index,
        "traffic promotion": promotion_index,
        "serving release-vector verification": serving_vector_index,
        "traffic snapshot restoration": restore_index,
    }
    errors.extend(f"{name}: missing {description}" for description, index in required_steps.items() if index < 0)

    candidate_step = steps[candidate_index] if candidate_index >= 0 else []
    candidate_text = "\n".join(candidate_step)
    for marker in ("--candidate", "--cloud-run-only"):
        if marker not in candidate_text:
            errors.append(f"{name}: candidate acceptance must include {marker!r}")
    if not any(
        marker in candidate_text
        for marker in ("backend/scripts/verify_backend_release_vector.py", "$DEPLOY_CONTROL_SCRIPTS/verify_backend_release_vector.py")
    ):
        errors.append(f"{name}: candidate acceptance must include the canonical release-vector verifier")

    for marker in (
        "Apply non-secret backend runtime config",
        "Deploy backend-secrets",
        "Deploy ${{ env.SERVICE }}-listen to GKE",
    ):
        mutation_index = step_index(marker)
        if mutation_index < 0:
            errors.append(f"{name}: missing deferred GKE mutation {marker!r}")
        elif candidate_index >= mutation_index:
            errors.append(f"{name}: candidate acceptance must precede {marker!r}")

    if snapshot_index >= promotion_index:
        errors.append(f"{name}: pre-promotion traffic snapshot must precede traffic promotion")
    if serving_vector_index <= promotion_index:
        errors.append(f"{name}: serving release-vector verification must follow traffic promotion")
    if restore_index <= serving_vector_index:
        errors.append(f"{name}: traffic snapshot restoration must follow serving release-vector verification")
    if name == "gcp_backend.yml":
        if production_smoke_index <= serving_vector_index:
            errors.append(f"{name}: production serving smoke must follow serving release-vector verification")
        if restore_index <= production_smoke_index:
            errors.append(f"{name}: traffic snapshot restoration must follow production serving smoke")

    snapshot_step = "\n".join(steps[snapshot_index]) if snapshot_index >= 0 else ""
    if not any(
        marker in snapshot_step
        for marker in (
            "backend/scripts/cloud_run_traffic_snapshot.py capture",
            'cloud_run_traffic_snapshot.py" capture',
            "$DEPLOY_CONTROL_SCRIPTS/cloud_run_traffic_snapshot.py capture",
        )
    ):
        errors.append(f"{name}: pre-promotion snapshot must use the canonical Cloud Run snapshot helper")
    for service in ("backend", "backend-sync", "backend-integration"):
        if f"--service {service}" not in snapshot_step:
            errors.append(f"{name}: pre-promotion snapshot must include {service}")

    if not any(
        marker in "\n".join(profile_restore)
        for marker in (
            "backend/scripts/cloud_run_traffic_snapshot.py restore",
            'cloud_run_traffic_snapshot.py" restore',
            "$DEPLOY_CONTROL_SCRIPTS/cloud_run_traffic_snapshot.py restore",
        )
    ):
        errors.append(f"{name}: traffic restoration must use the canonical Cloud Run snapshot helper")
    for artifact in ("cloud-run-pre-promotion-traffic-snapshot.json", "cloud-run-traffic-restore.json"):
        if artifact not in contract:
            errors.append(f"{name}: must retain {artifact!r} as deployment evidence")
    return errors


def deploy_job_steps(block: list[str]) -> list[list[str]]:
    """Return deploy-job step blocks in workflow order."""

    steps: list[list[str]] = []
    index = 0
    while index < len(block):
        if block[index].startswith("      - "):
            start = index
            index += 1
            while index < len(block) and not block[index].startswith("      - "):
                index += 1
            steps.append(block[start:index])
        else:
            index += 1
    return steps


def workflow_steps(text: str) -> list[list[str]]:
    """Return top-level job step blocks from a workflow."""

    steps: list[list[str]] = []
    current: list[str] | None = None
    for line in text.splitlines():
        if line.startswith("      - "):
            if current is not None:
                steps.append(current)
            current = [line]
            continue
        if current is None:
            continue
        if line and len(line) - len(line.lstrip()) < 6:
            steps.append(current)
            current = None
            continue
        current.append(line)
    if current is not None:
        steps.append(current)
    return steps


def has_firestore_index_writer(text: str) -> bool:
    """Detect Firestore schema mutations by command semantics, not step names."""

    for step in workflow_steps(text):
        active = "\n".join(line for line in step if not line.lstrip().startswith("#"))
        if has_direct_firestore_mutation(active):
            return True
        if any(invocation.mutates_schema for invocation in reconciliation_invocations(active)):
            return True
    return False


def validate_firestore_schema_writers(workflow_text: dict[str, str]) -> list[str]:
    """Require every detected Firestore schema writer to be explicitly owned."""

    detected = {name for name, text in workflow_text.items() if has_firestore_index_writer(text)}
    owner = ", ".join(sorted(FIRESTORE_SCHEMA_WRITERS))
    return [
        *(
            f"{name}: Firestore schema writes are owned only by {owner}"
            for name in sorted(detected - FIRESTORE_SCHEMA_WRITERS)
        ),
        *(
            f"{name}: canonical Firestore schema writer is missing"
            for name in sorted(FIRESTORE_SCHEMA_WRITERS - detected)
        ),
    ]


def pusher_preflight_step_is_valid(name: str, step: list[str]) -> bool:
    """Return whether a deploy step performs an allowed pusher preflight."""

    if step[0].lstrip().startswith("#"):
        return False

    conditions = [candidate.strip() for candidate in step if candidate.strip().startswith("if:")]
    nonfatal = any(
        candidate.strip().startswith("continue-on-error:") or candidate.strip() == "set +e" for candidate in step
    )
    allowed_conditions = ["if: env.SERVICE == 'pusher'"] if name == "gcp_backend_pusher.yml" else []
    if nonfatal or conditions != allowed_conditions:
        return False

    step_text = "\n".join(step)
    if "|| true" in step_text:
        return False
    if PUSHER_REFERENCE_PREFLIGHT in step_text:
        return True

    for line in step:
        stripped = line.strip()
        command = stripped.removeprefix("- run: ").removeprefix("run: ")
        if command == PUSHER_CONFIGMAP_PREFLIGHT:
            return True
    return False


def validate_pusher_config_preflight(name: str, text: str) -> list[str]:
    """Require an active ConfigMap check in the pusher deploy job before Helm."""

    if name in READ_ONLY_WORKFLOW_EXEMPTIONS:
        return []
    if not is_persistent_writer(text):
        return []
    if PUSHER_CHART_MARKER not in text:
        return []
    block = job_block(text, "deploy")
    if block is None:
        return [f"{name}: pusher deploy must verify the backend runtime ConfigMap before Helm"]

    chart_indexes = [
        index
        for index, line in enumerate(block)
        if PUSHER_CHART_MARKER in line and "helm" in line and not line.lstrip().startswith("#")
    ]
    if not chart_indexes:
        return []
    chart_index = min(chart_indexes)

    for step in deploy_job_steps(block[:chart_index]):
        if pusher_preflight_step_is_valid(name, step):
            return []

    return [f"{name}: pusher deploy must verify the backend runtime ConfigMap before Helm"]


def is_persistent_writer(text: str) -> bool:
    return (
        any(marker in text for marker in WRITER_MARKERS)
        or any(
            any(action in line and not line.lstrip().startswith("#") for line in step)
            for step in workflow_steps(text)
            for action in (PUBLIC_BUILD_DEPLOY_ACTION,)
        )
        or any(
            line_has_active_deploy_backend_stack_uses(line)
            for step in workflow_steps(text)
            for line in step
        )
        or has_firestore_index_writer(text)
    )


# Workflows that must bind an environment on an automatic trigger cannot read
# github.event.inputs, so they resolve it with a dispatch-or-default expression.
# Render it here too, otherwise an interpolated group looks environment-agnostic
# to every policy below.
DISPATCH_OR_DEFAULT_ENVIRONMENT = re.compile(
    r"\$\{\{ github\.event_name == 'workflow_dispatch' && github\.event\.inputs\.environment \|\| '[a-z-]+' \}\}"
)


def resolve_environment(
    group: str,
    environment: str,
    *,
    break_glass: bool = False,
    service: str = "",
    pusher_canary_only: bool = False,
    pusher_image_only: str = "disabled",
    mode: str = "deploy",
    event: str = "workflow_dispatch",
    skip_backend_secrets: bool = False,
) -> str:
    rendered = DISPATCH_OR_DEFAULT_ENVIRONMENT.sub(environment, group)
    rendered = rendered.replace("${{ github.event.inputs.environment || 'development' }}", environment).replace(
        "${{ github.event.inputs.environment }}", environment
    )
    if "${{" not in rendered:
        return rendered
    context = {
        "github.event.inputs.environment": environment,
        "github.event.inputs.break_glass_lock": "true" if break_glass else "false",
        "github.event.inputs.service": service,
        "github.event.inputs.pusher_canary_only": "true" if pusher_canary_only else "false",
        "github.event.inputs.pusher_image_only": pusher_image_only,
        "github.event.inputs.skip_backend_secrets": "true" if skip_backend_secrets else "false",
        "github.event.inputs.mode": mode,
        "github.event.inputs.release_sha": "RELEASE_SHA",
        "github.event.inputs.branch": "BRANCH",
        "github.event_name": event,
        "github.run_id": "RUN_ID",
    }
    return render_expressions(rendered, context)


class UnresolvedExpression(Exception):
    pass


EXPRESSION_TOKEN = re.compile(
    r"\s*(?:(?P<string>'(?:[^']|'')*')|(?P<op>==|!=|&&|\|\||!|\(|\)|,)|(?P<ident>[A-Za-z_][A-Za-z0-9_.-]*))"
)


def evaluate_expression(expression: str, context: dict[str, str]) -> str:
    """Evaluate the GitHub expression subset deploy lock groups use.

    Supports string literals, context lookups, ==, !=, !, &&, || (GitHub's
    value-returning semantics), parentheses and format(). An identifier that is
    not in the context raises UnresolvedExpression, so a group keyed on an
    unknown input stays visibly unresolved instead of collapsing to ''.
    """

    tokens: list[tuple[str, str]] = []
    position = 0
    while position < len(expression):
        if expression[position:].strip() == "":
            break
        match = EXPRESSION_TOKEN.match(expression, position)
        if not match:
            raise UnresolvedExpression(expression)
        kind = match.lastgroup or ""
        tokens.append((kind, match.group(kind)))
        position = match.end()
    index = 0

    def peek() -> tuple[str, str] | None:
        return tokens[index] if index < len(tokens) else None

    def take(value: str | None = None) -> tuple[str, str]:
        nonlocal index
        token = peek()
        if token is None or (value is not None and token[1] != value):
            raise UnresolvedExpression(expression)
        index += 1
        return token

    def truthy(value: str | bool | None) -> bool:
        return value not in (None, "", False, "false", "0")

    def primary() -> str | bool | None:
        token = take()
        if token[0] == "string":
            return token[1][1:-1].replace("''", "'")
        if token[1] == "(":
            value = disjunction()
            take(")")
            return value
        if token[1] == "!":
            return not truthy(primary())
        if token[0] == "ident":
            if token[1] == "format" and peek() == ("op", "("):
                take("(")
                arguments = [disjunction()]
                while peek() == ("op", ","):
                    take(",")
                    arguments.append(disjunction())
                take(")")
                template = str(arguments[0])
                for number, argument in enumerate(arguments[1:]):
                    template = template.replace("{" + str(number) + "}", "" if argument is None else str(argument))
                return template
            if token[1] in ("true", "false"):
                return token[1] == "true"
            if token[1] not in context:
                raise UnresolvedExpression(token[1])
            return context[token[1]]
        raise UnresolvedExpression(expression)

    def comparison() -> str | bool | None:
        left = primary()
        token = peek()
        if token in (("op", "=="), ("op", "!=")):
            take()
            right = primary()
            equal = str(left).lower() == str(right).lower()
            return equal if token[1] == "==" else not equal
        return left

    def conjunction() -> str | bool | None:
        value = comparison()
        while peek() == ("op", "&&"):
            take("&&")
            right = comparison()
            value = right if truthy(value) else value
        return value

    def disjunction() -> str | bool | None:
        value = conjunction()
        while peek() == ("op", "||"):
            take("||")
            right = conjunction()
            value = value if truthy(value) else right
        return value

    result = disjunction()
    if index != len(tokens):
        raise UnresolvedExpression(expression)
    return "" if result is None or result is False else str(result).lower() if isinstance(result, bool) else result


def render_expressions(text: str, context: dict[str, str]) -> str:
    def substitute(match: re.Match[str]) -> str:
        try:
            return evaluate_expression(match.group(1), context)
        except UnresolvedExpression:
            return match.group(0)

    return re.sub(r"\$\{\{(.*?)\}\}", substitute, text)


# Default production locks. Listen shares backend-config with full Pusher and
# backend-secrets with both gateway paths. The ramp reader still covers every writer.
CLOUD_RUN_LOCK = "deploy-backend-cloud-run-prod"
GKE_BACKEND_LOCK = "deploy-gke-backend-prod"
# A gateway run that skips the shared backend-secrets reapply writes only its own Helm release.
GATEWAY_RELEASE_LOCK = "deploy-gke-llm-gateway-prod"
GATEWAY_JOB_LOCK = "      group: deploy-gke-llm-gateway-release-${{ github.event.inputs.environment }}\n"
PROD_LOCKS = {
    "config_train.yml": CLOUD_RUN_LOCK,
    "gcp_backend.yml": CLOUD_RUN_LOCK,
    "sync_ledger_fence_cutover.yml": CLOUD_RUN_LOCK,
    "gcp_backend_listen_helm.yml": GKE_BACKEND_LOCK,
    "gcp_backend_pusher.yml": GKE_BACKEND_LOCK,
    "gcp_llm_gateway.yml": GKE_BACKEND_LOCK,
}
PUSHER_ISOLATED_LANES = (
    ("isolated canary", "pusher_canary_only", {"pusher_canary_only": True}),
    ("image-only preview", "pusher_image_only", {"pusher_image_only": "preview"}),
    ("image-only rollback", "pusher_image_only", {"pusher_image_only": "rollback"}),
)
BREAK_GLASS_LOCKS = {
    # Break-glass config-train shares the backend stack lock: both mutate the same Cloud Run services and queues.
    "config_train.yml": "deploy-backend-stack-prod",
    "gcp_backend.yml": "deploy-backend-stack-prod",
    "gcp_backend_listen_helm.yml": "deploy-backend-stack-prod",
    # The full Pusher deploy applies the shared backend-config ConfigMap; its isolated lanes take the Pusher lock.
    "gcp_backend_pusher.yml": "deploy-gke-pusher-prod",
    "gcp_llm_gateway.yml": "deploy-backend-stack-prod",
    "sync_ledger_fence_cutover.yml": "deploy-backend-stack-prod",
}

# Independent GKE releases serialize per surface.
# workflow -> {service input: its prod lock}; "" is a workflow without a service input.
PUSHER_SURFACE_LOCK = "deploy-gke-pusher-prod"
SURFACE_WRITERS = {
    "gcp_diarizer.yml": {"diarizer": "deploy-gke-diarizer-prod",
                         "diarizer-batch": "deploy-gke-diarizer-batch-prod",
                         "batch-pipeline-worker": "deploy-gke-batch-pipeline-worker-prod"},
    "gcp_parakeet.yml": {"": "deploy-gke-parakeet-prod"},
}
# Modes a surface writer declares; every one of them takes the surface lock.
SURFACE_MODES = {"gcp_diarizer.yml": ("standard", "worker-depth-only", "worker-env-primary", "worker-t4-repin", "worker-env-only",
                                     "worker-env-fixture-inverse", "record-seal-cronjob-plan")}
# Build-only lanes of a surface writer: (mode, service, group). They write no prod surface.
SURFACE_BUILD_LANES = {
    "gcp_diarizer.yml": ("publish-only", "batch-pipeline-worker", "publish-batch-pipeline-worker-prod-BRANCH"),
}


def validate_surface_locks(groups: dict[str, str]) -> list[str]:
    errors: list[str] = []
    for name, services in sorted(SURFACE_WRITERS.items()):
        group = groups.get(name)
        if group is None:
            errors.append(f"{name}: audited surface writer has no concurrency group")
            continue
        for service, expected in services.items():
            for mode in SURFACE_MODES.get(name, ("deploy",)):
                for broken in (False, True):
                    resolved = resolve_environment(group, "prod", break_glass=broken, service=service, mode=mode)
                    if resolved != expected:
                        errors.append(f"{name}: prod service={service or '-'} mode={mode} must take its surface "
                                      f"lock {expected!r}, got {resolved!r}")
            if resolve_environment(group, "development", service=service) in (*PROD_LOCKS.values(), expected):
                errors.append(f"{name}: development service={service or '-'} must never take a prod lock")
        if name in SURFACE_BUILD_LANES:
            mode, service, expected = SURFACE_BUILD_LANES[name]
            for broken in (False, True):
                resolved = resolve_environment(group, "prod", break_glass=broken, service=service, mode=mode)
                if resolved != expected:
                    errors.append(f"{name}: the prod {mode} lane must take {expected!r}, got {resolved!r}")
    return errors


def validate_prod_locks(groups: dict[str, str], workflow_text: dict[str, str]) -> list[str]:
    errors: list[str] = []
    for name, group in sorted(groups.items()):
        resolved = resolve_environment(group, "prod")
        if name not in PROD_LOCKS:
            if resolved in PROD_LOCKS.values() or resolved == "prod-train":
                errors.append(f"{name}: only audited writers may take a shared production lock")
            continue
        if resolved != PROD_LOCKS[name]:
            errors.append(f"{name}: prod must resolve to the {PROD_LOCKS[name]!r} lock, got {resolved!r}")
        broken = resolve_environment(group, "prod", break_glass=True)
        if broken != BREAK_GLASS_LOCKS[name]:
            errors.append(
                f"{name}: break-glass must fall back to its per-target lock "
                f"{BREAK_GLASS_LOCKS[name]!r}, got {broken!r}"
            )
        if resolve_environment(group, "development") in PROD_LOCKS.values():
            errors.append(f"{name}: development must never take a production lock")
        if "      break_glass_lock:\n" not in workflow_text.get(name, ""):
            errors.append(f"{name}: production writers must declare the break_glass_lock dispatch input")
        if name == "gcp_backend_pusher.yml":
            for env, broken, expected in (
                ("prod", False, GKE_BACKEND_LOCK),
                ("prod", True, "deploy-backend-stack-prod"),
                ("development", False, "deploy-backend-stack-development"),
            ):
                if resolve_environment(group, env, break_glass=broken, service="llm-gateway") != expected:
                    errors.append(f"{name}: llm-gateway must serialize on {expected!r}")
            errors.extend(validate_pusher_isolated_lanes(name, group))
        if name == "gcp_llm_gateway.yml":
            for env, broken, expected in (
                ("prod", False, GATEWAY_RELEASE_LOCK),
                ("prod", True, "deploy-backend-stack-prod"),
                ("development", False, "deploy-backend-stack-development"),
            ):
                if resolve_environment(group, env, break_glass=broken, skip_backend_secrets=True) != expected:
                    errors.append(f"{name}: a gateway-only release must serialize on {expected!r}")
            if GATEWAY_JOB_LOCK not in workflow_text.get(name, ""):
                errors.append(f"{name}: the deploy job must allow one gateway release writer")
        if name in BUILD_ONLY_LANES:
            errors.extend(validate_build_only_lane(name, group))
    for name in sorted(set(PROD_LOCKS) - set(groups)):
        errors.append(f"{name}: audited production writer has no concurrency group")
    return errors + validate_surface_locks(groups)


# David's 2026-12-01 ruling (release delay audit): a build-only run pushes an immutable
# image and writes no prod surface, so it takes no deploy lock. It serializes only with
# other builds of the same source commit. David, 2026-12-12 (ANX ev-54fa5edae12191f2857b): the
# immutable Go image publishes (listend, workerd, apid) likewise dedupe per (artifact, source commit).
# Each Go Helm release serializes on its own lock (SURFACE_MODE_LOCKS).
# Every other prod mode keeps the Cloud Run lock.
# workflow -> {image-only mode: its group}
BUILD_ONLY_LANES = {
    "gcp_backend.yml": {
        "build-only": "build-backend-prod-RELEASE_SHA",
        "listend-image-only": "build-listend-image-only-prod-RELEASE_SHA",
        "workerd-image-only": "build-workerd-image-only-prod-RELEASE_SHA",
        "apid-image-only": "build-apid-image-only-prod-RELEASE_SHA",
    },
}
# Every other mode the workflow declares; each must keep the Cloud Run lock.
BUILD_ONLY_OTHER_MODES = {
    "gcp_backend.yml": ("deploy", "pushd-install", "pushd-rollback",
                        "pushd-mirror", "pushd-mirror-stop", "pushd-serve", "pushd-python",
                        "repair-traffic-only", "operator-qualify-publish",
                        "recover-split", "probe-app-icon", "plan-pipeline-ledger-ttl",
                        "enable-pipeline-ledger-ttl", "db-resize", "workerd-summary-cohort"),
}


# A Helm release of its own writes no Cloud Run service, config or queue (David, per-surface prod locks,
# 2026-12-02). The run title still names the service's former lock. apid and workerd share one because both hold
# connections to the same Postgres. It must queue every waiting run (queue: max): with the default, a newer
# dispatch cancels the waiting one, which can be a rollback.
GO_RELEASE_LOCK = "deploy-gke-apid-workerd-prod"
SURFACE_MODE_LOCKS = {
    "gcp_backend.yml": {
        "apid-install": GO_RELEASE_LOCK,
        "apid-rollback": GO_RELEASE_LOCK,
        "workerd-install": GO_RELEASE_LOCK,
        "workerd-rollback": GO_RELEASE_LOCK,
        "workerd-install-batchshadow": GO_RELEASE_LOCK,
        "workerd-rollback-batchshadow": GO_RELEASE_LOCK,
    },
}


def validate_release_queue(name: str, queue: str) -> list[str]:
    """Only the shared Go release lock keeps every waiting run; the other lanes keep the default."""

    errors: list[str] = []
    for mode in (*SURFACE_MODE_LOCKS[name], *BUILD_ONLY_LANES[name], *BUILD_ONLY_OTHER_MODES[name]):
        for environment in ("prod", "development"):
            expected = "max" if environment == "prod" and mode in SURFACE_MODE_LOCKS[name] else "single"
            resolved = resolve_environment(queue, environment, mode=mode)
            if resolved != expected:
                errors.append(f"{name}: {environment} mode={mode} must resolve to queue: {expected}, got {resolved!r}")
    return errors


def validate_build_only_lane(name: str, group: str) -> list[str]:
    errors: list[str] = []
    for build_mode, expected in BUILD_ONLY_LANES[name].items():
        for broken in (False, True):
            resolved = resolve_environment(group, "prod", break_glass=broken, mode=build_mode)
            if resolved != expected:
                errors.append(f"{name}: the prod {build_mode} lane must take {expected!r}, got {resolved!r}")
        if resolve_environment(group, "development", mode=build_mode) in PROD_LOCKS.values():
            errors.append(f"{name}: the development {build_mode} lane must never take a production lock")
    for mode, expected in SURFACE_MODE_LOCKS[name].items():
        for broken in (False, True):
            resolved = resolve_environment(group, "prod", break_glass=broken, mode=mode)
            if resolved != expected:
                errors.append(f"{name}: prod mode={mode} must take its release lock {expected!r}, got {resolved!r}")
        if resolve_environment(group, "development", mode=mode) != "deploy-backend-stack-development":
            errors.append(f"{name}: the development {mode} lane must keep the development stack lock")
    for mode in BUILD_ONLY_OTHER_MODES[name]:
        if resolve_environment(group, "prod", mode=mode) != PROD_LOCKS[name]:
            errors.append(f"{name}: prod mode={mode} must keep the {PROD_LOCKS[name]!r} lock")
    return errors


def validate_pusher_isolated_lanes(name: str, group: str) -> list[str]:
    """Automatic and isolated Pusher runs serialize on their own release."""

    errors: list[str] = []
    per_target = PUSHER_SURFACE_LOCK
    if resolve_environment(group, "prod", event="workflow_run") != per_target:
        errors.append(f"{name}: automatic Pusher promotion must serialize on {per_target!r}")
    for label, _input_name, lane in PUSHER_ISOLATED_LANES:
        resolved = resolve_environment(group, "prod", **lane)
        if resolved != per_target:
            errors.append(
                f"{name}: the {label} lane must serialize on the per-target lock {per_target!r}, "
                f"got {resolved!r}"
            )
        if resolve_environment(group, "prod", break_glass=True, **lane) != per_target:
            errors.append(f"{name}: break-glass must not move the {label} lane off {per_target!r}")
        if resolve_environment(group, "development", **lane) in PROD_LOCKS.values():
            errors.append(f"{name}: the development {label} lane must never take a production lock")
    return errors


def development_group(name: str, group: str) -> str:
    return DEVELOPMENT_GROUP_OVERRIDES.get(name, resolve_environment(group, "development"))


def has_automatic_trigger(text: str) -> bool:
    """Return whether a workflow starts without a human dispatching it."""

    trigger = text.split("\njobs:", 1)[0]
    return "workflow_run:" in trigger or "\n  push:" in trigger or "\n  schedule:" in trigger


# Every workflow permitted to hold the shared development backend-stack lock
# without a human dispatching it. gcp_backend_auto_dev.yml owns the deploy
# lifecycle; gcp_backend_listen_helm.yml auto-applies chart changes on main and
# has held this lock since before the policy existed. Anything else must get its
# own domain -- see validate_firestore_schema_lock_isolation.
AUTOMATIC_BACKEND_STACK_WRITERS = ["gcp_backend_auto_dev.yml", "gcp_backend_listen_helm.yml"]


def validate_automatic_backend_stack_lifecycle(workflow_text: dict[str, str]) -> list[str]:
    """Keep the shared dev backend lock owned by known automatic lifecycles.

    GitHub Actions retains only one pending run per concurrency group. A second
    automatic writer can therefore evict the exact Release Eligibility SHA
    admitted by gcp_backend_auto_dev.yml before either workflow has a job.

    Resolve the interpolated group rather than matching the literal string: a
    workflow whose group reads deploy-backend-stack-${{ ... }} still lands in
    deploy-backend-stack-development, and matching literally let exactly that
    shape through unnoticed.
    """

    automatic_writers: list[str] = []
    for name, text in sorted(workflow_text.items()):
        concurrency = parse_top_level_concurrency(text)
        group = (concurrency or {}).get("group")
        if not group or development_group(name, group) != "deploy-backend-stack-development":
            continue
        if has_automatic_trigger(text):
            automatic_writers.append(name)
    return (
        []
        if automatic_writers == AUTOMATIC_BACKEND_STACK_WRITERS
        else [
            "automatic development backend-stack deployment must be owned only by "
            f"{AUTOMATIC_BACKEND_STACK_WRITERS!r}, found {automatic_writers!r}"
        ]
    )


def validate_firestore_schema_lock_isolation(groups: dict[str, str]) -> list[str]:
    """Keep schema repair out of the backend deploy lock domain.

    Automatic composite reconciliation only ever creates, so an index state moves MISSING ->
    CREATING -> READY and never backwards: it cannot invalidate a readiness
    answer a deploy already obtained, and the deploy ordering guarantee is owned
    by the fail-closed firestore_readiness job rather than by a lock. Sharing the
    group bought no ordering property and cost availability: on 2026-08-18 a
    gcp_backend.yml run parked in `waiting` on an unactioned prod approval held
    deploy-backend-stack-prod, so the dispatched index repair queued behind the
    outage it was repairing.
    """

    errors: list[str] = []
    for name in sorted(FIRESTORE_SCHEMA_WRITERS):
        group = groups.get(name)
        if group is None:
            continue
        for environment in ("development", "prod"):
            resolved = resolve_environment(group, environment)
            if resolved.startswith("deploy-backend-stack-"):
                errors.append(
                    f"{name}: Firestore schema reconciliation must not share the backend deploy lock "
                    f"(resolves to {resolved!r} for {environment}); a waiting deploy would block schema repair"
                )
            if "${{" in resolved:
                errors.append(
                    f"{name}: concurrency group does not resolve to a concrete lock for {environment}: {resolved!r}"
                )
    return errors


def validate_shared_families(groups: dict[str, str]) -> list[str]:
    errors: list[str] = []

    family_pairs = (
        ("gcp_backend.yml", "gcp_backend_auto_dev.yml"),
        ("gcp_backend_listen_helm.yml", "gcp_backend_auto_dev.yml"),
        ("gcp_llm_gateway.yml", "gcp_backend_auto_dev.yml"),
        ("gcp_day3_reengagement_email_job.yml", "gcp_day3_reengagement_email_job_auto_dev.yml"),
        ("gcp_backend_pusher.yml", "gcp_backend_pusher_auto_deploy.yml"),
    )
    for manual, automatic in family_pairs:
        manual_dev = development_group(manual, groups[manual])
        if manual_dev != groups[automatic]:
            errors.append(
                f"{manual} development lock {manual_dev!r} does not match {automatic} lock {groups[automatic]!r}"
            )

    environment_scoped = (
        "gcp_backend.yml",
        "gcp_firestore_indexes.yml",
        "gcp_backend_listen_helm.yml",
        "gcp_diarizer.yml",
        "gcp_frame_request_retention_job.yml",
        "gcp_llm_gateway.yml",
        "gcp_day3_reengagement_email_job.yml",
        "gcp_models.yml",
        "gcp_notifications_job.yml",
        "gcp_x_connector_sync_job.yml",
        "gcp_parakeet.yml",
        "gcp_plugins.yml",
    )
    for name in environment_scoped:
        if resolve_environment(groups[name], "development") == resolve_environment(groups[name], "prod"):
            errors.append(f"{name}: development and prod must resolve to different lock groups")

    return errors


def check_repository() -> list[str]:
    errors: list[str] = []
    workflow_text = {
        path.name: path.read_text(encoding="utf-8")
        for pattern in ("*.yml", "*.yaml")
        for path in WORKFLOWS.glob(pattern)
    }
    errors.extend(validate_firestore_schema_writers(workflow_text))
    errors.extend(validate_automatic_backend_stack_lifecycle(workflow_text))

    # Store releases use a separate writer lock for the frequent iOS polls.
    # A beta promotion or watch must not evict a pending production train.
    for name, group in {
        "mobile_daily_train.yml": "${{ github.event.schedule == '17,47 * * * *' && 'mobile-ios-cycle' || 'mobile-release-control-plane' }}",
        "mobile_rollout_watch.yml": "mobile-release-control-plane",
    }.items():
        text = workflow_text.get(name, "")
        errors.extend(validate_lock(name, text, LockContract(group)))
        if (parse_top_level_concurrency(text) or {}).get("queue") != "max":
            errors.append(f"{name}: mobile store workflows require queue: max")

    detected = {name for name, text in workflow_text.items() if is_persistent_writer(text)}
    expected = set(LOCK_CONTRACTS) | set(RUN_SCOPED_EXEMPTIONS) | set(READ_ONLY_WORKFLOW_EXEMPTIONS)
    for name in sorted(detected - expected):
        errors.append(f"{name}: persistent deployment writer is missing from the lock policy")
    for name in sorted(expected - detected):
        errors.append(f"{name}: lock policy entry no longer contains a recognized deployment writer")

    groups: dict[str, str] = {}
    for name, contract in LOCK_CONTRACTS.items():
        text = workflow_text.get(name)
        if text is None:
            errors.append(f"{name}: audited deploy workflow is missing")
            continue
        errors.extend(validate_lock(name, text, contract))
        lock_text = text
        if name == "gcp_firestore_indexes.yml":
            lock_text = "\n".join(line[4:] for line in job_block(text, "reconcile_composite_indexes") or [])
        concurrency = parse_top_level_concurrency(lock_text)
        if concurrency and concurrency.get("group"):
            groups[name] = concurrency["group"]
        if name in SURFACE_MODE_LOCKS:
            errors.extend(validate_release_queue(name, (concurrency or {}).get("queue", "single")))

    errors.extend(validate_firestore_schema_lock_isolation(groups))
    errors.extend(validate_prod_locks(groups, workflow_text))
    if set(groups) == set(LOCK_CONTRACTS):
        errors.extend(validate_shared_families(groups))

    for name, marker in RUN_SCOPED_EXEMPTIONS.items():
        text = workflow_text.get(name, "")
        if marker not in text:
            errors.append(f"{name}: run-scoped deploy-lock exemption lost required marker {marker!r}")

    for name, marker in READ_ONLY_WORKFLOW_EXEMPTIONS.items():
        text = workflow_text.get(name, "")
        if marker not in text:
            errors.append(f"{name}: read-only workflow exemption lost required marker {marker!r}")
        for mutation in ("kubectl apply", "helm upgrade", "gcloud run deploy", "gcloud run services update"):
            if mutation in text:
                errors.append(f"{name}: read-only workflow exemption contains mutating command {mutation!r}")

    identity_markers = (
        'SHORT_SHA="$(git rev-parse --short=7 HEAD)"',
        "revision_suffix=${SHORT_SHA}-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}",
    )
    for name in ("gcp_backend.yml", "gcp_backend_auto_dev.yml"):
        contract = backend_deploy_contract_text(name, workflow_text.get(name, ""))
        for marker in identity_markers:
            if marker not in contract:
                errors.append(f"{name}: backend revision identity must include {marker!r}")

    errors.extend(
        validate_auto_deploy_acceptance(
            "gcp_backend_auto_dev.yml",
            workflow_text.get("gcp_backend_auto_dev.yml", ""),
        )
    )
    for name in ("gcp_backend.yml", "gcp_backend_auto_dev.yml"):
        errors.extend(validate_serving_release_vector(name, workflow_text.get(name, "")))
        errors.extend(validate_phase_aware_backend_promotion(name, workflow_text.get(name, "")))
    for name, text in workflow_text.items():
        errors.extend(validate_pusher_config_preflight(name, text))
    release_vector_workflows = sorted(
        name
        for name, text in workflow_text.items()
        if any(
            marker in backend_deploy_contract_text(name, text) if name in BACKEND_DEPLOY_WORKFLOWS else marker in text
            for marker in (
                "backend/scripts/verify_backend_release_vector.py",
                "$DEPLOY_CONTROL_SCRIPTS/verify_backend_release_vector.py",
            )
        )
    )
    # Release-ring deploys are admitted from an immutable record and bind the
    # verifier to that record's source SHA and this deployment run identity.
    allowed_release_vector_workflows = {"gcp_backend.yml", "gcp_backend_auto_dev.yml"}
    for name in release_vector_workflows:
        if name not in allowed_release_vector_workflows:
            errors.append(f"{name}: release-vector verification may run only in a source backend deploy workflow")

    return errors


def _self_test_firestore_schema_ownership() -> None:
    firestore_read_only = """name: fixture
jobs:
  verify:
    steps:
      - run: |
          python3 backend/scripts/reconcile_firestore_indexes.py \\
            --project runtime-project \\
            --check-only
"""
    if is_persistent_writer(firestore_read_only):
        raise PolicyError("read-only Firestore readiness was classified as a persistent writer")
    local_plan = firestore_read_only.replace("--check-only", "--add-only-base base.json --plan-additions")
    if is_persistent_writer(local_plan):
        raise PolicyError("credential-free additive manifest planning was classified as a schema writer")
    default_reconciliation = firestore_read_only.replace(" \\" + "\n            --check-only\n", "\n")
    if not is_persistent_writer(default_reconciliation):
        raise PolicyError("default Firestore reconciliation bypassed persistent-writer detection")
    if not is_persistent_writer(firestore_read_only.replace("--check-only", "--provision-missing")):
        raise PolicyError("explicit Firestore provisioning bypassed persistent-writer detection")
    field_exemption_read_only = firestore_read_only.replace(
        "reconcile_firestore_indexes.py",
        "reconcile_firestore_field_exemptions.py",
    )
    if is_persistent_writer(field_exemption_read_only):
        raise PolicyError("read-only Firestore field-exemption drift check was classified as a persistent writer")
    if is_persistent_writer(field_exemption_read_only.replace("--check-only", "--dry-run")):
        raise PolicyError("Firestore field-exemption dry run was classified as a persistent writer")
    if not is_persistent_writer(field_exemption_read_only.replace("--check-only", "--apply")):
        raise PolicyError("explicit Firestore field-exemption apply bypassed persistent-writer detection")
    mixed_firestore_step = firestore_read_only.replace(
        "            --check-only\n",
        "            --check-only\n          python3 backend/scripts/reconcile_firestore_indexes.py --project runtime-project\n",
    )
    if not is_persistent_writer(mixed_firestore_step):
        raise PolicyError("a read-only token masked a second Firestore writer in the same step")
    leading_comment = firestore_read_only.replace(
        "          python3",
        "          # readiness check\n          python3",
    )
    if is_persistent_writer(leading_comment):
        raise PolicyError("a leading shell comment changed read-only Firestore classification")
    comment_separated_writer = firestore_read_only.replace(
        "            --check-only\n",
        "            --check-only\n          # writer follows\n"
        "          python3 backend/scripts/reconcile_firestore_indexes.py --project runtime-project\n",
    )
    if not is_persistent_writer(comment_separated_writer):
        raise PolicyError("an inter-command comment masked a Firestore writer")
    direct_firebase_writer = """name: fixture
jobs:
  deploy:
    steps:
      - run: npx firebase deploy --only firestore:indexes
"""
    if not is_persistent_writer(direct_firebase_writer):
        raise PolicyError("direct Firebase index deployment bypassed persistent-writer detection")
    commented_firebase_writer = direct_firebase_writer.replace(
        "      - run: npx firebase",
        "      - run: |\n          # npx firebase",
    )
    if is_persistent_writer(commented_firebase_writer):
        raise PolicyError("a commented Firebase example was classified as a writer")
    direct_writer_commands = (
        "npx firebase deploy",
        "npx firebase deploy --project prod --only=firestore:indexes",
        "gcloud --project=prod firestore indexes composite create --collection-group=memories",
        "gcloud firestore indexes fields update ocrText --collection-group=screen_activity --disable-indexes",
    )
    for command in direct_writer_commands:
        fixture = direct_firebase_writer.replace(
            "npx firebase deploy --only firestore:indexes",
            command,
        )
        if not is_persistent_writer(fixture):
            raise PolicyError(f"direct Firestore writer bypassed detection: {command}")
    non_firestore_firebase_deploy = direct_firebase_writer.replace(
        "--only firestore:indexes",
        "--only functions",
    )
    if is_persistent_writer(non_firestore_firebase_deploy):
        raise PolicyError("a functions-only Firebase deploy was classified as a Firestore writer")
    centralized_public_build_writer = """name: fixture
jobs:
  deploy:
    steps:
      - uses: ./.github/actions/deploy-public-build
"""
    if not is_persistent_writer(centralized_public_build_writer):
        raise PolicyError("centralized public-build deployment bypassed persistent-writer detection")
    if is_persistent_writer(centralized_public_build_writer.replace("      - uses:", "      # - uses:")):
        raise PolicyError("a commented centralized public-build deployment was classified as a writer")
    gcloud_list = direct_firebase_writer.replace(
        "npx firebase deploy --only firestore:indexes",
        "gcloud firestore indexes composite list",
    )
    if is_persistent_writer(gcloud_list):
        raise PolicyError("a read-only gcloud index list was classified as a writer")

    canonical_firestore_writer = {"gcp_firestore_indexes.yml": direct_firebase_writer}
    if validate_firestore_schema_writers(canonical_firestore_writer):
        raise PolicyError("the canonical Firestore schema writer was rejected")
    duplicate_firestore_writer = {
        **canonical_firestore_writer,
        "gcp_backend_auto_dev.yml": direct_firebase_writer,
    }
    if not any(
        "gcp_backend_auto_dev.yml" in error for error in validate_firestore_schema_writers(duplicate_firestore_writer)
    ):
        raise PolicyError("an unapproved Firestore schema writer bypassed ownership enforcement")
    if not any(
        "canonical Firestore schema writer is missing" in error for error in validate_firestore_schema_writers({})
    ):
        raise PolicyError("a missing canonical Firestore schema writer bypassed ownership enforcement")


def _self_test_workflow_lock() -> None:
    good = """name: fixture
concurrency:
  group: deploy-fixture-development
  cancel-in-progress: false
jobs:
  deploy:
    runs-on: ubuntu-latest
"""
    contract = LockContract("deploy-fixture-development")
    if validate_lock("fixture.yml", good, contract):
        raise PolicyError("valid workflow-level lock was rejected")

    job_only = """name: fixture
jobs:
  deploy:
    concurrency:
      group: deploy-fixture-development
      cancel-in-progress: false
"""
    if not any("workflow-level" in error for error in validate_lock("fixture.yml", job_only, contract)):
        raise PolicyError("job-level-only lock satisfied the workflow-level contract")

    wrong_group = good.replace("deploy-fixture-development", "deploy-other-development")
    if not any("group must be" in error for error in validate_lock("fixture.yml", wrong_group, contract)):
        raise PolicyError("mismatched group satisfied the contract")

    canceling = good.replace("cancel-in-progress: false", "cancel-in-progress: true")
    if not any("cancel-in-progress" in error for error in validate_lock("fixture.yml", canceling, contract)):
        raise PolicyError("cancel-in-progress: true satisfied the deploy contract")


def _self_test_firestore_schema_job_locks() -> None:
    name = "gcp_firestore_indexes.yml"
    group = LOCK_CONTRACTS[name].group
    fixture = "jobs:\n" + "".join(
        f"  {job}:\n    concurrency:\n      group: {lock}\n      cancel-in-progress: false\n"
        for job, lock in (("reconcile_composite_indexes", group),
                          ("reconcile_development_composite_indexes", "firestore-schema-development"),
                          ("apply_field_exemptions", "firestore-schema-prod"),
                          ("prune_composite_indexes", "firestore-schema-prod"))
    )
    if validate_lock(name, fixture, LOCK_CONTRACTS[name]):
        raise PolicyError("matching schema writer job locks rejected")
    for invalid in (fixture.replace("firestore-schema-prod", "different-field-lock"),
                    fixture.replace("cancel-in-progress: false", "cancel-in-progress: true", 1),
                    "concurrency:\n  group: firestore-schema-prod\n  cancel-in-progress: false\n" + fixture,
                    fixture + "  push_check:\n    concurrency:\n      group: firestore-schema-prod\n      cancel-in-progress: false\n",
                    fixture + "  extra_writer:\n    steps:\n      - run: python3 backend/scripts/reconcile_firestore_indexes.py --provision-missing\n"):
        if not validate_lock(name, invalid, LOCK_CONTRACTS[name]):
            raise PolicyError("invalid schema writer scheduling passed")


def _self_test_firestore_schema_lock_isolation() -> None:
    """The draft plan for issue #11684 -- push trigger on the shared deploy lock."""

    isolated = {
        "gcp_firestore_indexes.yml": (
            "firestore-schema-${{ github.event_name == 'workflow_dispatch' "
            "&& github.event.inputs.environment || 'prod' }}"
        )
    }
    if validate_firestore_schema_lock_isolation(isolated):
        raise PolicyError("an isolated Firestore schema lock was rejected")

    shared = {"gcp_firestore_indexes.yml": "deploy-backend-stack-${{ github.event.inputs.environment }}"}
    errors = validate_firestore_schema_lock_isolation(shared)
    if not any("must not share the backend deploy lock" in error for error in errors):
        raise PolicyError("the shared backend deploy lock satisfied Firestore schema isolation")
    if len([error for error in errors if "must not share" in error]) != 2:
        raise PolicyError("Firestore schema isolation must be asserted for both environments")

    # A push event renders github.event.inputs.environment as the empty string,
    # so this group silently degrades to one unserialized bucket.
    unresolved = {"gcp_firestore_indexes.yml": "firestore-schema-${{ github.event.inputs.does_not_resolve }}"}
    if not any(
        "does not resolve to a concrete lock" in error
        for error in validate_firestore_schema_lock_isolation(unresolved)
    ):
        raise PolicyError("an unresolvable Firestore schema lock satisfied the contract")


def _self_test_automatic_backend_stack_lifecycle() -> None:
    def workflow(trigger: str, group: str) -> str:
        return f"name: fixture\non:\n{trigger}\nconcurrency:\n  group: {group}\n  cancel-in-progress: false\njobs:\n  deploy:\n    runs-on: ubuntu-latest\n"

    dispatch = "  workflow_dispatch:\n"
    push = "  push:\n    branches: [ \"main\" ]\n"
    baseline = {
        "gcp_backend_auto_dev.yml": workflow("  workflow_run:\n", "deploy-backend-stack-development"),
        "gcp_backend_listen_helm.yml": workflow(
            push + dispatch, "deploy-backend-stack-${{ github.event.inputs.environment || 'development' }}"
        ),
    }
    if validate_automatic_backend_stack_lifecycle(baseline):
        raise PolicyError("the audited automatic backend-stack writers were rejected")

    # The literal-string match this replaced could not see an interpolated group.
    interpolated_intruder = {
        **baseline,
        "gcp_firestore_indexes.yml": workflow(
            push + dispatch, "deploy-backend-stack-${{ github.event.inputs.environment }}"
        ),
    }
    if not validate_automatic_backend_stack_lifecycle(interpolated_intruder):
        raise PolicyError("an interpolated automatic backend-stack writer bypassed the lifecycle policy")

    manual_only = {
        **baseline,
        "gcp_backend.yml": workflow(dispatch, "deploy-backend-stack-${{ github.event.inputs.environment }}"),
    }
    if validate_automatic_backend_stack_lifecycle(manual_only):
        raise PolicyError("a dispatch-only backend-stack writer was treated as automatic")


def _self_test_environment_resolution() -> None:
    group = (
        "firestore-schema-${{ github.event_name == 'workflow_dispatch' "
        "&& github.event.inputs.environment || 'prod' }}"
    )
    if resolve_environment(group, "development") != "firestore-schema-development":
        raise PolicyError("dispatch-or-default environment did not resolve for development")
    if resolve_environment(group, "prod") != "firestore-schema-prod":
        raise PolicyError("dispatch-or-default environment did not resolve for prod")


def _self_test_deploy_guards() -> None:
    in_deploy_acceptance = """name: fixture
jobs:
  deploy:
    runs-on: ubuntu-latest
    steps:
      - uses: ./.github/actions/deploy-backend-stack
      - run: >-
          $DEPLOY_CONTROL_SCRIPTS/verify_backend_release_vector.py
          --candidate
          --commit-sha "${{ inputs.admitted_sha }}"
          --deploy-run-id "${{ github.run_id }}"
          --deploy-run-attempt "${{ github.run_attempt }}"
          --environment dev
      - name: Capture exact no-traffic candidate URLs
      - run: $DEPLOY_CONTROL_SCRIPTS/run_dev_candidate_acceptance.py
      - name: Shift Cloud Run traffic to validated revisions
"""
    if validate_auto_deploy_acceptance("fixture.yml", in_deploy_acceptance):
        raise PolicyError("valid in-deploy candidate acceptance was rejected")

    for wrong_sha in ("${{ github.sha }}", "${{ github.event.workflow_run.head_sha }}"):
        wrong_source = in_deploy_acceptance.replace(AUTO_DEPLOY_ADMITTED_SHA, wrong_sha)
        if not any("commit-sha" in error for error in validate_auto_deploy_acceptance("fixture.yml", wrong_source)):
            raise PolicyError(f"unadmitted {wrong_sha} satisfied the candidate acceptance contract")

    serving_vector = """name: fixture
jobs:
  deploy:
    steps:
      - name: Shift Cloud Run traffic to validated revisions
      - name: Verify serving backend release vector
        run: python3 backend/scripts/verify_backend_release_vector.py --environment dev
"""
    if validate_serving_release_vector("gcp_backend_auto_dev.yml", serving_vector):
        raise PolicyError("valid post-promotion release-vector verification was rejected")

    phase_aware_promotion = """name: fixture
jobs:
  deploy:
    steps:
      - name: Accept no-traffic Cloud Run candidate
        run: $DEPLOY_CONTROL_SCRIPTS/verify_backend_release_vector.py --candidate --cloud-run-only
      - name: Apply non-secret backend runtime config
      - name: Deploy backend-secrets to GKE
      - name: Deploy ${{ env.SERVICE }}-listen to GKE
      - name: Capture Cloud Run pre-promotion traffic snapshot
        id: cloud-run-traffic-snapshot
        run: |-
          $DEPLOY_CONTROL_SCRIPTS/cloud_run_traffic_snapshot.py capture \\
            --service backend \\
            --service backend-sync \\
            --service backend-integration \\
            --output cloud-run-pre-promotion-traffic-snapshot.json
      - name: Shift Cloud Run traffic to validated revisions
        id: shift-cloud-run-traffic
      - name: Verify serving backend release vector
        id: verify-serving-release-vector
        run: $DEPLOY_CONTROL_SCRIPTS/verify_backend_release_vector.py --environment dev
      - name: Restore Cloud Run traffic snapshot after failed promotion
        if: ${{ failure() && steps.cloud-run-traffic-snapshot.outcome == 'success' && (steps.shift-cloud-run-traffic.outcome == 'failure' || steps.verify-serving-release-vector.outcome == 'failure') && inputs.deploy_profile == 'auto-dev' }}
        run: |-
          $DEPLOY_CONTROL_SCRIPTS/cloud_run_traffic_snapshot.py restore \\
            --evidence-path cloud-run-traffic-restore.json
"""
    if validate_phase_aware_backend_promotion("fixture.yml", phase_aware_promotion):
        raise PolicyError("valid phase-aware backend promotion was rejected")
    without_restore = phase_aware_promotion.replace(
        "Restore Cloud Run traffic snapshot after failed promotion", "Report"
    )
    if not any(
        "traffic snapshot restoration" in error
        for error in validate_phase_aware_backend_promotion("fixture.yml", without_restore)
    ):
        raise PolicyError("missing traffic restoration satisfied the phase-aware deploy contract")

    pusher_deploy = """name: fixture
jobs:
  deploy:
    steps:
      - uses: google-github-actions/get-gke-credentials@v3
      - run: kubectl -n ${{ vars.ENV }}-omi-backend get configmap ${{ vars.ENV }}-omi-backend-config >/dev/null
      - run: helm upgrade ./backend/charts/pusher
"""
    if validate_pusher_config_preflight("fixture.yml", pusher_deploy):
        raise PolicyError("valid pusher ConfigMap preflight was rejected")
    reference_preflight = """name: fixture
jobs:
  deploy:
    steps:
      - uses: google-github-actions/get-gke-credentials@v3
      - name: Preflight pusher ConfigMap and Secret references
        run: |
          python3 -m pip install -q pyyaml
          python3 backend/scripts/verify_pusher_config_references.py \\
            --environment ${{ vars.ENV }} --namespace ${{ vars.ENV }}-omi-backend
      - run: helm upgrade ./backend/charts/pusher
"""
    if validate_pusher_config_preflight("fixture.yml", reference_preflight):
        raise PolicyError("valid pusher reference preflight was rejected")
    qualification_source_diff = reference_preflight.replace(
        "      - run: helm upgrade ./backend/charts/pusher\n",
        "      - run: git diff --quiet qualified current -- backend/pusher backend/charts/pusher\n"
        "      - run: helm upgrade ./backend/charts/pusher\n",
    )
    if validate_pusher_config_preflight("fixture.yml", qualification_source_diff):
        raise PolicyError("a non-Helm Pusher source comparison was treated as a deploy mutation")
    missing_preflight = pusher_deploy.replace(
        "kubectl -n ${{ vars.ENV }}-omi-backend get configmap ${{ vars.ENV }}-omi-backend-config >/dev/null\n",
        "",
    )
    if not any("before Helm" in error for error in validate_pusher_config_preflight("fixture.yml", missing_preflight)):
        raise PolicyError("missing pusher ConfigMap preflight satisfied the deploy contract")

    equivalent_chart_path = """name: fixture
jobs:
  deploy:
    steps:
      - uses: google-github-actions/get-gke-credentials@v3
      - run: helm upgrade backend/charts/pusher
"""
    if not validate_pusher_config_preflight("fixture.yml", equivalent_chart_path):
        raise PolicyError("equivalent pusher chart path bypassed the deploy contract")

    late_preflight = """name: fixture
jobs:
  deploy:
    steps:
      - uses: google-github-actions/get-gke-credentials@v3
      - run: helm upgrade ./backend/charts/pusher
      - run: kubectl -n ${{ vars.ENV }}-omi-backend get configmap ${{ vars.ENV }}-omi-backend-config >/dev/null
"""
    if not any("before Helm" in error for error in validate_pusher_config_preflight("fixture.yml", late_preflight)):
        raise PolicyError("late pusher ConfigMap preflight satisfied the deploy contract")

    cross_job_preflight = """name: fixture
jobs:
  prepare:
    steps:
      - run: kubectl -n ${{ vars.ENV }}-omi-backend get configmap ${{ vars.ENV }}-omi-backend-config >/dev/null
  deploy:
    steps:
      - uses: google-github-actions/get-gke-credentials@v3
      - run: helm upgrade ./backend/charts/pusher
"""
    if not validate_pusher_config_preflight("fixture.yml", cross_job_preflight):
        raise PolicyError("cross-job pusher ConfigMap preflight satisfied the deploy contract")

    disabled_preflight = """name: fixture
jobs:
  deploy:
    steps:
      - uses: google-github-actions/get-gke-credentials@v3
      - name: Disabled preflight
        if: false
        run: kubectl -n ${{ vars.ENV }}-omi-backend get configmap ${{ vars.ENV }}-omi-backend-config >/dev/null
      - run: helm upgrade ./backend/charts/pusher
"""
    if not validate_pusher_config_preflight("fixture.yml", disabled_preflight):
        raise PolicyError("disabled pusher ConfigMap preflight satisfied the deploy contract")

    nonfatal_preflight = """name: fixture
jobs:
  deploy:
    steps:
      - uses: google-github-actions/get-gke-credentials@v3
      - name: Nonfatal preflight
        continue-on-error: true
        run: kubectl -n ${{ vars.ENV }}-omi-backend get configmap ${{ vars.ENV }}-omi-backend-config >/dev/null
      - run: helm upgrade ./backend/charts/pusher
"""
    if not validate_pusher_config_preflight("fixture.yml", nonfatal_preflight):
        raise PolicyError("nonfatal pusher ConfigMap preflight satisfied the deploy contract")

    masked_preflight = """name: fixture
jobs:
  deploy:
    steps:
      - uses: google-github-actions/get-gke-credentials@v3
      - run: kubectl -n ${{ vars.ENV }}-omi-backend get configmap ${{ vars.ENV }}-omi-backend-config >/dev/null || true
      - run: helm upgrade ./backend/charts/pusher
"""
    if not validate_pusher_config_preflight("fixture.yml", masked_preflight):
        raise PolicyError("masked pusher ConfigMap preflight satisfied the deploy contract")

    commented_composite_reference = """name: fixture
jobs:
  deploy:
    steps:
      # uses: ./.github/actions/deploy-backend-stack
      - name: Shift Cloud Run traffic to validated revisions
"""
    errors = validate_serving_release_vector("gcp_backend_auto_dev.yml", commented_composite_reference)
    if not errors:
        raise PolicyError("a commented composite reference expanded the deploy contract")


def _self_test_prod_locks() -> None:
    groups = {name: LOCK_CONTRACTS[name].group for name in (*PROD_LOCKS, *SURFACE_WRITERS)}
    texts = {name: "      break_glass_lock:\n" + GATEWAY_JOB_LOCK for name in PROD_LOCKS}
    if validate_prod_locks(groups, texts):
        raise PolicyError("the production lock graph was rejected")
    for name, expected in PROD_LOCKS.items():
        wrong = GKE_BACKEND_LOCK if expected == CLOUD_RUN_LOCK else CLOUD_RUN_LOCK
        for replacement in (wrong, "prod-train"):
            changed = {**groups, name: groups[name].replace(expected, replacement)}
            if not validate_prod_locks(changed, texts):
                raise PolicyError(f"{name}: accepted incorrect production lock {replacement!r}")
    fixture = "gcp_llm_gateway.yml"
    unserialized = groups[fixture].replace("deploy-backend-stack-{0}", "break-glass-{0}")
    if not validate_prod_locks({**groups, fixture: unserialized}, texts):
        raise PolicyError("a break-glass group without a per-target lock satisfied the contract")
    if not validate_prod_locks(groups, {**texts, fixture: ""}):
        raise PolicyError("a production writer without a break_glass_lock input satisfied the contract")
    if not validate_prod_locks(groups, {**texts, fixture: "      break_glass_lock:\n"}):
        raise PolicyError("two gateway locks without a job lock satisfied the contract")
    shared = groups[fixture].replace(GATEWAY_RELEASE_LOCK, GKE_BACKEND_LOCK)
    if not validate_prod_locks({**groups, fixture: shared}, texts):
        raise PolicyError("a gateway-only release on the shared GKE lock satisfied the contract")
    if not validate_prod_locks({**groups, "gcp_models.yml": GKE_BACKEND_LOCK}, texts):
        raise PolicyError("an unaudited workflow took a shared production lock")
    isolated = groups["gcp_backend_pusher.yml"]
    isolated_cases = (
        (("prod", {}), GKE_BACKEND_LOCK),
        (("prod", {"pusher_canary_only": True}), "deploy-gke-pusher-prod"),
        (("prod", {"pusher_image_only": "preview"}), "deploy-gke-pusher-prod"),
        (("prod", {"pusher_image_only": "promote"}), "deploy-gke-pusher-prod"),
        (("prod", {"pusher_image_only": "rollback"}), "deploy-gke-pusher-prod"),
        (("prod", {"service": "llm-gateway"}), GKE_BACKEND_LOCK),
        (("development", {}), "deploy-gke-pusher-development"),
    )
    for (environment, lane), expected in isolated_cases:
        if resolve_environment(isolated, environment, **lane) != expected:
            raise PolicyError(f"pusher isolated lane {lane!r} did not resolve to {expected!r}")
    for lane in ({"pusher_canary_only": True}, {"pusher_image_only": "preview"}):
        if resolve_environment(isolated, "prod", break_glass=True, **lane) != "deploy-gke-pusher-prod":
            raise PolicyError("break-glass moved an isolated Pusher lane off its per-target lock")
        if resolve_environment(isolated, "development", **lane) in PROD_LOCKS.values():
            raise PolicyError("an isolated Pusher lane took a production lock in development")
    if validate_pusher_isolated_lanes("gcp_backend_pusher.yml", isolated):
        raise PolicyError("a correct pusher isolated-lane group was rejected")

    # 2026-12-01: backend build-only takes a per-commit build group, every other prod mode keeps the Cloud Run lock.
    backend = LOCK_CONTRACTS["gcp_backend.yml"].group
    if validate_build_only_lane("gcp_backend.yml", backend):
        raise PolicyError("the backend build-only lane was rejected")
    if resolve_environment(backend, "development", mode="build-only") != "deploy-backend-stack-development":
        raise PolicyError("development build-only left the development backend-stack lock")
    old_backend = backend.replace(
        "github.event.inputs.environment == 'prod' && github.event.inputs.mode == 'build-only' && "
        "format('build-backend-prod-{0}', github.event.inputs.release_sha) || ", "")
    if not validate_build_only_lane("gcp_backend.yml", old_backend):
        raise PolicyError("a build-only lane that still takes the Cloud Run lock satisfied the contract")
    # 2026-12-12: the immutable Go image publishes dedupe per (artifact, commit), never on the Cloud Run lock.
    image_clause = (
        "github.event.inputs.environment == 'prod' && (github.event.inputs.mode == 'listend-image-only' || "
        "github.event.inputs.mode == 'workerd-image-only' || github.event.inputs.mode == 'apid-image-only') && "
        "format('build-{0}-prod-{1}', github.event.inputs.mode, "
        "github.event.inputs.release_sha) || ")
    if image_clause not in backend:
        raise PolicyError("the backend image-only clause moved; update this self-test")
    if not validate_build_only_lane("gcp_backend.yml", backend.replace(image_clause, "")):
        raise PolicyError("image-only lanes that still take the Cloud Run lock satisfied the contract")
    shared_image = backend.replace("format('build-{0}-prod-{1}', github.event.inputs.mode, github.event.inputs.release_sha)",
                                   "format('build-image-prod-{0}', github.event.inputs.release_sha)")
    if not validate_build_only_lane("gcp_backend.yml", shared_image):
        raise PolicyError("image-only lanes not keyed by artifact satisfied the contract")
    if resolve_environment(backend, "development", mode="workerd-image-only") != "deploy-backend-stack-development":
        raise PolicyError("development workerd-image-only left the development backend-stack lock")
    every_mode = "${{ github.event.inputs.environment == 'prod' && format('build-backend-prod-{0}', github.event.inputs.release_sha) || 'x' }}"
    if not validate_build_only_lane("gcp_backend.yml", every_mode):
        raise PolicyError("a group that moves deploy mode off the Cloud Run lock satisfied the build-only contract")
    one_mode = backend.replace(
        "github.event.inputs.environment == 'prod' && github.event.inputs.mode == 'build-only' && ",
        "github.event.inputs.environment == 'prod' && (github.event.inputs.mode == 'build-only' || "
        "github.event.inputs.mode == 'pushd-rollback') && ")
    if not validate_build_only_lane("gcp_backend.yml", one_mode):
        raise PolicyError("a group that moves pushd-rollback off the Cloud Run lock satisfied the build-only contract")
    for before, after in ((GO_RELEASE_LOCK, CLOUD_RUN_LOCK),
                          (" || github.event.inputs.mode == 'apid-rollback'", "")):
        if before not in backend or not validate_build_only_lane("gcp_backend.yml", backend.replace(before, after)):
            raise PolicyError(f"a Go release off its own lock satisfied the contract: {before}")
    own_locks = backend.replace(f" && '{GO_RELEASE_LOCK}'", " && format('deploy-gke-{0}', github.event.inputs.mode)")
    if own_locks == backend or not validate_build_only_lane("gcp_backend.yml", own_locks):
        raise PolicyError("Go releases on separate locks satisfied the contract")
    # The queue follows the lock: every waiting Go release is kept, every other lane keeps the default.
    if not validate_release_queue("gcp_backend.yml", "single") or not validate_release_queue("gcp_backend.yml", "max"):
        raise PolicyError("one queue for every lane satisfied the contract")
    unserialized_pusher = isolated.replace("'deploy-gke-pusher-prod'", "format('pusher-{0}', github.run_id)")
    if not validate_pusher_isolated_lanes("gcp_backend_pusher.yml", unserialized_pusher):
        raise PolicyError("a run-scoped pusher isolated lane satisfied the per-target contract")

    # 2026-12-02 per-surface prod locks: each surface writer takes its own release lock in every mode, the
    # batch publish-only lane its per-commit group, and the old prod-train shapes are refused.
    surfaces = {name: LOCK_CONTRACTS[name].group for name in SURFACE_WRITERS}
    if validate_surface_locks(surfaces):
        raise PolicyError("the per-surface prod locks were rejected")
    diarizer = surfaces["gcp_diarizer.yml"]
    on_train = diarizer.replace("|| format('deploy-gke-", "|| github.event.inputs.environment == 'prod' && "
                                "'prod-train' || format('deploy-gke-", 1)
    if not validate_surface_locks(dict(surfaces, **{"gcp_diarizer.yml": on_train})):
        raise PolicyError("a batch writer still on prod-train satisfied the surface contract")
    no_publish = diarizer.replace(
        "github.event.inputs.environment == 'prod' && github.event.inputs.mode == 'publish-only' && "
        "format('publish-batch-pipeline-worker-prod-{0}', github.event.inputs.branch) || ", "")
    if not validate_surface_locks(dict(surfaces, **{"gcp_diarizer.yml": no_publish})):
        raise PolicyError("a batch publish-only run that can displace a pending batch deploy satisfied the contract")
    full_off_plane = isolated.replace(GKE_BACKEND_LOCK, PUSHER_SURFACE_LOCK)
    if not validate_prod_locks({**groups, "gcp_backend_pusher.yml": full_off_plane}, texts):
        raise PolicyError("full Pusher left the shared ConfigMap lock")
    # The ramp controller's holder set (prod_train_lock.py) must name exactly the audited prod writers.
    lock_reader = (Path(__file__).resolve().parents[2] / "backend/scripts/prod_train_lock.py").read_text()
    readers = set(re.findall(r"'\.github/workflows/([a-z0-9_]+\.yml)'", lock_reader))
    if readers != set(PROD_LOCKS) | set(SURFACE_WRITERS):
        raise PolicyError(f"prod_train_lock.py holders {sorted(readers)} differ from the audited prod writers")


def run_self_test() -> None:
    """Exercise independent policy fixtures without creating a monolithic test body."""

    _self_test_prod_locks()
    _self_test_firestore_schema_ownership()
    _self_test_firestore_schema_lock_isolation()
    _self_test_firestore_schema_job_locks()
    _self_test_automatic_backend_stack_lifecycle()
    _self_test_environment_resolution()
    _self_test_workflow_lock()
    _self_test_deploy_guards()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()

    if args.self_test:
        run_self_test()
        print("deployment concurrency policy self-test OK")
        return 0

    errors = check_repository()
    if errors:
        for error in errors:
            print(f"FAIL: {error}")
        return 1

    print(
        f"deployment concurrency policy OK ({len(LOCK_CONTRACTS)} persistent writers, "
        f"{len(RUN_SCOPED_EXEMPTIONS)} run-scoped exemption)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
