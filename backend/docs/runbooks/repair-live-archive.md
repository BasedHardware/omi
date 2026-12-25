# Recover an orphaned live archive

Release runs this once from the repository root with Bash, jq and gcloud.
Record a Firestore read budget first. Confirm the reviewed image, quiet readers,
finalizer and ordinary v3 sweep are serving. Verify the existing TTL is ACTIVE
before any write. If missing, use the existing `enable-pipeline-ledger-ttl`
release mode in `.github/workflows/gcp_backend.yml` and verify again.

```bash
gcloud firestore fields ttls list --project=based-hardware --database=omi-uc1 \
  --collection-group=pipeline_ledger --format=json |
  jq -e 'any(.[]; (.name | endswith("/pipeline_ledger/fields/expires_at")) and .ttlConfig.state=="ACTIVE")'
```

Use only approved pseudonymous picks from production. Each is
`YYYY-MM-DDTHH:MMZ:hhhhhhhhhhhhhhhh`, using the UTC minute of
`terminal_at` for dead letters or `live_archive_wait_started_at` for
completed timeouts and the first 16 lowercase hex characters of SHA-256
of the UTF-8 finalization job ID. Never export IDs, words, audio, credentials
or snapshots. Discovery reports only counts. A cap hit means incomplete
discovery. A pick must match exactly one job across both minute ranges.

## Run

The wrapper replaces the job from the single 100% serving backend-sync
revision, then starts it and waits. It streams the application container's
digest, env, secret references, service account and VPC settings, skipping
the metrics sidecar. One task, parallelism one, one hour, zero retries.
Serialize invocations. The default job command cannot mutate anything.
Use the single JSON stdout line from the matching Cloud Run execution.
Jobs have no HTTP request handler. The entry point silences SDK logging
and both process streams before importing backend code.

```bash
repair() { bash backend/scripts/run_live_archive_repair.sh "$@"; }
repair find --since 2026-12-24T00:00:00Z --max-reads 500
picks=(--pick "$PICK")  # repeat --pick for each approved selection
repair plan "${picks[@]}"
repair apply "${picks[@]}" --execute --approve "$PLAN_DIGEST"
# Wait for the quiet worker. Repeat the dry run if waiting.
repair settle "${picks[@]}"
repair settle "${picks[@]}" --execute --approve "$SETTLE_DIGEST"
# Only if reverting
repair undo "${picks[@]}"
repair undo "${picks[@]}" --execute --approve "$UNDO_DIGEST"
# 7 days after apply, or at once when the owner deletes the recording or one of its conversations
repair purge "${picks[@]}"
repair purge "${picks[@]}" --execute --approve "$PURGE_DIGEST"
# Remove the job after the operation, including on abandonment. Recreate via repair if needed.
gcloud run jobs delete backend-sync-live-archive --project=based-hardware --region=us-central1 --quiet
```

Use each dry run's `approval` for its matching action. Plan is dry apply.
The digest binds action, ordered picks, job, recording, eligible card and
ledger versions, `notes_to_write`, card decisions and the selected audio
generations and metadata. At most five picks per write. Reports
include numbered rows up to ten picks. Check every outcome. Stop on a
refusal or unexpected result. Replan changed rows and shared cards separately.
Reads, silence, missing bounds and uncovered seconds are counts or estimates,
never cost. Card intersections are upper bounds until recognition.

## Safety and retention

Discarded recordings, recordings with a deleted part and privacy
failures stop repair before payment. Live encrypted audio excludes sync copies, proven sync windows and
existing speech. Words crossing gaps are withheld. The original order, dates,
titles, notes and edits survive. Finished cards receive no work. Eligible
transcription failures receive only quiet processing, even on silence. Shared
failures wait for their other recording. No notifications, tasks or recap.

New lines never join an existing voice. The recognizer numbers voices from
zero on every call, so the script gives them the next free speaker numbers
across the recording and its conversations, in a scope of their own. Nobody
is named or marked as the user.

A recording with a part its owner deleted is refused as `deleted_part`, before
any audio is read: it has `deleted_spans`, or a claim of a deleted
conversation. The audio stays for the conversations that still use it.
`upload_size` means the audio is too large for one request. It refuses before
the claim and before payment.

A plain conversation without claims must already appear in the conversation
list. A recording without claims or a change in list or Home visibility
returns `would_add_item`. Discarded rows return `hidden`. Status and existing
notes stay intact. A plan with `notes_to_write=1` fills missing notes quietly
if speech exists. A saved notes result resumes without another call. Stop
and investigate `notes_uncertain` if only the notes intent was saved.

The recording claim commits with the intent before one Modulate request.
A claim without a result requires investigation. Never clear it. A staged
result can resume at matching versions without another request. The script
budgets before-images before dispatch and checks every actual payload and
row before commit. An unexpectedly large provider response can still leave
a paid claim held. Investigate privately.

The encrypted ledger is the recording child
`pipeline_ledger/live_archive_repair`. Its only clear field is `expires_at`.
The existing collection-group TTL deletes it asynchronously. Expiry is
30 days after repair and blocks undo immediately. Provisional claims expire
after 30 days too. Settle and undo never extend retention.

**Purge every repaired recording 7 days after its `apply`**, and at once when
we learn that its owner deleted it or one of its conversations. The ledger
holds the new words and the rows from before, so a deletion must reach it. The
30-day expiry is only the backstop. Purge removes the ledger and permanently
ends undo. It runs after settle or undo, after any such deletion, and in any
state once 7 days have passed. An owner's edit or privacy change doesn't stop
it. Only a legal hold does. `already_gone` means there is nothing left:
deleting the recording also removes its ledger.

The row marker survives purge, expiry and undo. Undo restores changed fields at verified versions, retaining
whole before-images only for cards the quiet worker can replace. It cannot
reverse spend or search indexing.

**Undo doesn't cover memories.** A released conversation can also gain
memories (SCA-10783). Settle reports `waiting` until they are written. Undo
then restores the conversation but leaves those memories. If undo has to
cover everything, undo before the quiet worker runs.

Conversation deletion sweeps children before and after parent deletion
(`database/conversations.py::delete_conversation`). Account deletion calls
`purge_user_subtree` with `database/_client.py::delete_collection_recursive`,
including missing parents. DSAR marks the child internal in
`services/users/data_export_registry.py`. Its iterator skips undeclared
export sections. Conversation reads, merge and v3 use parent fields and
named children. The ledger has no `admitted_at` or `stage` for pipeline
queries and is separate from the user's top-level pipeline rows.

## Access

* Release uses existing service/revision get, job create/get/update/run with
  overrides/delete, execution and operation reads, log reads, TTL listing,
  service-account act-as, image read and VPC attachment permissions. The
  precedent is `.github/scripts/run_go_batch_step0.sh`.
* backend-runtime uses Firestore entity get/list/create/update/delete and
  transactions, as in sync finalization and deletion
  (`database/conversation_finalization_jobs.py`, `database/conversations.py`).
  Cache invalidation uses the same Redis connection and Lua script as
  `database/conversation_epoch.py`.
* Private sync bucket object list/get already support `list_audio_chunks`
  and `download_audio_chunks_and_merge` in `utils/other/storage.py`.
  Secret Manager version access is inherited through backend-sync bindings
  in `deploy/runtime_env.yaml`. `utils/encryption.py` derives the per-user
  key from ENCRYPTION_SECRET for **all** ledgers. Existing outbound HTTPS
  and MODULATE_API_KEY serve `utils/stt/pre_recorded.py`. No grant, key
  export, bucket write or new provider is required.
