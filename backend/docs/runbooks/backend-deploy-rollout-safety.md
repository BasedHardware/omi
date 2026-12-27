# Backend Deploy Rollout Safety

## Production backend deployment

Dispatch `gcp_backend.yml` once with `environment=prod`, `mode=deploy`,
`deploy_targets=all`, and the exact admitted `release_sha`. The selected prod
environment provides the single production approval. The workflow checks
Firestore readiness before mutation, creates and validates no-traffic Cloud Run
candidates, reconciles backend secrets using the script-derived service-account
default, updates the GKE backend surfaces, snapshots Cloud Run traffic before
promotion, restores it after a failed promotion or serving-vector check, and
hard-gates the final serving release vector. There is no release-record bucket,
separate deployer identity, or backend beta ring. This does not change desktop
Beta or Stable update-channel pointers.

Use this runbook when a backend deploy may have produced stale runtime, partial traffic shifts, or GKE pods serving an old ReplicaSet. All commands below are read-only unless explicitly marked as a template for a future deploy workflow.
```

Interpretation:

- `desired`, `updated`, and `available` should match for every active deployment.
- `CrashLoopBackOff`, `ImagePullBackOff`, `ErrImagePull`, and `CreateContainerConfigError` are deploy blockers.
- An old ReplicaSet with replicas beyond the threshold means stale runtime may still be serving while the new rollout is unhealthy.
- Recent warning events are summaries only; inspect the named deployment/pod in an operator shell if the report flags a blocker.

## Read Cloud Run traffic state

```bash
python3 backend/scripts/deploy_status_report.py \
  --env prod \
  --project based-hardware \
  --include-cloud-run \
  --cloud-run-service backend \
  --cloud-run-service backend-sync \
  --cloud-run-service backend-integration
```

Interpretation:

- `latest created` must equal `latest ready` before a revision is safe to serve.
- The traffic column is the serving truth. A newly created ready revision with 0% traffic is not live.
- Image fields show the configured image/tag when Cloud Run exposes it through `services describe`; do not treat checked-in config as proof of a live deploy.

## Verify a planned Cloud Run traffic shift

Future deploy workflows should verify traffic immediately after `gcloud run services update-traffic`:

```bash
python3 backend/scripts/deploy_status_report.py \
  --env prod \
  --project based-hardware \
  --include-cloud-run \
  --cloud-run-service backend \
  --expect-cloud-run-traffic backend=backend-abcdef0-1
```

The command fails if the expected revision is not both latest ready and serving 100% traffic.

## Redis connection headroom during cutover

`backend`, `backend-integration`, `backend-sync`, and `notifications-job`
use the shared Redis connection code for request work, worker tasks and scheduled
work. Use these ceilings when sizing revision overlap. A process opens sockets
on demand and reuses them within each pool.

| Pools that may connect to the same Redis server | One process | Each supervised sync worker |
| --- | ---: | ---: |
| Sync primary, shared with translation | 32 | 16 |
| Async primary, including Pub/Sub subscriptions | 32 | 16 |
| Sync timeout profiles (0.05, 0.1, 0.2, 0.25, 0.5, 1 and 2 seconds) | 7 × 4 | 7 × 2 |
| Separate proactivity and privacy-write bindings, if configured | 2 × 4 | 2 × 2 |
| Dedicated async pools for Vertex reservations, STT health and demand presence | 3 × 4 | 3 × 2 |
| Conservative ceiling | 112 | 56 |

The API and integration services each have one application process per instance.
Sync has one process by default or two with the supervised worker option, so
its ceiling is 112 per instance either way. The notifications job has one
process per task and uses a subset of the same pools. Budget up to 112 per
simultaneous task. Other Redis consumers and the old revision's live sockets
contribute to the server total. An old revision without this fix can exceed
the table's limits.

1. Record the provider's peak connected-client count at normal peak traffic
   and the server's effective `maxclients`. Use the observed baseline, expected
   new instances/tasks and shared consumers when planning overlap.
2. On the normal release train, capture the provider peak during the four-service
   cutover with the canary at 10% or more and the previous revision still serving.
   Record the old/new revision traffic, job execution and the peak
   `connected_clients / maxclients` ratio. Require that ratio to be at most 70%.
3. At the end of the cutover, check the cutover hour in Error Reporting for
   group `CJrCpNiQ-bKMhQE`. Require zero events and confirm the fixed revision
   served at 100% through the full cutover without an event from the group.

Short connection-refusal bursts get jittered retries during connection setup.
Persistent refusals surface through the caller's existing failure handling. If
the cutover fails the headroom or error check, leave traffic on the previous
revision and use the normal rollback procedure.

## Rollback floor: push token cleanup

Once a web app that contains #30765 has been deployed, do not roll Python back to a commit
without #30743 (`c982ea0fc0d9d897274eed455fd4f6b51af5aa17`). From then on the web app registers
its push token again once a day, and an older backend deletes a token registered moments ago when
FCM does not know it yet. That browser then gets no pushes until it registers again, up to a day
later.

This holds for everything that sends pushes from Python: `backend`, `backend-integration`,
`backend-sync`, `backend-sync-backfill`, `backend-listen`, `pusher`, `notifications-job`,
`messaging-maintenance-job`, `x-connector-sync-job` and `omi-support-api`. Before a rollback:

```bash
git merge-base --is-ancestor c982ea0fc0d9d897274eed455fd4f6b51af5aa17 "$TARGET_SHA" && echo allowed
```

If an incident leaves no version with #30743 to return to, the release owner decides.

## Development post-deploy acceptance

After a successful Auto Deploy Backend to Development run, Verify Development
Backend Deployment runs read-only acceptance against the exact deployment run.
It derives the expected Cloud Run revision names and image tag from the source
commit, Actions run ID, and attempt; it then verifies the four Cloud Run
services and the backend-listen GKE Deployment, Service, and ready
EndpointSlice. The evidence artifact contains only revision, image, timeout,
traffic, and rollout metadata—never environment values or secret contents.

To rerun it after a transient GitHub or GCP failure, dispatch the workflow with
the source deployment's full commit SHA, run ID, and attempt number. Do not use
it as a broad health probe: a newer deployment serving in place of that exact
revision is intentionally a failure.

## Secret-first GKE rollout gate

Before restarting any GKE workload that consumes `backend-secrets`, workflows should apply/sync the ExternalSecret, wait for `Ready`, then verify key presence without printing values:

```bash
kubectl -n prod-omi-backend wait \
  externalsecret/prod-omi-backend-external-secret \
  --for=condition=Ready --timeout=120s

kubectl -n prod-omi-backend get secret prod-omi-backend-secrets -o json \
  | python3 backend/scripts/verify_k8s_secret_keys.py \
      ./backend/charts/backend-secrets/prod_omi_backend_secrets_values.yaml
```

This checks only key names. It must not decode, log, or store secret values.

## Check serving runtime env drift against the manifest

`google-github-actions/deploy-cloudrun@v3` merges `env_vars` and `secrets` onto existing Cloud Run services rather than replacing the full environment map, and traffic is pinned per revision, so a later `services update` creates a 0%-traffic revision. The read-only drift check therefore reads what is **serving**: the Cloud Run revisions in `status.traffic` (never `spec.template`) and, with `--gke`, the GKE ReplicaSets that hold ready pods for `backend-listen`, `pusher` and `batch-pipeline-worker`. It compares each serving env with `backend/deploy/runtime_env.yaml` (or the exact `--rendered-state`) and the chart values, by key name and by a truncated SHA-256 of each value or secret reference:

```bash
source ~/.local/bin/gcp-agent-env.sh ro-prod
python3 backend/scripts/check_cloud_run_env_drift.py --env prod --project based-hardware
# GKE too: copy your kubeconfig and name the context explicitly
KUBECONFIG=<copied kubeconfig> python3 backend/scripts/check_cloud_run_env_drift.py --env prod \
  --gke --kube-context gke_based-hardware_us-central1_prod-omi-gke --format json
```

Interpretation:

- Output contains key names, counts and value hashes only; literal values and Secret Manager payloads are never printed. Hashes of sensitive-looking keys (UIDs, allowlists, secrets, tokens) print as `redacted`.
- `Template = serving: no` means `spec.template` (or the Deployment template) differs from what serves traffic. Never conclude a deploy reset or restored a value from the template (10-18 23:50Z).
- `Value mismatches` are keys whose serving value hash differs from the manifest: operator-owned values set out of band, or a deploy that did not apply. `Missing live` are manifest keys absent from the serving env. Keys bound at deploy time (`env_var`) are compared by name only unless `--rendered-state` is passed.
- `Allowlisted live-managed keys` (`LIVE_MANAGED_ENV_ALLOWLIST` in `backend/scripts/check_cloud_run_env_drift.py`) covers keys intentionally managed outside `runtime_env.yaml`: per-revision provenance (`OMI_BACKEND_RELEASE_SHA`) and live-managed canary UID allowlists (`BATCH_PIPELINE_UID_ALLOWLIST`, `SYNC_BACKFILL_ORDER_UID_ALLOWLIST`, `DREAM_AGENT_FULL_CONTEXT_UIDS`). Any feature flag whose allowlist is live-managed must fail safe (deny all at `*_PERCENT=0` when the allowlist key is absent) so a service recreate cannot widen rollout.
- `Unallowlisted live keys missing from manifest` lists keys surviving on the live service only because Cloud Run deploys merge env vars. Promote active runtime config into `backend/deploy/runtime_env/{_base,dev.overlay,prod.overlay}.yaml` (and regenerate `backend/deploy/runtime_env.yaml` with `python3 backend/deploy/compose_runtime_env.py`), or retire dead keys via `forbidden_env` / `--remove-env-vars`.
- GKE expected env comes from `helm template` when `helm` is on PATH (`--gke-render auto`, the default), else from the chart values `env` list; `batch-pipeline-worker` builds its env in the template, so values mode reports it as `INVENTORY`.
- `.github/actions/deploy-backend-stack/action.yml` runs `check_cloud_run_env_drift.py` as a non-blocking report step after post-deploy runtime env validation and appends the table to `$GITHUB_STEP_SUMMARY`; that step runs before the traffic shift, so it reports the pre-promotion serving revisions. Pass `--strict` when running as an enforcing gate after a train: exit 1 on drift, 2 on fetch or render errors.
## Listen private-overlay evidence source boundary

The existing listen Helm workflow has an `evidence` mode for a single protected
Release-owned request; it is not a deployment preview followed by apply. Its
trusted helper comes from `github.workflow_sha`, while the chart checkout is the
exact request candidate. All deployment, rollback, ConfigMap/backend-secrets,
Firestore, NEG, listen-edge and downstream exporter work is excluded, including
failure/cancellation/always paths. A new unclassified step fails the contract
test. Normal dry-run and upgrade share one canonical argv builder.

Only the sanitized receipt is uploaded. Raw rendered YAML, hooks, private
values, per-value hashes and captured command errors stay private and are never
logged or published. Coverage includes every rendered document, all containers,
the full live/desired environment-key union, envFrom and complete Deployment/HPA
effects. Unsupported or partial coverage refuses. Required listen enforcement
remains true; this does not change pusher compression or any drift disposition.

The request expires within 15 minutes and binds candidate/control/chart/values,
tool/helper identities, immutable image, public dispatch inputs, canonical argv,
target, secret metadata version and one whole-overlay hash. The external Release
consumer independently verifies GitHub run/attempt, actor, protected-prod
approval/job outcome, artifact digest, coverage and fresh live identities. A
local file or successful job alone is insufficient. No rerun is accepted.

Source implementation is not operational admission: both repositories still
require independent scoped review, exact-head checks and canonical publication.
The 19:10Z ruling `01a1e09e` permits the same Release wrapper to serialize
final validation, irreversible ledger consumption and one dispatch attempt.
Read-only `wait-lock` and caller flags remain insufficient. The separately
reviewed tools implementation and exact-head private consumer CI must be
admitted before operational use. No evidence request or dispatch is authorized
by this source work. Release retains all holds, drift decisions,
freeze and deployment/rollback authority; enabled qualification and independent
Verify on both surfaces remain required. Reverting tooling must keep opaque
acceptance removed and incomplete evidence fail-closed.
