# Pending work and processing attention

Processing attention, pending-work projection and reprocess deduplication are
always active in every environment. Both GET endpoints retain `enabled: true`
for client compatibility. The default-on ops kill switch
`PROCESSING_ATTENTION_NON_RETRYABLE_EXPIRY_ENABLED` controls only new
read-time expiry writes; there are no PostHog calls. `HOME_STEP_PROJECTION` is an existing default-on
presentation kill switch shared with conversation list `home_step`. It also gates
`home_processing_today` in pending-work and its expanded candidate sources.
Off returns false, uses the legacy `status == processing` query and omits
`home_step`. Mobile, web conversation-gallery and macOS clients retain old Home placement until an enabled snapshot
explicitly confirms true; absent fields, 404s, read errors and account changes
restore old placement. There are no PostHog calls. Backend must ship before
clients can apply the new placement; the backend flag remains default-on.

The authenticated `/v1/pending-work` and `/v1/attention-items` GET responses
follow `.agent-scratch/pending-contract.md`. Seen/dismiss return 204. Unknown
items return 404 and non-retryable/stale items return 409 with
`{"state":"not_retryable"}`. Single retry accepts `Idempotency-Key` and returns
200 `{operation_id, state}`; keyed replay of a failed attempt includes
`state: failed`. Existing reprocess retains its Conversation response and
deduplicates only active work; it does not use attention's keyed replay policy.

An oversized v3 source gets one non-retryable `v3_size_quarantine` attention
item in the same transaction as its hold. A summary retry cannot repair an
oversized projection. Activity reads only timing, deletion and pending fields
from this source and retires the item when the recording lands or is removed.
A repeat hold preserves the owner's seen or dismissed choice.

Conversation dead-letter, conversation terminal state and deterministic
attention item creation share the existing fenced Firestore transaction.
Attention id hashes finalization revision, sync content revision and job id;
uid and conversation scope the item and retry claim collections. A terminal
minimum title is not a successful summary. Read-time reconciliation resolves
items whose owner disappeared, was soft deleted, or acquired an overview;
there is no sweep or migration of historical failures. Lazy expiry on either
GET marks unresolved class 11 `recovery_structure_unavailable` items inactive
at seven days from `created_at`, only when they remain non-retryable after
claim reconciliation and have no in-progress retry. Other failure reasons,
including `processing_failed`, `final_attempt_failed` and
`durable_attempts_exhausted`, do not expire even if their stored retryable flag
is false. Legacy naive timestamps are interpreted as UTC; ISO timestamps are
normalized to UTC. Invalid or missing timestamps are retained. The transaction
checks the exact observed item state and update time and rechecks the claim
before writing `expired_at` and `expiry_reason=non_retryable_ttl`. Concurrent
retry claims prevent stale expiry writes. Expiry retains the document and is
terminal: setting the switch to `false` never reactivates expired items. The
switch is declared in the runtime base and matching GKE chart env; change its
value there and recompose `backend/deploy/runtime_env.yaml` for rollback. Seen/dismiss writes
are immediately available to the next read. Concurrent resolution can appear
one read later. Claim status is read from the common claim ledger, including
claims made by the old reprocess endpoint.

The pending conversation response remains capped at 100. With the switch on,
three single-field candidate queries read `status in [processing, merging]`,
`home_transcription_deadline_at > now` and `summary_due_at > 0`, each initially
capped at 100. Duplicate ids, deleted/discarded, completed finalization and
dead-letter jobs are excluded. Stored unfinished jobs remain pending beyond
Home's presentation wait; this wait never completes a job. Live-owner and
stored-terminal exclusions may advance the candidate cursor to fill the page;
stale completed debt alone never triggers an unbounded history walk. Supplemental
queries use the default single-field index order (earliest due first).
No composite index or collection-group query is needed.

The badge scans at most 100 candidates from the active-item page and reads
at most two related documents per candidate, plus transactional reads for
expiry. GET attention-items reads the full active set.
Live capture, discarded/deleted, completed and dead-letter rows are excluded.
These queries use Firestore's default collection single-field indexes on
`conversations.status` and `processing_attention_items.active`; no composite
index or collection-group index is needed. Folder/date/list-page filters are
not involved. The pending projection's unseen count describes this bounded
window. GET attention-items and seen-all use the full active set. Retry All
scans at most 500 candidates and returns up to 100 active items to the batch selector.
The projection's windowed count is an addition to the shared contract. Sync duration is unchanged.

Flutter chooses the user's current **local recorded day**, using `started_at`
(or `created_at`), including recordings that cross midnight: after midnight they
move to Processing in Activity. A foreground civil-clock check and resume
recheck update both surfaces. Relay 9e09f1 (David, 2026-11-10 11:53Z) overrides the earlier failed Home UI:
**no failed conversation appears on any conversation Home surface**. Failed status, failed Home
projection and failed episode members appear only in Activity with retry, on any
day. Ledger entries keep the existing keyed retry; projected failures without a
ledger item use the existing fenced conversation reprocess endpoint. Activity
merges pending/episode members and loaded conversations, deduplicates ledger ids,
and lets a finished conversation override stale pending data. A retry failure
leaves the row and action available; success updates the shared conversation
provider and restores normal Home placement.

Pending conversation items now optionally echo `home_step` while the switch is
on, including `failed` for expired presentation waits. This keeps an unloaded old
job reachable in Activity without a new query or stored lifecycle state. Catch-up
and On the Way exclude these projected failures when the switch is confirmed on;
the raw pending view remains available to Activity. Off/failure restores the
previous consumers and failed Home placement.
Ready rows return to their recorded Home day. Search, folders, stars and selection retain exact matches except failed Home rows under this ruling. Queued work is labelled Transcribing, not Writing notes.

Limits: pending is a bounded window, not an all-history backlog. Loaded Home
conversations supplement Activity independently of the pending cap, so every
loaded row hidden for its date is available there. Episode-only composition debt
outside Home's loaded episode range and legacy empty completed rows without debt
stamps are not discovered by these candidate queries. Fetching all such history
requires a separate bounded/paged episode/debt API; no history scan is introduced.
Existing catching-up and On the Way consumers intentionally include server work
through note completion (including summary debt); their duration describes the
recording awaiting completion, not bytes remaining to transfer. Older clients
retain that broad interpretation; no released wire discriminator is changed.

Sync jobs remain Redis-owned. New jobs enter
a stage-scoped, per-user sorted set (latest 100 ids, 24h TTL); projection reads
at most 100 jobs, removing missing/terminal entries. Older jobs are not
backfilled. Redis indexing failure records fallback telemetry
and leaves the existing sync job usable through its normal status endpoint.
The projection's sync duration is zero because this job metadata does not
provide a reliable captured duration. Produced ids come from new_memories and
updated_memories when the job result is available.

Paid work remains synchronous, matching existing user reprocess behavior.
[Retry All](listen_pusher_pipeline/changes/2026-12-13-bounded-attention-recovery.md)
reserves up to five retryable items before executing any claims.
Only claimed operations appear in `operations`. The `remaining` count covers
retryable items beyond the batch within this read, so zero does not rule out
more items outside the scan window. The reserving request
updates the receipt with its results. Concurrent replays can see in-progress
claims and completed replays return the stored results without repeating work.

Batch workers continue after an individual processing error. Reprocess
concurrency losers return the currently persisted Conversation without
starting work or waiting. Once that attempt succeeds or fails, a later explicit
reprocess starts a new numbered attempt even when the input generation is
unchanged. The single active writer is shared across app_id selections: a
concurrent selection joins the first admitted writer to avoid competing
summary writes. A later selection runs normally after the writer finishes.

A generation's ledger holds one current attempt, its monotonically increasing
attempt counter, attempt history, and per-key mappings. A failed attempt is
eligible for a new attempt with a new key (or no key). Keys joining an active
attempt remain pinned to it after failure; replay never starts paid work.
Retry-all keys pin the same set of attempts. GET attention
reads current attempt status and keeps failed items retryable.

The lease is 1800 seconds (30 minutes), matching the existing sync run lock.
This exceeds the normal 1500-second durable processing request budget in
main.py by five minutes; the structure/prompt model calls use the foreground
60-second timeout. An expired in-progress lease can be replaced by a new
attempt. Expiry presumes an abandoned worker, rather than cancelling an
external provider request. Completion checks the current operation identity
transactionally so a late abandoned worker cannot change the newer attempt
or resolve its attention item. Keyed replay of an abandoned attempt reports
failed once another caller has reclaimed it.

No queue scheduling or priority changes are made.

Relay 714b03 expands the failed placement to web `/conversations` (an Activity tab in the gallery) and native macOS Conversations (the existing Memory hub Activity destination). Web `/home` remains its chat/tasks/goals destination. These clients also require explicit pending-work confirmation and restore previous placement after failed reads; missing/false fields disable placement. They retain server Home projections through list/detail/search reconciliation and retry. macOS supplements loaded rows with failures found only by search, clearing this supplement at account reset. All clients use their existing reprocess endpoint and shared state refresh. Native Activity filters these failures from the chronological spine to avoid duplicate rows. No second chat, new backend query, new flag or persisted job state is introduced.


## Notes-only attention clients (relay-cl1 94a9ed / David 4ddd04)

The separate backend ledger-kind change owns discovery and eligibility for
`conversation_notes_failed_with_outputs`: notes failed while tasks/events were
kept. Clients consume that kind from `GET /v1/attention-items`; they do not infer
it from `home_step=noise`, overview absence, title provenance or local metadata.
This leaves the backend's section-body/overview, banked receipt, live debt,
curation and revision guards authoritative. Ordinary noise is not attention.

The client contract requires `id`, `kind`, `conversation_id`, `retryable` and
`retry: {state, operation_id}`. Optional title/timing metadata enriches display.
The existing `conversation_summary_failed` kind remains supported. Unknown
kinds are display-only even if their wire `retryable` value is true. Mobile
bulk retry uses individual known-item calls whenever the ledger includes a
non-legacy kind, so it cannot retry a displayed unknown kind implicitly.

Mobile, web Activity and macOS Activity render the new kind under Needs attention
with Re-run notes. They POST `/v1/attention-items/{item_id}/retry`, never the
conversation reprocess endpoint for this kind. The backend owns the notes-only
side-effect guarantee. Accepted in-progress/succeeded retries remove the notes
item and suppress stale ledger/projected duplicates. Rejected 409, transport and
failed-operation results retain an actionable error row. A current failed
operation or a new ledger generation can surface again. Account changes fence
late responses. The clients do not alter saved tasks, events or their stores.

The existing pending-work confirmation still gates the new notes placement.
Off/missing/error confirmation hides it and restores previous Home placement;
legacy mobile attention behavior is retained. Web/macOS now also honor explicit
`noise` on Home under confirmed placement without turning noise into Activity
rows. No new flag, backend query, scheduler, inference or history scan is added.
Clients can land before the new kind: old ledgers decode normally and future
kinds remain readable without mutation. The backend must publish the new kind
before these previously hidden notes failures become discoverable.

## Automatic summary retry (SCA-6950)

A retryable summary failure gets one automatic retry in the background, so the
user does not have to press Retry. The default-on kill switch
`SUMMARY_AUTO_RETRY_ENABLED` stops both arming and the sweep when set false.

- **Arming.** The failure writer merges `users/{uid}/summary_auto_retry/{conversation_id}`
  with `due_at` = failure time + `SUMMARY_AUTO_RETRY_SETTLE_SECONDS` (1800). Legacy
  finalization dead letters arm inside the attention-item transaction
  (`processing_attention.create_in_transaction`), only for retryable items whose
  code is not `recovery_structure_unavailable`. v3 failures arm right after their
  commit: `begin_processing` (attempts exhausted), `fail_processing`, and outline
  failures from the projection commit. Transcription failures, backfill and
  historical rows are never armed. The arm is a hint. A lost arm only means no
  automatic retry.
- **Sweep.** The Scheduler job `summary-auto-retry-sweep` (every 15 minutes) POSTs
  `/v2/summary-auto-retry/sweep` on backend-sync (OIDC). Each pass reads at most
  25 armed rows through the collection-group `due_at <= now` page, ordered by
  `due_at` (index `summary_auto_retry_due_group_ascending`).
- **Claim transaction.** For each row, one transaction re-reads the conversation,
  the attention item, the user, the queue document and the daily budgets. It
  claims through `processing_attention.claim_in_transaction`, the same
  generation-fenced `processing_retry_claims` lease that Retry, retry-all and
  reprocess use. It then records `attempted_key`
  (`generation(row)|processing_hash(row)`), reserves budgets and clears `due_at`.
  Every product or stored-row skip also clears `due_at`; `skipped_not_due`
  (another pass took it) and `capped_global` (the pass stops) leave it due.
- **Run.** At most 6 claims run per pass, 3 at a time. Each runs through
  `pending_work.run_claimed_retry` with `first_party_only=True` (Omi notes only,
  no apps) and `automatic=True` under the 165 s reprocess budget. Nobody asked for
  this run, so a conversation that ended over 3 days ago gets no new tasks from it;
  a user's own Retry still creates them. The runner re-checks
  `owns_live_claim` before paid work. The summary retry is LLM-only and never
  requests transcription.
- **Caps.** Each input (finalization generation plus transcript content) gets one
  automatic attempt. Each owner gets `SUMMARY_AUTO_RETRY_OWNER_DAILY_CAP` (10) per
  UTC day, and the whole service `SUMMARY_AUTO_RETRY_GLOBAL_DAILY_CAP` (500). An
  owner cap defers the row to the next UTC day. The global cap stops the pass.
- **Races.** A live user claim defers the row by the settle delay. A user's Retry
  during an automatic attempt joins that operation instead of paying twice.
- **Never retried.** Deleted, discarded, locked, local or client-processed,
  non-Python-owned, historical, privacy-restricted, BYOK and deleting accounts.
  Also rows with an overview, rows without speech, rows whose audio is awaiting
  transcription, and arms older than 7 days.
- **Cleanup.** The queue document is deleted after a successful retry that was
  not re-armed, when its row is gone or resolved, when the conversation is
  deleted (`delete_conversation`), and with the account's recursive subtree purge.
  An account being deleted is re-checked immediately before each paid retry.
- **Observability.** `omi_summary_auto_retry_total{outcome}` counts the outcome
  of every row. `omi_summary_auto_retry_llm_tokens_total{model,kind}` meters the
  tokens of each retry; multiply by the rate card for spend. Each pass logs one
  count-only line, `event=summary_auto_retry_pass ...`.
- **Rollback.** Set `SUMMARY_AUTO_RETRY_ENABLED=false` on backend-sync and the
  backend runtimes, or pause the Scheduler job.
