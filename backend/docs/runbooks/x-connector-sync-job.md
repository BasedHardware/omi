# x-connector-sync-job runbook

Dedicated Cloud Run Job that re-reads the public posts of every X account a user imports by name. Scheduler owns the 12h cadence; the entrypoint always runs `run_x_sync_job()` (no hour-modulo gate).

## Deploy

Manual: `.github/workflows/gcp_x_connector_sync_job.yml` (`workflow_dispatch`, environment `development` or `prod`).

Env contract: `cloud_run.jobs.x-connector-sync-job` in `backend/deploy/runtime_env.yaml` (compose from `_base.yaml` + overlays). Required for `run_x_sync_job()`:

- Secrets: `ENCRYPTION_SECRET`, `OPENAI_API_KEY`, `PINECONE_API_KEY`, `RAPID_API_KEY`
- Env: `PINECONE_INDEX_NAME`, `RAPID_API_HOST`, `OMI_ENV_STAGE`
- Runtime identity: `dev-backend-runtime` in development, `backend-runtime` in prod. A new job without `--service-account` is created as the default compute identity. Prod uses `backend-runtime` because that is the identity that already mounts the RapidAPI key on the Cloud Run API.

Firebase Admin and Firestore use Application Default Credentials (ADC) from the attached runtime identity; `OMI_CUSTOMER_DATA_PROJECT` pins the customer-data project. Do not mount `SERVICE_ACCOUNT_JSON` or `GOOGLE_APPLICATION_CREDENTIALS`. The deploy action uses `secrets_update_strategy: overwrite` to replace the complete secret list, dropping the former JSON binding on redeploy.

This job has **no Google Sheets or Drive client, file IDs, or Workspace scopes**. It lists the Firestore `x_connector_users` registry, reads each saved account's RapidAPI public timeline, and persists posts, extracted memories/profile context and Pinecone vectors. Workspace traffic attributed only by service-account totals must be traced separately; no sheet/folder sharing is required for this job. See [the keyless dependency decisions](nik164-keyless-dependencies.md) for the separate Workspace and Vertex retirement boundaries.

Users pick an account with `POST /v1/x/sync?handle=<name>` on the API. Without RapidAPI settings the job is a healthy no-op.

## Retired X sign-in

The sign-in and bookmark import are gone. Two operator steps remain, in this order, once no revision that offered them is serving or a rollback target:

1. Clear the stored tokens, from `backend/`: `python scripts/clear_x_oauth_tokens.py` counts, `--apply` deletes.
2. Remove `X_OAUTH_CLIENT_ID`, `X_OAUTH_REDIRECT_URI` and `X_OAUTH_CLIENT_SECRET` from the workflows, the GKE ConfigMap and ExternalSecret sources and `deploy/ops/live_only.yaml`, then delete them at the provider. The ConfigMap and ExternalSecret are applied before the workload, so dropping a key earlier would stop pods of the previous revision from starting.

### Rollout order (no sync gap)

Deploying a notifications-job image that no longer runs X sync **before** this job + Scheduler exist stops all incremental sync. Required sequence per environment:

1. Ensure Secret Manager has `RAPID_API_KEY`, and the deploy environment can render `RAPID_API_HOST` (config, via the workflow `vars.*` inputs). Do not bind the host as a Cloud Run secret; the deployment classification marks it config.
2. Create Scheduler SA + `x-connector-sync-6h` (below) after the Cloud Run Job resource exists (or create the job stub first).
   If you deploy before the trigger exists, run `gcp_x_connector_sync_job.yml` with
   `allow_missing_scheduler=true` — that is the only way the scheduler-contract step
   tolerates a missing trigger, and it warns loudly instead of passing quietly. Every
   later run must leave it `false` so a deleted or drifted trigger fails the deploy.
3. Run `gcp_x_connector_sync_job.yml` until deploy + scheduler validation both pass.
4. Only then deploy the notifications-job revision that dropped X sync.

## Manual execute

```bash
# Dev
gcloud run jobs execute x-connector-sync-job \
  --region=us-central1 \
  --project=based-hardware-dev \
  --wait

# Prod
gcloud run jobs execute x-connector-sync-job \
  --region=us-central1 \
  --project=based-hardware \
  --wait
```

## Cloud Scheduler (12h)

Create once per environment (not done by the deploy workflow; workflow only **validates** an existing job):

```bash
PROJECT=based-hardware-dev   # or based-hardware for prod
REGION=us-central1
SCHEDULER_SA=x-connector-sync-scheduler@${PROJECT}.iam.gserviceaccount.com

# One-time: the account the trigger calls as, allowed to run only this job.
gcloud iam service-accounts create x-connector-sync-scheduler \
  --project="$PROJECT" \
  --display-name="X connector sync Scheduler trigger"

gcloud run jobs add-iam-policy-binding x-connector-sync-job \
  --region="$REGION" \
  --project="$PROJECT" \
  --member="serviceAccount:${SCHEDULER_SA}" \
  --role="roles/run.invoker"

gcloud scheduler jobs create http x-connector-sync-6h \
  --location="$REGION" \
  --project="$PROJECT" \
  --schedule="0 3,15 * * *" \
  --time-zone="Etc/UTC" \
  --uri="https://run.googleapis.com/v2/projects/${PROJECT}/locations/${REGION}/jobs/x-connector-sync-job:run" \
  --http-method=POST \
  --oauth-service-account-email="$SCHEDULER_SA" \
  --oauth-token-scope="https://www.googleapis.com/auth/cloud-platform"
```

Update an existing job:

```bash
gcloud scheduler jobs update http x-connector-sync-6h \
  --location=us-central1 \
  --project="$PROJECT" \
  --schedule="0 3,15 * * *" \
  --time-zone="Etc/UTC" \
  --uri="https://run.googleapis.com/v2/projects/${PROJECT}/locations/us-central1/jobs/x-connector-sync-job:run" \
  --http-method=POST \
  --oauth-service-account-email="$SCHEDULER_SA"
```

Pattern checklist: [`backend/docs/cloud_run_jobs_checklist.md`](../cloud_run_jobs_checklist.md).
