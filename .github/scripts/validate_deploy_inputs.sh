#!/usr/bin/env bash
# Shared deploy-input validation for .github/workflows/gcp_diarizer.yml.
#
# WHY THIS IS ONE SCRIPT — SCA-8631: the production batch-worker provenance job builds,
# pushes and attests an image before the deploy job runs. Its own guard must therefore
# refuse every dispatch the deploy job would reject, or a rejected run still publishes
# and signs an image. Two hand-maintained guards drifted once (a preserve-live rollback
# dispatch with a baseline, a rollback receipt and no explicit prior digest passed the
# provenance guard and only failed in the deploy job). Both jobs call this script, so
# there is a single validation surface and no ordering can publish past a rejected input.
#
# Inputs are env vars, the same ones the workflow passes to the deploy job. The only
# caller-specific difference is GITHUB_REF, which must be refs/heads/main for every
# production mode; both callers run the workflow from main.
set -euo pipefail

ENVIRONMENT="${DEPLOY_ENVIRONMENT:-}"
SERVICE="${SERVICE:-}"
SOURCE_REF="${SOURCE_REF:-}"
MODE="${MODE:-standard}"
PRESERVE_LIVE="${PRESERVE_LIVE:-false}"
LIVE_BASELINE="${LIVE_BASELINE:-}"
ENV_BASELINE="${ENV_BASELINE:-}"
ROLLBACK_RECEIPT="${ROLLBACK_RECEIPT:-}"
CANDIDATE_DIGEST="${CANDIDATE_DIGEST:-}"
BREAK_GLASS_LOCK="${BREAK_GLASS_LOCK:-false}"
DRY_RUN="${DRY_RUN:-false}"
DEPTH_OPERATION="${DEPTH_OPERATION:-plan}"
T4_OPERATION="${T4_OPERATION:-plan}"
TARGET_DEPTH="${TARGET_DEPTH:-}"
EXPECTED_CURRENT_DEPTH="${EXPECTED_CURRENT_DEPTH:-}"
EXPECTED_WORKER_DIGEST="${EXPECTED_WORKER_DIGEST:-}"
EXPECTED_WORKER_UID="${EXPECTED_WORKER_UID:-}"
EXPECTED_WORKER_RESOURCE_VERSION="${EXPECTED_WORKER_RESOURCE_VERSION:-}"
ENV_CHANGE="${ENV_CHANGE:-}"
RELEASE_VERSION="${RELEASE_VERSION:-}"

[[ -z "$ENV_BASELINE" ]] || { echo "worker_env_baseline requires worker-env-only mode" >&2; exit 1; }
if [[ "$ENVIRONMENT" != "development" && "$ENVIRONMENT" != "prod" ]]; then
  echo "Invalid environment: $ENVIRONMENT. Must be 'development' or 'prod'." >&2
  exit 1
fi
if [[ "$MODE" != worker-t4-repin && "$T4_OPERATION" != plan ]]; then
  echo "T4 apply requires worker-t4-repin mode" >&2
  exit 1
fi
if [[ "${MODE:-standard}" == worker-depth-only ]]; then
  [[ "$ENVIRONMENT" == prod && "$SERVICE" == batch-pipeline-worker \
     && "$GITHUB_REF" == refs/heads/main && "$BREAK_GLASS_LOCK" != true ]] || {
    echo "Worker depth mode requires the main workflow, prod batch-pipeline-worker and the shared lock" >&2
    exit 1
  }
  [[ "$PRESERVE_LIVE" != true && "$DRY_RUN" != true \
     && -z "$LIVE_BASELINE$ROLLBACK_RECEIPT$CANDIDATE_DIGEST$RELEASE_VERSION$ENV_CHANGE" ]] || {
    echo "Worker depth mode cannot be combined with image deploy or env inputs" >&2
    exit 1
  }
  [[ "$SOURCE_REF" =~ ^[0-9abcdef]{40}$ && "$DEPTH_OPERATION" =~ ^(plan|apply)$ \
     && -n "$TARGET_DEPTH" && -n "$EXPECTED_CURRENT_DEPTH" && -n "$EXPECTED_WORKER_DIGEST" \
     && -n "$EXPECTED_WORKER_UID" && -n "$EXPECTED_WORKER_RESOURCE_VERSION" ]] || {
    echo "Worker depth mode requires a full reviewed branch SHA, operation and all five CAS inputs" >&2
    exit 1
  }
  exit 0
fi
if [[ "${MODE:-standard}" == worker-env-primary ]]; then
  [[ "$ENVIRONMENT" == prod && "$SERVICE" == batch-pipeline-worker \
     && "$GITHUB_REF" == refs/heads/main && "$BREAK_GLASS_LOCK" != true ]] || {
    echo "Worker env primary mode requires the main workflow, prod batch-pipeline-worker and the shared lock" >&2
    exit 1
  }
  [[ "$PRESERVE_LIVE" != true && "$DRY_RUN" != true \
     && -z "$LIVE_BASELINE$ROLLBACK_RECEIPT$CANDIDATE_DIGEST$RELEASE_VERSION$TARGET_DEPTH$EXPECTED_CURRENT_DEPTH" ]] || {
    echo "Worker env primary mode cannot be combined with image deploy or depth inputs" >&2
    exit 1
  }
  [[ "$SOURCE_REF" =~ ^[0-9abcdef]{40}$ && "$DEPTH_OPERATION" =~ ^(plan|apply)$ && -n "$ENV_CHANGE" \
     && -n "$EXPECTED_WORKER_DIGEST" && -n "$EXPECTED_WORKER_UID" && -n "$EXPECTED_WORKER_RESOURCE_VERSION" ]] || {
    echo "Worker env primary mode requires a full reviewed branch SHA, operation, the change and all three CAS inputs" >&2
    exit 1
  }
  exit 0
fi
[[ "${MODE:-standard}" =~ ^(standard|publish-only|worker-t4-repin)$ && "${DEPTH_OPERATION:-plan}" == plan \
   && -z "$TARGET_DEPTH$EXPECTED_CURRENT_DEPTH$EXPECTED_WORKER_DIGEST$EXPECTED_WORKER_UID$EXPECTED_WORKER_RESOURCE_VERSION$ENV_CHANGE" ]] || {
  echo "Worker depth or env inputs require worker-depth-only or worker-env-primary mode" >&2
  exit 1
}
if [[ "$MODE" == worker-t4-repin ]]; then
  [[ "$ENVIRONMENT" == prod && "$SERVICE" == batch-pipeline-worker \
     && "$GITHUB_REF" == refs/heads/main && "$BREAK_GLASS_LOCK" != true \
     && "$SOURCE_REF" =~ ^[0-9a-f]{40}$ && "$CANDIDATE_DIGEST" =~ ^sha256:[0-9a-f]{64}$ \
     && -n "$LIVE_BASELINE" ]] || {
    echo "T4 repin requires the main workflow, prod batch worker, the shared lock, a full source SHA, an explicit digest and an admitted inventory" >&2
    exit 1
  }
  [[ "$PRESERVE_LIVE" != true && -z "$ROLLBACK_RECEIPT$RELEASE_VERSION" ]] || {
    echo "T4 repin cannot be combined with primary preserve-live or rollback inputs" >&2
    exit 1
  }
  [[ "${T4_OPERATION:-plan}" =~ ^(plan|apply)$ ]] || {
    echo "T4 operation must be plan or apply" >&2
    exit 1
  }
  if [[ "${T4_OPERATION:-plan}" == apply && "$DRY_RUN" == true ]]; then
    echo "T4 apply cannot be combined with worker_dry_run=true" >&2
    exit 1
  fi
  exit 0
fi
if [[ "$MODE" == publish-only ]]; then
  [[ "$ENVIRONMENT" == prod && "$SERVICE" =~ ^(diarizer|batch-pipeline-worker)$ \
     && "$GITHUB_REF" == refs/heads/main && "$BREAK_GLASS_LOCK" != true ]] || {
    echo "Publish-only requires the main workflow, prod diarizer or batch-pipeline-worker and no break-glass lock bypass" >&2
    exit 1
  }
  if [[ "$SERVICE" == diarizer ]]; then
    [[ "$SOURCE_REF" =~ ^diarizer-[0-9a-f]{40}$ ]] || {
      echo "Interactive publish-only requires branch=diarizer-<full source SHA>" >&2
      exit 1
    }
  elif [[ ! "$SOURCE_REF" =~ ^[0-9a-f]{40}$ ]]; then
    echo "Batch worker publish-only requires a full source SHA in branch" >&2
    exit 1
  fi
  [[ "$PRESERVE_LIVE" != true && "$DRY_RUN" != true \
     && -z "$LIVE_BASELINE$ROLLBACK_RECEIPT$CANDIDATE_DIGEST$RELEASE_VERSION" ]] || {
    echo "Publish-only cannot be combined with image deploy inputs" >&2
    exit 1
  }
  exit 0
fi
if [[ "$PRESERVE_LIVE" == true ]]; then
  [[ "$ENVIRONMENT" == prod && "$SERVICE" == batch-pipeline-worker && -n "$LIVE_BASELINE" ]] || {
    echo "preserve_live_worker requires prod, batch-pipeline-worker and an admitted inventory" >&2
    exit 1
  }
elif [[ -n "$LIVE_BASELINE" ]]; then
  echo "worker_live_baseline requires preserve_live_worker" >&2
  exit 1
fi
if [[ "$DRY_RUN" == true ]]; then
  # A dry-run holds the shared prod-train lock and promotes an existing digest (no build or
  # push). With a rollback receipt it rehearses the real inverse; the rollback checks below apply.
  [[ "$ENVIRONMENT" == prod && "$SERVICE" == batch-pipeline-worker && "$PRESERVE_LIVE" == true \
     && -n "$LIVE_BASELINE" && "$BREAK_GLASS_LOCK" != true \
     && "$CANDIDATE_DIGEST" =~ ^sha256:[abcdef0-9]{64}$ ]] || {
    echo "worker_dry_run requires prod preserve-live batch-pipeline-worker, the shared lock and an explicit digest" >&2
    exit 1
  }
fi
if [[ -n "$ROLLBACK_RECEIPT" ]]; then
  [[ "$PRESERVE_LIVE" == true && "$BREAK_GLASS_LOCK" != true && "$SOURCE_REF" =~ ^[abcdef0-9]{40}$ && "$CANDIDATE_DIGEST" =~ ^sha256:[abcdef0-9]{64}$ ]] || {
    echo "Rollback requires preserve-live, the shared lock, a full merged source SHA and an explicit prior digest" >&2
    exit 1
  }
fi
