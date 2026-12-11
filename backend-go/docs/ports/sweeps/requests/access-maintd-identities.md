# Request: runtime identities for two `maintd` jobs

To: the captain, who files one Gatekeeper `ASK David` for the exact changes below. Access changes need David's approval
of the exact change (ruling R-20261022-01). From: `gp-46-sweeps`. Blocks: sweeps Slice 1 (item 1) and Slice 2 (item 2).

Nothing here is granted by this lane, and no change is made before approval.

## Ask

1. **`maintd error-class-sweep`** (Slice 1). One access change, approved as a whole, for its Cloud Run job's runtime
   service account:
   - **(a) Log read.** `roles/iam.serviceAccountTokenCreator` on the existing logging-viewer service account that Python
     impersonates (`backend/services/error_class_sentinel.py:57-62`). The runtime identity itself holds no project-wide
     log read, matching Python's rule.
   - **(b) Redis credential.** `roles/secretmanager.secretAccessor` on exactly the existing Secret Manager secret that
     holds the error-class Redis password, and on nothing else. Python reaches that Redis through
     `database/error_class_baseline.py:25-26` → `create_bounded_redis_client` with the default prefix `REDIS_DB_`
     (`database/redis_connection.py:71-81, 102-106`), so the job reads `REDIS_DB_HOST`, `REDIS_DB_PORT` and
     `REDIS_DB_PASSWORD` (plus `REDIS_DB_USERNAME` only if the deployment sets one, `:62-68`). On prod `backend-sync`,
     `REDIS_DB_HOST` and `REDIS_DB_PASSWORD` are live-only settings (`backend/deploy/ops/live_only.yaml:82-83`), so the
     Secret Manager secret behind them is not named in git and this request does not name it. **The Gatekeeper
     `ASK David` must name the exact existing secret, read back from the serving `backend-sync` revision's
     `REDIS_DB_PASSWORD` binding, before anything is granted.** If that revision sources `REDIS_DB_HOST` from Secret
     Manager too, the same ASK names that secret and the accessor covers both. No new secret is created.
   - **(c) Network.** Egress to the existing Redis instance by the same path `backend-sync` uses: the job takes the
     Cloud Run Direct VPC egress settings the prod services take (`--network`/`--subnet` from
     `CLOUD_RUN_VPC_NETWORK`/`CLOUD_RUN_VPC_SUBNET`, `--vpc-egress private-ranges-only`,
     `backend/deploy/runtime_env.yaml:4159-4166`). If the Redis endpoint admits only listed sources, the ASK names the
     allowlist entry the job's egress needs.
2. **`maintd app-review-config-sweep`** (Slice 2). Its runtime service account needs `roles/secretmanager.secretAccessor`
   on exactly the two existing secrets `APP_REVIEW_ASC_API_KEY_JSON` and `APP_REVIEW_PLAY_SERVICE_ACCOUNT_JSON`
   (`backend/services/app_review_config_lifecycle.py:56-60`), plus Firestore write for `app_review_config/*`. **Firestore
   IAM cannot be scoped to one collection**: the actual grant is project-wide (`roles/datastore.user` on the project),
   which also reaches tenant data. SW-C4's "no tenant write" for this job therefore rests on `archcheck` (the family
   imports no tenant port), not on IAM. The `apid` service that serves S2 needs accessor on
   `APP_REVIEW_CONFIG_SUBMISSION_TOKEN` only. No new secret.
3. **Scheduler.** Each job's Scheduler entry invokes its own Cloud Run job through a per-job invoker binding, as
   `messaging-maintenance-hourly` does (`backend/deploy/scheduler/jobs.yaml:127-145`).

## Why

`maintd` jobs run as their own identities (SW-D5). Python's routes share the backend runtime identity and one OIDC invoker.

## Done check

`gcloud ... get-iam-policy` readback on each named resource shows exactly the listed bindings, recorded as `INSTALLED:`
receipts on the Slice issue. For item 1 the readback covers all three parts before Slice 1 leaves shadow:

- `gcloud iam service-accounts get-iam-policy <logging-viewer SA>` shows `roles/iam.serviceAccountTokenCreator` for the
  job's runtime service account.
- `gcloud secrets get-iam-policy <the secret named in the ASK>` shows `roles/secretmanager.secretAccessor` for the same
  service account, and that secret only.
- `gcloud run jobs describe <job>` shows the same network, subnet and `vpc-egress` as `backend-sync`, and a first
  execution's receipt records a Redis `PING` that succeeded (`redis_ops` > 0, no `error_class_baseline_unavailable`).
