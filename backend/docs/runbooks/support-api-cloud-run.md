# Internal support API on Cloud Run (`omi-support-api`)

`omi-support-api` serves the support operator commands of
[support-operator-cli.md](support-operator-cli.md) over HTTP for the support bot,
so `ENCRYPTION_SECRET` and operator data-plane access stay inside GCP. The bot
host never holds the secret or a key; it calls this service with its own Google
identity and gets structured results back.

It is a separate FastAPI app (`backend/support_api.py`, routes in
`backend/routers/support_ops.py`) in the ordinary backend image. `main.py` never
mounts these routes, so none of them is reachable on the public API. The
Firebase-authenticated read-only harness (`/v1/support/lookup`, `/v1/support/trace`
on the public backend, [support-harness.md](support-harness.md)) is unchanged.

## Access model

| Layer | Control |
| --- | --- |
| Network | Cloud Run `--no-allow-unauthenticated`; `--ingress all` is fine because IAM rejects anonymous calls at the front end |
| IAM | `roles/run.invoker` on this service only for `support-operator@based-hardware.iam.gserviceaccount.com` |
| In process | Every route except `/v1/support/health` re-verifies the Google OIDC ID token: audience `SUPPORT_API_AUDIENCE`, Google issuer, verified email in `SUPPORT_API_ALLOWED_CALLERS`. Missing audience config answers 503 |
| Attribution | Headers `X-Support-Ticket`, `X-Support-Actor` (the human who asked, for example `Name (telegram:ID)`), `X-Support-Reason` (one line, no customer content) and optionally `X-Support-Agent` (default `omi-support-bot`). Values may be percent-encoded UTF-8 |
| Audit | `support_actions/{id}` is written with ticket, actor, agent, verified caller, reason, command, argument digest and content-free attributes **before** any customer read or write. If that write fails the request answers 503 and does nothing |
| Writes | Dry run unless the body says `"apply": true`. Applied hold release, credit grant or revoke, and DSAR export also need `approval_id` (the recorded approval); DSAR also needs `approval_note_id` (the Intercom note) |

## Endpoints

All live under `/v1/support`. Responses are the same structures `omi-support-ops` prints,
with `action_id` and `apply` added.

| Method and path | Shared handler | Notes |
| --- | --- | --- |
| `GET /health` | | No auth; `{"status","service","release_sha"}` |
| `GET /account/resolve?email=` | | One exact email to uid; the audit stores only the argument digest |
| `GET /account/{uid}` | `account summary` | Plus this month's transcription use and fair-use stage, credit grants, and 30-day conversation health from one field-masked query of at most 201 documents (`truncated` says when the cap was hit) |
| `GET /trace/{uid}?from=&to=` | trace projection | Window at most 7 days, at most 50 rows |
| `GET /conversation/{uid}/{conversation_id}?customer_consent=true` | `database.conversations.get_conversation` | Refused with 403 without `customer_consent=true`. Reads and decrypts one conversation; returns metadata, the structured summary and up to 2000 transcript segments. The audit records `conversation show` with the conversation id and `customer_consent: true` |
| `GET /holds[?all=true]`, `GET /holds/{uid}` | `hold list`, `hold status` | |
| `POST /session-staging/sweep` | `hold sweep` | Requires `{"apply":true}`. Returns only counts. See [daily sweep](#daily-session-staging-sweep). |
| `POST /holds/{uid}/place` | `hold place` | Body `{"review_by": "YYYY-MM-DD", "apply": false}`; adds protection, so no approval is required. Also sets a GCS temporary hold on the account's batch staging objects (see below) |
| `POST /holds/{uid}/release` | `hold release` | Body `{"apply": true, "approval_id": "..."}`; clears only the staging holds this hold set |
| `GET /retention/{uid}?conversation=&month=` | `retention check` | One of the two filters is required |
| `GET /credits/{uid}` | `transcription-credit status` | Needs `OMI_ENV_STAGE=prod` for the parked-batch scan |
| `POST /credits/{uid}/grant` | `transcription-credit grant` | Body `{"hours"\|"seconds", "expires_days", "allow_partial", "apply", "approval_id"}` |
| `POST /credits/{uid}/revoke` | `transcription-credit revoke` | Body `{"grant_id", "apply", "approval_id"}` |
| `GET /early-recordings/{uid}` | `early-recordings status` | How many recordings are closed or opened |
| `POST /early-recordings/{uid}/open` | `early-recordings open` | Body `{"recordings": [ids], "sha256", "apply", "approval_id"}`. Opens the listed recordings, after Support checked that they are the owner's. The dry run returns `sha256`; the applied call must send the same one |
| `POST /early-recordings/{uid}/undo` | `early-recordings undo` | Body `{"apply"}`; closes the same recordings again, so no approval is required |
| `GET /uploads/{uid}` | `uploads status` | [Receipt counts and UTC dates](support-operator-cli.md#upload-status). Read only, requires `OMI_ENV_STAGE`. |
| `GET /held-uploads/{uid}` | `held_uploads.status` | The account's legacy (cap-hold) held uploads: job id, holds, remaining held seconds; at most 200 ledger rows |
| `POST /held-uploads/{uid}/cancel` | `held_uploads.cancel` | Body `{"job_ids": [...]}` or `{"all_legacy": true, "expected_count": N}`, plus `apply`, `approval_id`. Approver-gated exception (David Zhang, 2026-12-09): support admins approve; refused while the account has an active legal hold; runs the owner's own cancel (`owner_cancel.cancel_owner_upload`, legacy store) under the account destructive-operation gate and the `SYNC_JOB_OWNER_CANCEL_ENABLED` kill switch |
| `POST /dsar/{uid}/export` | `dsar export` | Body `{"approval_note_id", "audio", "url_days", "apply", "approval_id"}`; applied, it returns the object, `zip_sha256` and a V4 signed URL valid for `url_days` (at most 7). The bot wraps that URL in a self-expiring secret link. Refused (409) unless the default, customer and data-plane Firestore clients target `based-hardware` / `omi-uc1` and `REDIS_DB_HOST` / `REDIS_DB_PORT` target production shared Redis |

Errors: 401 bad token, 403 caller not allowed or no consent, 422 missing operator
context, approval or bad input, 409 the shared handler refused (its message is
content-free), 503 audit or configuration unavailable, 500 anything else (detail
carries only `action_id`; the audit document has the error type).

The applied `early-recordings open` is always refused (409) until the rule for proving that a
recording is the owner's own is approved.

## Legal holds and the staging bucket

`gs://based-hardware-batch-pipeline-staging` no longer deletes the whole bucket
at day 60: since 2026-12-09 objects move to COLDLINE at day 60 (STANDARD/REGIONAL,
at least 128 KiB), but `session-staging/` keeps its 7-day Delete, and pipeline
cleanup and erasure still delete objects
(`deploy/storage-lifecycle/retention_contract.json`). Batch cleanup reads the
active holds and skips a held account's objects and receipts (SCA-8001, re-dated a
day at a time, `cleanup_hold=legal_hold`), but the lifecycle rules and other
deleters do not read Firestore holds. `hold place` therefore also sets `temporary_hold` and
`legal_hold_owner=support_legal_hold`, `legal_hold_uid`, `legal_hold_ticket`,
`legal_hold_placed_at`, `legal_hold_prior_temporary_hold` via paginated listing
(no 50,000-object cap) across the account's batch staging prefixes
(`batch-pipeline/<ns>/session-staging/owners/<sha256(uid)>/` and
`batch-pipeline/<ns>/owners/<sha256(uid)>/`, both namespaces) and temporal sync
prefixes (`syncing/<uid>/`, `_incident-hold-1022/syncing/<uid>/`, `imports/<uid>/`
and `/tmp/<uid>_` in `BUCKET_TEMPORAL_SYNC_LOCAL` / `syncing-local`, prioritizing
objects with `custom_time` set before `session-staging/`, then remaining objects).
`syncing-local` keeps versions: a delete without a generation only hides a file, and
the age rule erases the hidden version later. `place` and `release` therefore also
cover hidden versions that have a `custom_time`. The
account-wipe path already treats those markers as a protected legal hold.
`hold release` clears only objects carrying this marker for this uid and restores
an operational temporary hold that was there before.

- **Backfill existing holds.** For each active uid from `GET /holds`, an authorized
  operator can rerun `POST /holds/{uid}/place` with `apply: true` and the
  **existing** `review_by` date. Omitting it resets review to 180 days.
  Escalate missing or overdue dates for review. Never roll them forward automatically.
- **New objects.** Chat voice messages (`/tmp/<uid>_` and `syncing/<uid>/`) and import
  archives (`imports/<uid>/`) protect themselves: the upload and the delete both check
  the hold (`utils/other/temporary_files.py`). If the hold cannot be read, the file gets
  `owner_check=pending` and a `custom_time` seven days ahead, and nothing is erased
  meanwhile. Watch `omi_temporary_files_total{reason}`: `unverified` and `unprotected`
  should stay near zero. An external operations job checks pending marks
  and protects new objects for active holds every six hours. If it is unavailable,
  cover session staging with the sweep below once enabled. For any uncovered
  prefixes, repeat the backfill before day 6 of new staging.
- A partial failure or a capped scan answers 409 after the account hold is
  written; re-run the same call. `release` can be re-run after the account hold
  is already released, to finish clearing staging markers.

## Daily session staging sweep

The [session staging change note](../listen_pusher_pipeline/changes/2026-12-22-session-staging-holds.md)
describes the gap after placement and links the coverage and recovery tests.

The private support API pages through all hold documents and both live
session-staging namespaces. It skips existing temporary holds and reports
conflicting ownership on an unprotected object as a failure. It never calls
`place`, changes review dates, writes events or scans temporal sync. Normal
approved `release` also clears the sweep's marks.

The response and audit summary contain `held` (active accounts scanned),
`newly_marked` (acknowledged additions before any rollback) and `failed`
(patch or scan errors, invalid authority, or unresolved recovery). A partial
run returns 503 with counts under `detail`. A 200 requires a completed audit
and zero failures. Only explicit apply is accepted, so a dry run cannot
produce a success receipt.

An internal `support_staging_pending` row records the owner and audit reference
before marking. Each addition carries a unique `legal_hold_sweep` attempt and
generation alongside the usual ownership metadata. On release during a scan,
the service re-lists and clears just those additions, including an update
whose reply was lost. Updates require the listed generation and metageneration.
Sweep rollback and operator release hold the account deletion gate for each
batch of storage updates. If placement encounters a busy gate, retry placement
after cleanup finishes. If placement wins, cleanup leaves the marks intact.
Do not retry an old release against a new hold.
An unavailable authority or failed cleanup retains the recovery row for retry,
including for inactive owners. A still-started audit blocks recovery of its
own attempt for two hours to allow the one-hour service request to finish.

### Activation by Release and Support

1. Confirm the scope of the six-hour operations job with its owner. If it
   covers session staging, coordinate a handoff before enabling this sweep.
   Preserve its other prefixes and pending-mark checks. List Cloud Scheduler jobs in every
   project region (`gcloud scheduler jobs list --project based-hardware --location REGION`),
   inspect HTTP targets and existing support VM crontabs, systemd timers and
   bot schedules for session staging or hold backfills. Check the monitoring
   host too. Reconcile or replace duplicates before enabling one writer.
2. Verify the serving revision, database and staging bucket above. The Dec 10
   receipt lists datastore access, staging viewer and `legalHoldObjectUpdate`
   for the service. The VM uses the existing support-operator identity.
   Confirm the independent operations host has read-only Cloud Run request log
   access and can file private Omi tickets. Refer **any** missing permission to
   David before granting it. Neither script grants permissions.
3. Install the reviewed scripts on their respective hosts. On the support VM
   set `OMI_SUPPORT_API_URL` to the verified service URL without a trailing
   slash and `SUPPORT_SWEEP_ACTOR` to the approving operator. The writer defaults
   to the attached GCE identity. If the VM uses a different token broker,
   set `SUPPORT_ID_TOKEN_HELPER` to the approved executable that accepts
   the audience as its sole argument and prints the ID token. On a **separate**
   monitored cron host set `MULTICA_CLI_PATH`, `SUPPORT_PROJECT_ID` and
   `SUPPORT_OWNER_ID` to the authenticated CLI executable, Omi project UUID
   and designated incident owner UUID. Use Python 3.11+, gcloud and the CLI
   with client-key support. Ensure cron receives the settings and PATH.
4. Test in an isolated environment first. Confirm the monitor can file a test
   ticket, then exercise a successful sweep. After approval install these
   entries in **UTC** on their respective hosts (adjust installation paths).
   The jobs are inert until installed. Route cron errors including CLI
   failures to the on-call mailbox and monitor the watchdog host separately.

```cron
# Support VM
0 3 * * * /opt/omi/backend/scripts/support/run_staging_sweep.sh
# Independent operations host
*/15 * * * * python3 /opt/omi/backend/scripts/support/monitor_staging_sweep.py
```

### Readback and recovery

Run the monitor command to see `last_success` and `current`. It reads seven
days of Cloud Run request timestamps and status codes for this POST. The
timestamp is the start of the latest successful request. A missing receipt
returns null. At 04:00 UTC a success since 03:00 is due. A success at least
24 hours old or followed by a failure is never shown as current. The monitor
opens a high-priority Multica ticket for non-200s, missing runs (including
no history), or unavailable logs. Client keys deduplicate each reason per
UTC day. The monitor is live ticket automation, including manual executions.

On failure check the private audit and scheduler, correct the fault and
rerun the VM command. Confirm 200, `failed=0` and a fresh receipt. Never
remove recovery rows, clear marks by hand or release an account to retry.
Keep owner identifiers out of tickets. To roll back, disable the writer,
finish outstanding recovery before reverting the revision and coordinate
manual coverage with Support. Leave monitoring on until coverage transfers.

## Runtime identity and environment

Run the service as its own service account (for example
`omi-support-api@based-hardware.iam.gserviceaccount.com`). It needs what the
operator CLI needs and nothing more:

- Firestore read/write on the production database (`roles/datastore.user`).
- Firebase Auth user lookup by email (`roles/firebaseauth.viewer`).
- Object read (`roles/storage.objectViewer`) on the buckets DSAR export and
  the retention check read: `omi-private-cloud-sync`, `memories-recordings`,
  `omi-audio-canonical-uc1` and `omi-audio-derived-uc1`.
- Object create and read on `based-hardware-privacy-exports`
  (`roles/storage.objectCreator` + `roles/storage.objectViewer`). DSAR export
  uploads the zip there, and the V4 URL it signs can only read what its signer
  can read, so without object read every download link answers 403.
- Object list, read, and metadata update on
  `based-hardware-batch-pipeline-staging` and `syncing-local`
  (`roles/storage.objectViewer` plus a custom role with only
  `storage.objects.update`): scanning owner staging and temporal sync prefixes
  and setting/clearing legal-hold temporary holds. No delete there.
- Object delete (a custom role with only `storage.objects.delete`) on
  `omi-private-cloud-sync`: the held-upload cancel's eraser removes the fenced
  holds' audio under `chunks/{uid}/cap-held/` and the upload's unlinked
  originals from that bucket, and nowhere else.
- `roles/iam.serviceAccountTokenCreator` on itself, so DSAR export can sign the
  V4 URL through IAM `signBlob`. No JSON key is ever created.
- `roles/secretmanager.secretAccessor` on the `ENCRYPTION_SECRET` secret only.

| Variable | Value |
| --- | --- |
| `GOOGLE_CLOUD_PROJECT` | `based-hardware` |
| `OMI_CUSTOMER_DATA_PROJECT` | `based-hardware` |
| `OMI_FIRESTORE_DATA_PLANE_PROJECT` | `based-hardware` |
| `FIRESTORE_DATABASE_ID` | `omi-uc1` |
| `OMI_ENV_STAGE` | `prod` |
| `BUCKET_BATCH_PIPELINE` | `based-hardware-batch-pipeline-staging` |
| `BUCKET_TEMPORAL_SYNC_LOCAL` | `syncing-local` |
| `BUCKET_PRIVATE_CLOUD_SYNC` | `omi-private-cloud-sync` |
| `BUCKET_MEMORIES_RECORDINGS` | `memories-recordings` |
| `BUCKET_AUDIO_CANONICAL_REGIONAL` | `omi-audio-canonical-uc1` (no default: unset, the retention check skips this bucket) |
| `BUCKET_AUDIO_DERIVED` | `omi-audio-derived-uc1` (no default: unset, the retention check skips this bucket) |
| `SYNC_JOB_OWNER_CANCEL_ENABLED` | as on `backend` (the owner-cancel kill switch; off refuses held-upload cancels) |
| `SUPPORT_API_AUDIENCE` | the service URL (`https://omi-support-api-<hash>-uc.a.run.app`), read after the first deploy |
| `SUPPORT_API_ALLOWED_CALLERS` | `support-operator@based-hardware.iam.gserviceaccount.com` |
| `OMI_BACKEND_RELEASE_SHA` | the source commit of the image |
| `ENCRYPTION_SECRET` | Secret Manager reference, never a literal |

## Deploy

Production changes go through the release owner (an issue in `Release: Omi prod`).
The commands below are what that release runs; do not run them ad hoc. Use the image
digest the current `backend` revision serves, so the support API runs reviewed code,
and only once that image's release SHA contains this service
(`git merge-base --is-ancestor <support-api merge commit> <release_sha>`). The
deployer needs `roles/iam.serviceAccountUser` (actAs) on the runtime service account.

```bash
REGION=us-central1
IMAGE=$(gcloud run services describe backend --region "$REGION" --project based-hardware \
  --format='value(spec.template.spec.containers[0].image)')
OWNER_CANCEL=<value of SYNC_JOB_OWNER_CANCEL_ENABLED on backend>

gcloud run deploy omi-support-api \
  --project based-hardware --region "$REGION" \
  --image "$IMAGE" \
  --service-account omi-support-api@based-hardware.iam.gserviceaccount.com \
  --no-allow-unauthenticated \
  --command python --args=-m,uvicorn,support_api:app,--host,0.0.0.0,--port,8080 \
  --cpu 1 --memory 2Gi --concurrency 4 --timeout 3600 \
  --min-instances 0 --max-instances 2 \
  --set-env-vars "GOOGLE_CLOUD_PROJECT=based-hardware,OMI_CUSTOMER_DATA_PROJECT=based-hardware,OMI_FIRESTORE_DATA_PLANE_PROJECT=based-hardware,FIRESTORE_DATABASE_ID=omi-uc1,OMI_ENV_STAGE=prod,BUCKET_BATCH_PIPELINE=based-hardware-batch-pipeline-staging,BUCKET_TEMPORAL_SYNC_LOCAL=syncing-local,BUCKET_PRIVATE_CLOUD_SYNC=omi-private-cloud-sync,BUCKET_MEMORIES_RECORDINGS=memories-recordings,BUCKET_AUDIO_CANONICAL_REGIONAL=omi-audio-canonical-uc1,BUCKET_AUDIO_DERIVED=omi-audio-derived-uc1,SYNC_JOB_OWNER_CANCEL_ENABLED=$OWNER_CANCEL,SUPPORT_API_ALLOWED_CALLERS=support-operator@based-hardware.iam.gserviceaccount.com,OMI_BACKEND_RELEASE_SHA=<sha>" \
  --set-secrets "ENCRYPTION_SECRET=ENCRYPTION_SECRET:latest"

URL=$(gcloud run services describe omi-support-api --region "$REGION" --project based-hardware --format='value(status.url)')
gcloud run services update omi-support-api --region "$REGION" --project based-hardware \
  --update-env-vars "SUPPORT_API_AUDIENCE=$URL"

gcloud run services add-iam-policy-binding omi-support-api \
  --project based-hardware --region "$REGION" \
  --member serviceAccount:support-operator@based-hardware.iam.gserviceaccount.com \
  --role roles/run.invoker
```

`--timeout 3600` and the 2 GiB memory are for DSAR exports, which spool the zip to
the instance's in-memory disk. For a large account use the separate job below.
Until `SUPPORT_API_AUDIENCE` is set, every operator route answers
503 (fail closed).

## Prepare a large export privately

Use a separate Cloud Run job with the reviewed backend image pinned by digest.
Run `python -m scripts.support.dsar_job` with one task, zero retries and no
arguments. Use the same customer database, Redis, encryption and storage
configuration as the private service. Set `OMI_BACKEND_RELEASE_SHA` to the
verified image's full source commit. The job needs create and read access to
the private export bucket. It never signs URLs or sends data to a recipient.

Restrict the job spec and the approval secret to the approving operator.
Give the runner execution permission without overrides. Mount one immutable,
explicitly numbered secret version at `/var/run/dsar/approval.json`. Its JSON
must supply all of these fields.

- `ticket`, `uid`, unique `approval_id`, recorded `approval_note_id` and `actor`.
- `release` (the full commit), `issued_at` and `expires_at` (UTC epoch seconds,
  at most four hours apart).
- Explicit booleans for `audio`, `include_staging_audio` and `include_speech_profile`.

The approval file is the authorization. Never accept a caller-supplied file
or mutable secret alias. The first run claims the approval, including on
subsequent failure. Obtain a fresh approval for another attempt.

The job streams independent ZIP64 parts to
`gs://based-hardware-privacy-exports/{ticket}/private/{approval_id}/`.
It rotates at 14 GiB or before a member would exceed the 20 GiB ceiling.
The final part and parts preceding an unusually large file can be smaller.
Extract each into its own directory. Part 1 contains the account JSON.
Each part has its own checksums and the last README has the full notes.
The job caps inventory and audio members at 200,000 each. It rejects a sealed
input larger than 128 MiB, a single audio member over 19.75 GiB or a ZIP over
20 GiB. Allow memory for account metadata, inventory and one decrypted object.
Allow time for a full generation-pinned readback of each part.

Require the private `complete.json` receipt and matching successful
`support_actions` audit digest before considering delivery. Verify the listed
generations, sizes and SHA-256 values. Unknown omissions, incomplete data,
changed access and verification failures block completion. Treat all objects
without a verified receipt as private and unavailable for delivery. Leave
them to the existing export lifecycle. Delivery requires a separate review.

## Verify

```bash
TOKEN=$(gcloud auth print-identity-token \
  --impersonate-service-account support-operator@based-hardware.iam.gserviceaccount.com \
  --audiences "$URL" --include-email)
curl -sf -H "Authorization: Bearer $TOKEN" "$URL/v1/support/health"   # release_sha matches
curl -s -o /dev/null -w '%{http_code}\n' "$URL/v1/support/health"      # 403 from Cloud Run without a token
```

Then one dry-run read with a test ticket (`GET /v1/support/holds`) and confirm the
`support_actions` document has `principal` set to the caller and `outcome:
succeeded`. Record the serving revision on the release issue (`SERVING:` line).

## Rollback

- Bad revision: `gcloud run services update-traffic omi-support-api --region us-central1 --project based-hardware --to-revisions <previous>=100`.
- Stop all access at once: `gcloud run services remove-iam-policy-binding omi-support-api ... --member serviceAccount:support-operator@... --role roles/run.invoker`
  (the service then answers 403 to everyone), or `gcloud run services delete omi-support-api`.
- The operator CLI (`scripts/support/ops.py`) keeps working throughout; it is the fallback path.
