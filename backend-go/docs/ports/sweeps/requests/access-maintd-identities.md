# Request: runtime identities for two `maintd` jobs

To: the captain, who files one Gatekeeper `ASK David` for the exact changes below. Access changes need David's approval
of the exact change (ruling R-20261022-01). From: `gp-46-sweeps`. Blocks: sweeps Slice 1 (item 1) and Slice 2 (item 2).

Nothing here is granted by this lane, and no change is made before approval.

## Ask

1. **`maintd error-class-sweep`** (Slice 1). Its Cloud Run job's runtime service account needs
   `roles/iam.serviceAccountTokenCreator` on the existing logging-viewer service account that Python impersonates
   (`backend/services/error_class_sentinel.py:57-62`). The runtime identity itself holds no project-wide log read, matching
   Python's rule. It also needs network access to the existing error-class Redis. No new secret.
2. **`maintd app-review-config-sweep`** (Slice 2). Its runtime service account needs `roles/secretmanager.secretAccessor`
   on exactly the two existing secrets `APP_REVIEW_ASC_API_KEY_JSON` and `APP_REVIEW_PLAY_SERVICE_ACCOUNT_JSON`
   (`backend/services/app_review_config_lifecycle.py:56-60`), plus Firestore write on `app_review_config/*`. The `apid`
   service that serves S2 needs accessor on `APP_REVIEW_CONFIG_SUBMISSION_TOKEN` only. No new secret.
3. **Scheduler.** Each job's Scheduler entry invokes its own Cloud Run job through a per-job invoker binding, as
   `messaging-maintenance-hourly` does (`backend/deploy/scheduler/jobs.yaml:127-145`).

## Why

`maintd` jobs run as their own identities (SW-D5). Python's routes share the backend runtime identity and one OIDC invoker.

## Done check

`gcloud ... get-iam-policy` readback on each named resource shows exactly the listed bindings, recorded as `INSTALLED:`
receipts on the Slice issue.
