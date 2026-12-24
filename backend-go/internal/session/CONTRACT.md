# Session log contract

Contract commit `c7e1d1bbd0de6f860a3411e7d89d52e79fe7f279`.

Capture seconds are binary64. The receipt is `bp_go_<chunk key>`. Audio and
chunk identity are scoped to the authenticated owner. A silent chunk carries
no session or compute route. Results use the batch worker speech payload.

## Runtime binding

Workerd installs session-log routes when the authenticated sync edge and
workerd share `GO_BATCH_SESSION_EDGE_KEY`. The edge uses the existing
`GO_BATCH_WORKERD_URL` and `GO_BATCH_WORKERD_AUDIENCE` workload route and
issues a short-lived owner assertion for the UID authenticated by the phone
endpoint. A pin is written only after an authenticated request to the session
readiness route succeeds. The sync edge looks up a pin once for a UID listed
in GO_BATCH_SESSION_UID_ALLOWLIST. Other uploads have zero extra pin reads.
Production Step 0 accepts exactly one configured UID. Before a cohort upload
reads the pin, the sync edge reserves one of 500 per-owner slots in shared
Redis for the UTC date. Retries consume slots and a failed pin read keeps its
slot. Exhaustion or a Redis error returns the retryable sync response before
reading the pin. The separate operator handoff allowance covers operator reads
outside upload admission.

Keep Go-owned UIDs listed while transport is paused. Existing pins still
fence Python admission, and retries receive the retryable sync response until
Go is reachable again. Complete custody handback before removing a UID.
The existing batch GPU plane uses `GO_BATCH_COMPUTE_AUDIENCE` and
`GO_BATCH_COMPUTE_SUBJECT`.

The edge splits decoded audio into requests capped at 156 MiB. Each request
can include the full set of chunk keys as `chunk_keys` to append to the same
upload handle. Workerd verifies that the request's chunks belong to that set.
The handle uses the sorted, unique keys and the edge returns it after every
request has a receipt. Replaying a part reuses the committed chunks.
Only external uploads may supply `content_id` or nonempty `chunk_keys`.
An external upload may list `covered_keys`, a subset of `chunk_keys` naming
chunks workerd already holds whose samples the edge proved it repeats, with
`engine_epoch`; it then may carry no chunk of its own. Only transcribed chunks
can be covered, and each must still be held at commit. Workerd must not
already have any of the upload's own chunks. Otherwise the admission is
refused with `covered_changed`.
`POST /internal/batch/session-repeats` lists the held chunks a unit may repeat.
A retry whose receipt exists gets that receipt's pieces instead (key, capture
and whether each is finished), so the edge can cut it the same way without any
stored audio. Its manifest cannot change.
Native and WAL uploads must send their chunks and sealed evidence together
in one request. Manifest fields on record uploads return HTTP 422.

Use the GPU worker's artifact bucket and namespace for
`GO_BATCH_SESSION_BUCKET` and `GO_BATCH_SESSION_NAMESPACE`. Preflight needs `storage.buckets.get` to verify
a GCS Delete rule at age seven days for
`batch-pipeline/<namespace>/session-staging/` across all versions, without
other filters. Failed admission leaves deterministic generations intact
because another request may share them. The lifecycle rule cleans up
abandoned generations and the source audio of settled chunks. Vendor routes use the
configured managed Modulate or Soniox credential. Summary wakes reuse the
sync enrichment handler and its full Cloud Tasks queue name, handler and
invoker at `GO_BATCH_SESSION_SUMMARY_QUEUE`, `GO_BATCH_SESSION_SUMMARY_HANDLER`
and `GO_BATCH_SESSION_SUMMARY_INVOKER`.

Without a usable conversation ID, a chunk may join an open session of the same
owner, kind and journal generation within a two-minute capture gap. Every chunk
in that session must match its source, client device ID, lock state and clock
trust. A guessed time (`untrusted_capture`) ignores any conversation ID and
requires the same nonempty `recovery_id` on every piece of the recovered file.
Old edges may omit it. Their guessed chunks are accepted separately.

Among compatible sessions the nearest interval wins, with the session ID
resolving ties. Previously acknowledged chunks retain their session, including
in older mixed recordings. Deleted intervals still fence replays. The first publication with the
Platform session transaction uses the placeholder version as a precondition.
A version conflict or an ambiguous commit reads the current conversation so
a retry preserves intervening edits.

A conversation can stop taking new speech while its session is open: it was
merged into another conversation, or its owner shared, starred, renamed,
foldered or corrected it. The publication transaction reads that state, so it
cannot race the change. Chunks that conversation has not shown move to a
successor session, which publishes a new private conversation. The first session
is closed (`sessions.closed_at`) and takes no more chunks. Chunks that settle
into it later move to the same successor. A live recording still receives the
batch version of its own words. If the surviving conversation of a merge is
gone, the session is deleted as before.

### Server-held backfill

The [journal range protocol](../../../backend/docs/listen_pusher_pipeline/changes/2026-12-02-pendant-journal-prototype.md)
and [serving rules](../../../backend/docs/listen_pusher_pipeline/changes/2026-12-03-pendant-journal-serving.md)
retain original custody until the worker verifies the admission receipt. The
[Go admission fences](../../../backend/docs/listen_pusher_pipeline/changes/2026-12-04-go-session-admission-fences.md)
still apply to the complete manifest. The [backfill handoff](../../../backend/docs/listen_pusher_pipeline/changes/2026-12-18-go-backfill-receipts.md)
uses the dispatch or derived hold content ID for replay after the responding
worker loses its lease. Journal generation zero is distinct from ordinary
uploads. Never fold these sessions together by capture gap.
