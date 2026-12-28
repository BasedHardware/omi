# Conversation edits (gp-22)

This branch implements R1–R5 only. All five PATCH routes declare
`apix.EffectMutation` and remain unmounted. The design below records the
original lane plan, including future routes and wiring outside this port.
The adapter reads and renders within `docstore.FencedCommitTime` so a
concurrent edit cannot change the response. Independent tenant snapshots
use `docstore.ReadTenant`.

DESIGN: every mutating conversation route becomes one `docstore.Fenced` transaction that re-reads the row, its tombstone and its version, writes only the fields this unit owns with `UpdateAtVersion`, and records any work that outlives the request as a durable obligation document in that same commit, consumed by the runner that already owns it.

# conversations-write: edits, speaker assignment, visibility, delete

Lane `gp-22-conversations-write`, Wave 2 of the Go port swarm (2026-12-10). Stage 1: design only,
**revision 2** (resolves the independent custody review and the Captain Round 4 answers).
**No adapter or handler code is written until a custody reviewer accepts this revision and
`gp-21` Pass 2 (the `View` port) is merged** (brief, "Risk classes").

- Python read at `origin/main` `27e89f32a434a2118b38613f0d9fd05562c38cf1`. Every route line the brief
  cites from `85a89e28c9e` is unchanged at this commit.
- Branch base: `origin/go-port/integration` `7413ad0ec2d8` (Round 4).
- `gp-21-conversations-read`'s design merged in Round 4 (`527b3385c248`); its Pass 2 (the shared
  renderer, `requests/conversation-view.md`) is not merged. Its stored-shape table wins over any
  shape stated here; this note is re-checked against it when Pass 2 lands.
- `SECURITY-FINDING: count=0 (redacted — see private tracker SCA-8351)`.

## Route classification

| # | Route (Python `path:line`) | Class | Here |
| --- | --- | --- | --- |
| R1 | `PATCH /v1/conversations/{id}/title` `routers/conversations.py:1914` | single-field edit | slice 1 |
| R2 | `PATCH …/starred` `:3077` | single-field edit | slice 1 |
| R3 | `PATCH …/visibility` `:2873` | edit + Redis hint | slice 1 |
| R4 | `PATCH …/summary` `:2101` | edit (overview or one app result) | slice 1 |
| R5 | `PATCH …/events` `:2529` | array edit | slice 1 |
| R6 | `POST …/mutations` `routers/conversation_mutations.py:18` | revisioned idempotent edit | slice 4 (first in 4) |
| R7 | `PATCH …/segments/text` `:2120` | encrypted transcript overlay | slice 2 |
| R8 | `PATCH …/segments/{segment_idx}/assign` `:2789` | speaker assignment | slice 2 |
| R9 | `PATCH …/assign-speaker/{speaker_id}` `:2814` | speaker assignment | slice 2 |
| R10 | `PATCH …/segments/assign-bulk` `:2849` | speaker assignment | slice 2 |
| R11 | `PATCH …/recording-speakers` `routers/recording_speakers.py:57` | recording-wide speaker rename | slice 2 |
| R12 | `DELETE /v1/conversations/{id}` `:2156` | delete | slice 3 |
| R13 | `PATCH …/action-items` `:2549` | embedded array edit + standalone mirror | slice 4 |
| R14 | `PATCH …/action-items/{action_item_idx}` `:2637` | same | slice 4 |
| R15 | `DELETE …/action-items` `:2674` | same + vector delete | slice 4 |
| R16 | `DELETE …/calendar-event` `:1923` | single-field edit | slice 4 |
| R17 | `POST …/calendar-event` `:1961` | external read + edit + external write | slice 4 |
| R18 | `POST …/calendar-event/auto-link` `:2022` | same | slice 4 |
| R19 | `POST …/capture-group/separate` `:2086` | multi-row transaction | slice 4 |
| R20 | `POST /v1/conversations/merge` `:3532` | job admission | last |
| R21 | `POST …/share-email` `:2923` | paid external send | last, or not done |

Not this unit (subtract list has the evidence): `POST /v1/conversations` `:689`, `…/finalize` `:951`,
`…/finalization` `:1068`, `…/reprocess` `:1102`, `/topic` `:3144`, `/search` `:3258`, test-prompt
`:3490`, `…/summary/open` `:3573`, and both routes of `routers/conversation_tasks.py` (`:25`, `:45`).

## Python behaviour being replaced

The guard every route shares is `_get_valid_conversation_by_id` (`routers/conversations.py:303-327`):
404 when absent, soft-deleted (`database/conversations.py:1134`), or `recording` unless allowed; it
calls `paid_lock_recovery.heal_conversations` (a write in the read path, `:296-300`; a
`RecoveryUnavailable` from it is **503** "Saved conversation access could not be restored. Please
retry." via `_PaidLockRecoveryUnavailable`, `:291-293`), then 402 when `is_locked`. It reads outside
any transaction. The write that follows is a separate RPC.

Two post-commit effects ride on the database helpers, not on the routes, so the route bodies do not
show them: `_sync_conversation_search_index` (Typesense, `database/conversations.py:958-978`) and the
`@after_write('conversations')` decorator (`database/dream_dirty.py:32-62` → `dream_store.mark_dirty`,
`database/dream_store.py:101-143`). Both are fail-open and run after the Firestore write. Every route
that goes through `update_conversation` (R5, R13-R16) or `update_conversation_title` /
`update_conversation_summary` (R1, R4) has both; R2 and R3 (`set_conversation_starred` `:5996`,
`set_conversation_visibility` `:5931`) have neither.

| Route | Fields written (`users/{uid}/conversations/{id}` unless named) | Precondition and version check in Python | Started after the response or outside the commit | Firestore R/W, Python → Go (excl. the shared HTTP-gate read) |
| --- | --- | --- | --- | --- |
| R1 title | `structured.title`, `user_title`, `summary_due_at=null` (`database/conversations.py:3837-3847`) | valid-get, then a second plain `get` and a blind `update` (no transaction, no version) | Typesense convergence `_sync_conversation_search_index` (`:3846` → `:958`), in request, fail-open; dream dirty mark (`@after_write('conversations')` `:3836`, below); response re-reads the row | 3R 1W → 3R 2W (marker, tombstone, row; row + search intent; response rendered from the committed row) + dream cohort only: 2R 3W |
| R2 starred | `starred` (`:5996-5999`) | valid-get, blind `update` | response re-reads the row | 2R 1W → 3R 1W |
| R3 visibility | `visibility`, `owner_uid` (set or `DELETE_FIELD`) (`:5925-5933`) | valid-get, blind `update` | Redis `memories-visibility:{id}` (SET EX 86400 / DEL) and set `public-memories` (SADD / SREM) (`database/redis_db.py:579-627`), after the Firestore write, not atomic with it | 1R 1W → 3R 1W; 1-2 Redis ops both |
| R4 summary | overview path: `structured.overview`, `structured.sections` deleted, `updated_at`, and `cleared_native_visibility` (`database/conversation_processing_result.py:11-18`: `v3_native_manual_notes_visibility=null`, `v3_notes_written=false`, `summary_covers_through=null`, only when the new text is blank and the row has native visibility) (`:3850-3910`); app path: the whole `apps_results` array with one entry's `content` replaced, `updated_at` | one transaction (read + update); valid-get before it | Typesense on the overview path only (`:3907-3908`); dream dirty mark on every return (`:3849`, `after_write` fires on any result but `False`, so also on `not_found`/`app_result_*`) | 2R 1W → 3R 1W (app path) or 3R 2W (overview: + search intent) + dream cohort only: 2R 3W |
| R5 events | `structured.events`, `user_events_revision` (`:4729`, field name `:165`) | valid-get, then `update_conversation` (`:3572`): plain get + update, last-update-time precondition only when visibility, transcript or audio fields change, so **not** for this patch | Typesense, because root `structured` is in `_SEARCH_INDEXED_FIELD_ROOTS` (`:173`, checked `:3613-3614`); `invalidate_people_stats_cache` (`:3612`); dream dirty mark (`@after_write('conversations')` `:3571`) | 2R 1W → 3R 2W (+ search intent) + dream cohort only: 2R 3W |
| R6 mutations | `structured.title`/`user_title`/`summary_due_at` or `starred`; receipt `…/mutation_receipts/{sha256(client_mutation_id)}` (`database/conversation_mutations.py:109-259`) | one transaction: receipt + row; base revision = row `update_time` compared at microsecond precision (`conversation_revisions.py`); conflict receipts are durable | receipt read back after commit (`:233`) | 3R 1-2W → 4R 1-2W, read-back removed (Departure CW-6) |
| R7 segment text | encrypted correction overlay and journal (`database/review_transcript_changes.py:273`) | up to 3 optimistic attempts; `deleted`, `is_locked`, moved-corrections checks inside | none found after the response | ≥2R 1-3W → same, one transaction |
| R8-R10 assign | transcript speaker fields, provenance, evidence, `users/{uid}/speaker_learning_jobs/{id}` ledger, ignored-voice markers (`database/conversations.py:5133`, `utils/speaker_assignment_teaching.py:24-108`, `utils/ignored_voice_markers.py:23,88`) | one transaction for the assignment; markers written after it; 503 while the account gate is held (`:2747-2753`) | `BackgroundTasks`: `delete_speech_profile_blob` per removed sample, then `run_authorized_person_learning` / `run_authorized_owner_learning` (`utils/speaker_assignment_teaching.py:84-108`); analytics event | not counted here: slice 2 re-derives it from the transaction body |
| R11 recording speakers | as R8 across every member of the recording (`utils/recording_speakers.py:148`) | per-member transactions; 409 `stale_speaker`; 413 budget | same background work | slice 2 |
| R12 delete | see "Delete" | tombstone + `expected_exists` re-check in transaction | audio purge in `BackgroundTasks` | see "Delete" |
| R13-R15 action items | `structured.action_items`, `user_action_items_revision` (`:4738`); then the standalone `users/{uid}/action_items/*` rows matched by description or `target_task_id` | valid-get + `update_conversation` (no precondition); the mirror is a second, fail-open phase (`:2586-2634`, `:2663-2669`, `:2688-2710`) | reminder data message `sync_action_item_reminder`, Pinecone `delete_action_item_vector` | 2R 1W + N mirror → 3R + N in one commit |
| R16 unlink | `calendar_event=null` via `update_conversation` | valid-get, plain update | Typesense if indexed | 2R 1W → 3R 1W |
| R17-R18 link | `calendar_event` | valid-get; Google Calendar GET (and token refresh, which writes the integration document); then `update_conversation` | Google Calendar GET + PATCH of the event description (`utils/conversations/calendar_linking.py:293`), in request, fail-open | slice 4 |
| R19 separate | `capture_group`, exclusions on this row and the remaining members (`database/capture_groups.py:265`) | one transaction | none | 1+M R, ≤1+M W → same plus marker and tombstone |
| R20 merge | job in `conversation_finalization_jobs`, sources `status=merging`, `merge_job_id` (`database/conversation_merge_jobs.py:44-104`) | one transaction reading the deletion marker, every source and its tombstone | `BackgroundTasks` runs the job (`routers/conversations.py:3563`); recovery owns a lost run | 2+2N R, 1+N W → same, fast-path run dropped |
| R21 share email | `share_email_in_flight.*`, `share_email_sent_to`, visibility publish/rollback (`database/conversations.py:5840-5994`); Redis `share_email_quota:{uid}:{yyyymmdd}` (`utils/conversations/share_email.py:270`) | claim transaction; publish with last-update-time CAS | one email send per request (paid, external) | last slice |

Production configuration that decides behaviour, and what I could not read: the prod values of
`LEGAL_HOLD_DEFER_SINGLE_DELETE` (default true, `routers/conversations.py:2286`), `CONVERSATION_PARKED_TERMINAL_STATUS_ENABLED`
(default off, `config/parked_conversations.py`), `RECORDING_SPEAKER_RENAME_ENABLED` (default on,
`config/recording_speakers.py:13`), `BUCKET_CANONICAL_AUDIO`, and whether conversation-erasure dispatch
is configured (`utils/cloud_tasks.py:282`), and the Dream cohort settings (`DREAM_AGENT_ENABLED`,
`DREAM_AGENT_ELIGIBILITY`, `DREAM_AGENT_PAID_PERCENT`, `config/dream_agent.py`), which decide whether the
dirty mark costs anything. No prod values file for them is in the repository and this
lane reads no production configuration. The delete design below needs the last one to be true in the
serving environment; the mount file refuses to mount R12 otherwise (see "Decision").

## The writer model

Who writes a conversation document, which fields, and the conflict rule. Field groups are
`internal/adapters/conversations/sync_field_mask.json`'s.

| Writer | Fields it may write | How it decides a conflict |
| --- | --- | --- |
| **This unit** | `structured.title`, `user_title`, `summary_due_at` (R1, R6); `starred` (R2, R6); `visibility`, `owner_uid` (R3, R21); `structured.overview`, `structured.sections` (delete), `updated_at`, and, only when the new overview is blank and the row has `v3_native_manual_notes_visibility`, exactly `v3_native_manual_notes_visibility=null`, `v3_notes_written=false`, `summary_covers_through=null` (`cleared_native_visibility`, `conversation_processing_result.py:11-18`) (R4 overview); the whole `apps_results` array, one entry's `content` changed, and `updated_at` (R4 app result); `structured.events`, `user_events_revision` (R5); `structured.action_items`, `user_action_items_revision` (R13-R15); `calendar_event` (R16-R18); `capture_group` and its exclusions (R19); transcript speaker fields and `manual_speaker_assignments*` (R8-R11); the correction overlay (R7); `deleted`, and `status` only `processing→completed` under the parked flag (R12); `status=merging`, `merge_job_id` (R20); `share_email_*` (R21) | Read the row and its version inside `Fenced`, write with `UpdateAtVersion(version)`. The transaction is the serialization point; the version makes a blind write impossible to write by accident (rule W1). Never writes `source_fields`, `transcript_storage_fields` other than R7/R8-R11's overlay and speaker fields, `finalization_fields` other than the `structured.*` sub-fields above |
| Finalization (Go `internal/adapters/conversations`, Python finalizer) | `finalization_fields` (`status`, `structured`, `discarded`) and its own lease fields | Content-digest revision over the whole row (`revision.go:13`): any edit of ours makes its stale patch fail and it reloads. On reload it keeps the user's title (`finalization.go:163` `effectiveTitle`) and overview (`user_overview`). It reads the tombstone in its transaction (`conversations.go:282`) and refuses a tombstoned row (`tombstone_test.go:11`) |
| Sync corrections (Go `sync_corrections.go`, Python `routers/sync.py`) | transcript storage, `sync_content_revision`, the sync defaults | Same digest revision; defaults only fill absent fields (`sync_field_mask.go:14`) |
| Batch pipeline (`internal/batch*`, Python batch) | its lane fields, `record_lane_owner` | Its own lease and the batch privacy token (`docstore/privacy_token.go`) |
| Merge jobs (finalization program, `finalizationdocs/merge.go`) | target row, sources' `deleted`, `sync_merged_into` | Job binding on each source; re-reads tombstones (`merge.go:102-111`) |
| Folders unit (`gp-19`) | `folder_id`, `folder_user_set` | Its own fenced write; disjoint from ours |
| Paid-lock recovery (Python `paid_lock_recovery`, through the `Heal` port) | `is_locked` only | Its own write under `external_write_fence` (`paid_lock_recovery.py:62`), outside our transaction; we re-read the row in a new transaction after it (see "Slice 1 prerequisites") |
| Dream dirty mark (dream owner, through the `DreamDirty` port, staged in **our** transaction) | `dream_users/{uid}/dirty/{sha256("conversations/"+id)}`, `dream_users/{uid}.score`, `dream_due/{uid}` | Merge-set the dirty ref, `Increment` the score, and plainly overwrite `dream_due/{uid}`, as `mark_dirty` (`dream_store.py:118-137`); a concurrent pass that drains the ref sees a new `version` and keeps it |
| Search-index intent (this unit writes it; the Python convergence consumer deletes it) | `conversation_search_index_jobs/{h}` (`requests/search-index-convergence.md`) | Merge-set with a fresh `requested_revision`; the consumer deletes only when `requested_revision` is unchanged |

Overlap that needs a rule, all inside `structured`: finalization writes `structured.title`,
`structured.overview`, `structured.events` and `structured.action_items`; so do R1, R4, R5, R13-R15.
Rule W2: this unit writes **sub-field paths** (`structured.title`), never the `structured` map, so a
concurrent finalization write to another sub-field is not overwritten; whichever transaction commits
second sees the first's write (Firestore serializability) and a finalization that read before our
commit fails its digest check and reloads. What Python already accepts and we keep: an R4 overview
edit stores `structured.overview` without `user_overview`, so a later reprocess replaces it
(`database/conversations.py:3882-3893`). That is parity, listed so a reviewer does not find it later.

## Slice 1 prerequisites

Three effects Python runs around the slice-1 writes are not in this unit's code. Each one is a hard
gate: a route whose gate is open stays on Python. None is optional, and none is dropped.

### Paid-lock heal (R1-R5, every slice; `requests/paid-lock-heal-port.md`)

A locked row that Python heals is editable, and Go without the heal answers 402 for it. The heal must
land before any slice-1 route mounts. The order matches `_get_valid_conversation_by_id`: 404 checks,
then heal, then 402.

1. The edit's `Fenced` transaction reads the row and tombstone and applies V1. On `Locked` it writes
   nothing and returns.
2. If the row has `processing_deferred` set, the answer is 402 and the port is not called. Rows with
   `processing_deferred` are never healed (`paid_lock_recovery.py:51`). The port re-checks this on its
   own read.
3. Otherwise, outside any transaction, the handler calls `Heal(call, uid, id)`, the owner's port. The
   port checks eligibility the way `eligible` does (`:22-36`). Its `is_locked=false` write runs
   inside `external_write_fence(uid)` (`:62`), followed by the credits invalidation signal (`:75`).
   The port returns one of these results:
   - `Healed`: the handler runs the edit transaction once more from step 1. If the re-read row is
     still locked, the answer is 402.
   - `NotEligible`: 402.
   - `RecoveryUnavailable`: **503** with Python's detail ("Saved conversation access could not be
     restored. Please retry.", `_PaidLockRecoveryUnavailable`, `routers/conversations.py:291-300`).
     It is **never** 402: that would offer a purchase to a user who has already paid.
4. A heal never runs inside our transaction, which may retry. Captain's answer to the request is to
   call it outside a retriable transaction and re-read under the fence before deciding.

The heal adds no read on the common path, because only a locked row pays for it.

### Search index (R1, R4 overview path, R5; `requests/search-index-convergence.md`)

Python's `_SEARCH_INDEXED_FIELD_ROOTS` (`database/conversations.py:173`: `structured`, `created_at`,
`started_at`, `finished_at`, `geolocation`) decides which writes call
`sync_conversation_index_after_write` (`utils/conversations/typesense_index.py:410`) in the request:
R1 (`:3846`), R4 on the overview path only (`:3907-3908`), and R5 (`:3613-3614`). If Go dropped the
call and put nothing in its place, those edits would never be searchable.

**Chosen: a durable intent in the edit's commit, consumed by a Python convergence worker. Go mounts
R1, R4 and R5 only once that consumer is serving.** The edit's `Fenced` transaction merge-sets
`conversation_search_index_jobs/{sha256("search-index\0"+uid+"\0"+id)[:40]}`, with `uid`,
`conversation_id`, `requested_revision` (a fresh UUID), `requested_at` (server time) and
`due_at`. The document is keyed per conversation, so repeated edits collapse into one job. The
consumer claims a due job under a lease and calls `sync_conversation_index_after_write`, which reads
the current durable row. It then deletes the job only if `requested_revision` still matches what it
claimed. Repeated or out-of-order runs therefore converge to the current state, and an edit that
lands during a sync leaves the job due. This is the shape Captain's answer asked for: a durable
intent keyed by conversation and committed version.

**Rejected: Go keeping the post-commit, fail-open call.**
- Go cannot call the Python helper. A Go Typesense client would be a second implementation of the
  projection's document builder, which would drift from Python's.
- A fail-open call after commit leaves the edit unsearchable when Typesense or the process fails,
  and nothing repairs it. That is the failure the review raised. An intent written in the same commit
  cannot be lost.

Lag: Python today has about 0 lag when the call succeeds and no bound when it fails. Go's lag is the
consumer's claim cadence; the request asks for a p99 of 60 s or less from commit. The measure is the
age of the oldest due intent (`conversation_search_index_jobs` with `due_at` in the past), named here
and not fetched. The mount file registers R1, R4 and R5 only when `CONVERSATION_SEARCH_INDEX_INTENTS`
is set in `b.Env`. That variable is a deploy fact asserting the consumer serves, the same pattern as
R12's `CONVERSATION_ERASURE_DISPATCH`.

Rollback: switch R1, R4 and R5 back to Python, which resumes the in-request sync. Intents already
written stay due and drain harmlessly, because the sync is idempotent over current state. If the
consumer is down, rolling the routes back stops new intents. Existing intents converge when the
consumer returns, or by running `sync_conversation_search_index_public` for each listed id.

Other routes:
- R4's app-result path writes no indexed root, so it writes no intent, as in Python.
- R2 and R3 write none.
- In slice 4, R13-R15 (`structured.action_items`) write one. R16 (`calendar_event`) does not.

### Dream dirty mark (R1, R4, R5; R13-R16 in slice 4; `requests/dream-dirty-mark.md`)

`update_conversation_title`, `update_conversation_summary` and `update_conversation`
(`database/conversations.py:3836`, `:3849`, `:3571`) carry `@after_write('conversations')`. After
the write, `notify` calls `mark_dirty(uid, [('conversations', id)])` (`dream_dirty.py:57-69`,
fail-open). Outside the cohort, `mark_dirty` costs no I/O: the `mode()` and `may_be_eligible` gate is
config and cached membership only. Inside the cohort it does the following:
- reads `users/{uid}` and checks `eligible` (`dream_store.py:106-107`);
- reads `dream_users/{uid}` (`:113`);
- merge-sets `dream_users/{uid}/dirty/{sha256("conversations/"+id)}` with `collection`, `id`,
  `version` (a new UUID), `last_changed_at` (server timestamp), `change_count` (`Increment(1)`) and
  `failed_passes=0` (`:118-131`);
- increments `dream_users/{uid}.score` by the plan weight (2 for paid, 1 otherwise);
- sets `dream_due/{uid}.due_at = min(now, due_time(...))` (`:136-137`);
- runs `trim_dirty` above 500 refs (`:142`).

**Go writes the same documents with the same values in the edit's own `Fenced` commit, after the
eligibility read**, through the `DreamDirty` port. The dream owner implements the port, so
eligibility, weight and `due_time` have a single implementation:
- In the read phase, `Plan(tx, call, uid) (DirtyPlan, error)`. When the cheap gate says no, it does
  no I/O. Otherwise it reads `users/{uid}` and `dream_users/{uid}` in `tx` and evaluates `eligible`.
- In the write phase, `Stage(tx, plan, refs)`. It is called only when our write is going to commit,
  and stages the three writes. Firestore needs every read before the first write, which is why the
  port has two calls.
- `trim_dirty` (a query plus its own transactions) stays outside. The request asks the dream owner
  to trim from the pass or from the next Python mark. Go adds at most one ref per conversation,
  because the id is deterministic, so edits cannot grow the set past the number of distinct
  conversations edited.

What changes relative to Python is departure CW-9:
- The mark commits with the edit, so it can no longer be lost.
- It is written only when an edit commits. Python also marks on R4's `not_found` and `app_result_*`
  returns, which change nothing.
- Inside the cohort, Firestore cost is 2 reads and 3 writes on top of the edit. Outside it the cost
  is 0.
- Reading `dream_users/{uid}` inside the edit transaction means a concurrent dream pass writing that
  document makes our transaction retry. Python's separate batch never contends this way.

**Rejected: an owner-signed departure that drops the mark.** Dream would not see edits served by Go
until some other write marked the same conversation.

Until the port exists, R1, R4 and R5 stay on Python.

### Staging

| Route | Gate before Go mounts it |
| --- | --- |
| R3 visibility | paid-lock heal |
| R2 starred | paid-lock heal + `gp-21` `View` port (`ConversationMutationResponse`) |
| R4 summary, R5 events | paid-lock heal + search-index consumer serving (`CONVERSATION_SEARCH_INDEX_INTENTS`) + `DreamDirty` port |
| R1 title | every R4/R5 gate + `gp-21` `View` port |
| R12 delete | held on Python until `requests/erasure-runner-cascade-flag.md` lands (slice 3) |
| R7-R11 | held on Python until `requests/speaker-learning-dispatch.md` lands (slice 2) |
| R6, R13-R21 | slice 4 / last. R13-R16 inherit the R5 gates (they share `update_conversation`). R6 runs neither effect in Python (`database/conversation_mutations.py` has no index sync and no `after_write`), so it inherits only the heal gate. Its title change leaving search stale is an existing Python gap, recorded here and not fixed in this unit |

## Delete

Python (`routers/conversations.py:2156-2511`), in order:

1. Tombstone read (cached, `conversation_tombstones.py:32`) and a row read. Tombstone and no row:
   204 `already_deleted`.
2. Legal hold (`_legal_hold_defers_delete`, `:2277`), read from another Firestore client, so never in
   the delete's transaction. Held: one transaction writes the tombstone with `legal_hold_deferred`,
   `deleted=true` and, for cascade, the erasure obligation; 204 `held_deferred`.
3. Cascade with the account gate busy and erasure dispatch configured: **accept**
   (`conversation_tombstones.accept_deletion`, `:88-182`): one transaction re-reads the row
   (`expected_exists` → 409 if it vanished), creates the tombstone (kept on retry), sets
   `deleted=true` (and `status=completed` from `processing` under the parked flag), arms the Go
   purge notice when `sync_batch_session_id` is set (`go_conversation_purge.py:14`), and sets or
   merges `conversation_erasure_jobs/{sha256("erasure\0uid\0id")[:40]}`
   (`conversation_batch_purge_jobs.py:96-117`). Redis epoch bumped around it. 204 `accepted_deferred`.
4. Otherwise, under the account gate (`_delete_conversation_under_gate`, `:2409`):
   `record_deletion` (tombstone + batch-purge obligations in one commit when dispatch is
   configured, `:299-378`), purge staged chunks, release v3 claims; delete the prompt-embedding
   cache; for cascade: retract memories (`utils/memory/retraction_scope.py:121`), delete standalone
   action items and their reminders and vectors, owe the audio purge
   (`conversation_tombstones.py:223`) and run it in `BackgroundTasks`; screen frames (GCS);
   `delete_conversation_and_frame_evidence` (subcollections, then the row with the Go notice in one
   commit, `database/conversations.py:3977-4000`); Pinecone `delete_vector`,
   `delete_transcript_chunk_vectors`. 204 `tombstoned`.

**Go: every delete is an accept.** One fenced transaction, the same documents and field names as
`accept_deletion`:

| Step | In the one `Fenced` transaction | Durable record | Who finishes |
| --- | --- | --- | --- |
| Fence | the deletion marker (by `Fenced`) | — | — |
| Re-read | row (`external_data`, `created_at`, `deleted`, `sync_merged_from`, `status`, `sync_batch_session_id`), tombstone, obligation | — | — |
| Tombstone | create `users/{uid}/deleted_conversations/{id}` if absent (`conversation_id`, `deleted_at`, `client_session_id`, `created_at`; held: `legal_hold_deferred`, `erasure_armed`) | yes | — |
| Hide | `deleted=true` on the row (and parked status) | yes | every reader drops it now |
| Privacy token | rotated by `docstore` for the tombstone and the `deleted` write (`privacy_token.go:26-55`) | yes | invalidates Python's tombstone negative cache (`privacy_negative_cache.py:1-10`) |
| Go purge notice | `conversation_batch_purge_jobs/{sha256("go-conversation-notice\0uid\0id")}` when bound | yes | Python `go_conversation_purge.reconcile` → workerd |
| Erasure obligation | `conversation_erasure_jobs/{…}` set or merged (`uid`, `conversation_id`, `due_at`, `accepted_at`, `audio_source_ids`; on re-accept `audio_purge_revision=null`) | yes | the existing erasure runner (`run_erasure_job`, `conversation_batch_purge_jobs.py:673`), which re-checks tombstone, account deletion and legal hold before it erases, under the account gate |
| Epoch hint | Redis pre-bump before, post-bump after commit (`conversation_epoch.py:1-21`, writer `user_delete`) | hint only | the listen socket re-reads |

What a reader sees between steps: before the commit, the live row; after it, nothing in any product
read (`deleted`), the deletion feed lists it (`conversation_deletion_feed.py`, `deleted_at`), and
finalization, sync and merge refuse to write it (tombstone). Memories, action items, audio, frames,
vectors stay until the runner erases them (minutes; `REDRIVE_SECONDS=600` bounds a lost dispatch).
That window already exists in Python for every accepted delete.

**Open for the custody reviewer (blocks slice 3):** the runner always runs the cascade
(`erase_accepted_conversation`, `:2355`, passes `cascade=True`). Python's *default* delete is
`cascade=false` (`:2163`), which erases the row, frames and vectors but **not** memories, action
items or audio. Go cannot accept a non-cascade delete without either over-erasing (a cascade the user
did not ask for) or under-erasing (hidden but retained). Recommendation: the obligation carries
`cascade: false` and the runner honours it (`requests/erasure-runner-cascade-flag.md`). Until that
is answered, R12 with `cascade=false` stays Python; Go mounts R12 only when the answer lands.

## Reads

- Firestore, tenant, inside `Fenced`/`FencedRead`: `account_deletions/{uid}` (by the store);
  `users/{uid}/conversations/{id}` (and capture-group members, merge sources);
  `users/{uid}/deleted_conversations/{id}`; `users/{uid}/conversations/{id}/mutation_receipts/{h}`;
  `users/{uid}/action_items/*` by `conversation_id` (R13-R15); `users/{uid}/speaker_learning_jobs/{id}`
  and people documents (slice 2); `users/{uid}` `integrations` field for Google Calendar (R17-R18).
- Firestore, non-tenant, inside the same transaction: `conversation_erasure_jobs/{h}`,
  `conversation_batch_purge_jobs/{h}`, `conversation_finalization_jobs/{job}` (R20),
  `conversation_search_index_jobs/{h}` (written blind by merge-set, not read); through the
  `DreamDirty` port, in the cohort only: `users/{uid}`, `dream_users/{uid}`. Root
  collections keyed by a hash of the uid, read and written inside the tenant's `Fenced`
  transaction, as `finalizationdocs/outbox.go:21` already does for the finalization outbox.
  `docstore`'s read accounting labels the first two `other` (`accounting.go:137-150`): a metric
  label, not a fence.
- Legal hold authority (another Firestore database in Python): through a port, outside the transaction.
- Redis: `share_email_quota:{uid}:{yyyymmdd}` (R21).
- External: Google Calendar event GET (R17, R18).

## Writes

- Firestore: the fields in the writer table, the tombstone, receipts, the obligations above, the
  merge job, the standalone action-item rows (R13-R15, the action-items unit's documents written with
  its field names), the speaker-learning ledger (slice 2), the search-index intent (R1, R4 overview,
  R5, R13-R15), and the dream dirty mark staged by the `DreamDirty` port (R1, R4, R5, R13-R16). All
  inside one `Fenced` per request. The `Heal` port's `is_locked` write is the recovery owner's, under
  its own fence, never inside ours.
- Redis: `memories-visibility:{id}`, `public-memories` (R3, R21); the epoch keys of
  `conversation_epoch.py:128-134` (R12, R20); `share_email_quota:*` (R21). Hints and counters only.
- External: Google Calendar description PATCH (R17, R18), keyed by `call.Operation("calendar-link")`;
  one email send (R21), keyed by `call.Operation("share-email")`. No GCS or Pinecone call from a request.

## Cost per unit

Per request, Python → Go, excluding the HTTP deletion-gate read both shells make (counted from the
code, not measured). Single-field edits (R1, R2, R16): Python 2-3R 1W, Go 3R 1W (marker, tombstone,
row): +1 read on R2, R16, -1 on R1 (no response re-read). R3: 1R 1W → 3R 1W. R4, R5: 2R 1W → 3R 1W.
Plus, on R1, R4 overview and R5: one search-intent write, replacing Python's in-request Typesense
call; and for dream-cohort users only, 2R 3W for the dirty mark. Python spends the same 2R 3W after
the commit, plus its `trim_dirty` count query. A locked row pays a heal, as it does in Python, and one
more edit transaction.
R6: 3R 1-2W → 4R (marker, row, tombstone, receipt) 1-2W. R13-R15: 2R + (1 + N mirror R/W) → 3R + N
in one commit. R12 delete: Python cascade under a free gate ~10 + memories + action items +
subcollection documents reads and as many deletes, plus GCS and Pinecone calls, all in the request;
Go 4R (marker, row, tombstone, obligation) 3-5W (tombstone, row, obligation, notice, privacy token)
+ 1 hold read, and the runner's cost is unchanged Python. Paid calls: R21 one email per request in
both, one per `Idempotency-Key` in Go (D7). Typesense: Python one sync per edit of an indexed field
in the request; Go none in the request, and one consumer sync per pending intent, with repeated
edits collapsed (see "Slice 1 prerequisites").

## The production number that would prove it

`omi_api_requests_total{unit="conversations-write",reason=~"stale_revision|conflict"}` against
Python's 409 rate on the same routes; Firestore reads per request on R1-R5 at 3; and for delete, the
age of the oldest due `conversation_erasure_jobs` document (the obligation backlog) staying under
`REDRIVE_SECONDS`; for R1, R4 and R5, the age of the oldest due `conversation_search_index_jobs`
document staying under 60 s at p99. Named, not fetched.

## Implicit state

| State | Python today | Go, and why it is safe |
| --- | --- | --- |
| Validity check and write are two RPCs | `_get_valid_conversation_by_id` then a blind `update` | One transaction: rules V1-V4 run on the row the write is based on |
| Tombstone without `deleted` | Python's valid-get checks only `deleted`; a tombstoned row whose `deleted` is not yet set is editable (`record_deletion` path, `conversation_tombstones.py:299`) | The tombstone is read in every write transaction and refuses (CW-2) |
| `BackgroundTasks` after the response | delete audio purge (`:2494`); speaker blob deletes and learning passes (`speaker_assignment_teaching.py:84-108`); recording-speaker teaching; merge run (`:3563`) | None. Delete: the erasure obligation (above). Merge: the job document is the outbox; the finalization program's dispatcher runs it (the Python fast path is dropped, CW-7). Speaker learning: the ledger rows are committed with the label in Python already (`database/speaker_learning_jobs.py:1-10`); nothing sweeps them today except the next trigger on that conversation, so a dispatch is needed: `requests/speaker-learning-dispatch.md`. Blob deletes: recorded in the same commit (slice 2 confirms the field) and run by the same dispatch. Until answered, slice 2 is designed and not built |
| Search index updated in request (R1 `:3846`, R4 overview `:3908`, R5 via `:3613`) | `_sync_conversation_search_index`, fail-open after the write; a failure leaves the edit unsearchable until another write | A search-index intent in the edit's commit; the Python consumer converges it. R1/R4/R5 mount only while the consumer serves. See "Slice 1 prerequisites" |
| Dream dirty mark (`@after_write('conversations')`, R1 `:3836`, R4 `:3849`, R5 `:3571`) | `mark_dirty` after the write, fail-open; for cohort users writes `dream_users/{uid}/dirty/{…}`, score, `dream_due/{uid}` | Same documents staged by the `DreamDirty` port in the edit's `Fenced` commit, after its in-transaction eligibility read (CW-9). Until the port exists the routes stay on Python |
| In-request fail-open side work | Action-item mirror (`:2586`); calendar description write (`calendar_linking.py:293`); `invalidate_people_stats_cache`; product analytics events | Mirror: in the same transaction (CW-4). Calendar write: in request, external, keyed (D7), fail-open as Python. People-stats cache: Redis delete through a port after commit, a hint. Analytics: not ported (shell metrics replace them) |
| Redis visibility hint | Written after Firestore, not atomic | Same order. Firestore authorizes every shared read (`database/redis_db.py:590-592`, `routers/conversations.py:3093-3115`); a stale or lost hint can only make a shared link 404, never expose a private row |
| Epoch hint | Pre/post bump around user delete and merge (`conversation_epoch.py`) | Same keys, Lua script and `EpochWriter` values through a Redis port; never gates the write; a lost bump makes a socket re-read late, never write |
| Visibility counts | Computed at read time (`database/conversation_visibility_counts.py`); no counter beside the document | Nothing to keep consistent |
| Paid-lock heal in the read path | valid-get may unlock rows (`routers/conversations.py:296`), skipping `processing_deferred` rows, under `external_write_fence`; `RecoveryUnavailable` → 503 | The `Heal` port, outside our transaction, then a fresh edit transaction (see "Slice 1 prerequisites"). It is a hard prerequisite: no slice-1 route mounts without it |
| Document write vs transcript write order | R7/R8-R11 write overlay, provenance and ledger in one transaction in Python | Same, one transaction |
| Mutation receipt read-back | after commit, a second read (`conversation_mutations.py:233`) | The revision is the commit time of the same transaction (`WriteResult.UpdateTime`), no second read |
| Process-local caches, globals | tombstone negative cache (Redis + durable token) | None in Go; the token rotation is docstore's |

## Crash and race table

"Account deletion" column: `Fenced` reads `account_deletions/{uid}` in every write transaction; a
marker that blocks returns `ErrOwnerDeleting`, nothing commits, the shell answers the gate response.

| Step or race | Durable at that point | Who finishes, who wins | What a retry sees | Concurrent account deletion sees |
| --- | --- | --- | --- | --- |
| Edit races finalization's rewrite of the same row | Whichever commits first | Both are transactions. If finalization commits first, our transaction re-runs on the new row and writes our sub-fields on top. If we commit first, finalization's digest check fails and it reloads, keeping `user_title`/`user_overview`. Never a blind write: W1, CW-1 | A retry of the edit applies again (idempotent value write) | No write from either |
| Two devices edit different fields at once | Both | Both land: sub-field paths, two transactions, the second re-runs on the first's result | — | — |
| Two devices edit the same array (R5, R13-R15) | Both | Last commit wins on the whole array, as in Python, but each is based on the row it replaces (no lost update from a stale read) | — | — |
| R6 with a stale `base_revision` | Conflict receipt | Typed 409 `base_revision_mismatch` with current state; the receipt makes the conflict replayable | Same 409 from the receipt | — |
| Delete races an in-flight finalization | Tombstone + `deleted` | Finalization reads the tombstone inside its own transaction and refuses (`conversations.go:282`, `tombstone_test.go:11`); Python finalization's effect fence does the same (`conversation_effect_fence.py:92`). The custody rule: we never infer from an absent row that finalization will not write; the tombstone is what refuses it, and it is never removed by this unit | 204 again; obligation merged, not re-created | Nothing written |
| Delete committed, process dies before any further step | Tombstone, `deleted`, obligation, notice: one commit | The erasure runner (obligation `due_at` = commit time). There is no "enqueue after commit" step to lose: the obligation document **is** the outbox (Decision) | 204; same documents | — |
| Delete commits while the account gate is held by another destructive operation | Same | The runner waits behind the gate (`run_erasure_job` → `busy`) | — | Runner: `no_tombstone` after a wipe → `completed` |
| Speaker reassignment racing the learning job it started | Label + ledger row in one commit | The learning job is claimed under a lease and finishes "against the same publication fences" (`speaker_learning_jobs.py:1-10`): a later label supersedes; slice 2 adds the emulator test | Deterministic job id: duplicate is a no-op | Fenced; job's own fence refuses |
| Visibility set to private while a share link is read | `visibility=private` | The shared read authorizes from Firestore (`routers/conversations.py:3112-3114`); the Redis hint may lag and only causes a lookup that 404s | — | Shared read refuses (`routers/conversations.py:3098-3103`) |
| Merge with one source deleted mid-merge | Job + `status=merging` on sources | Admission reads every source tombstone in its transaction; a delete after admission tombstones the source and the runner re-reads it (`finalizationdocs/merge.go:102-111`, `merge_recovery.go:126-135`) | 409 `Conversation changed during merge admission` if a source changed | Admission refuses (marker read in the same transaction) |
| Merge with a source whose own AI key was refused (`own_key_refusal` set) | Nothing | **Required before Go serves R20:** `admitMerge` (`finalizationdocs/merge.go`) refuses such a source inside its transaction and has a test for it, as Python does (`database/conversation_merge_jobs.py:105`); a merge would write the notes on Omi's keys. Today it does not check the field | Same refusal until the notes arrive | — |
| Edit committed, search consumer down or slow | Row + intent: one commit | The consumer, when it serves again; the intent's `requested_revision` keeps the newest edit due | Retry rewrites the same intent with a new revision | The intent's consumer finds no row; the account wipe purges the index (`purge_user_conversation_index`) |
| Heal succeeded, edit transaction then sees the row changed or locked again | `is_locked=false` (owner's write) | The second edit transaction decides on the row it reads; locked again → 402 | Retry heals again or edits | `external_write_fence` refuses the heal; `Fenced` refuses the edit |
| Dream pass drains the ref while our edit stages it | Both | Our merge-set writes a new `version`; the pass compares versions before deleting, so the newer mark survives (`dream_store.py:200-202`) | Same mark, new version | `Fenced` refuses |
| Account deletion starts mid-request | — | `Fenced` refuses; no partial write in `firestore_after` (D1) | Gate response | — |
| Same request retried after a timeout | Whatever committed | R6: receipt by `sha256(client_mutation_id)`. R1-R5, R16, R19: value writes, idempotent. R12: tombstone kept, obligation merged. R20: Python creates a new job id per admission, so a retry after a lost response either admits a second job or 409s on `status=merging`; Go keys the job by `call.Operation("merge")` (CW-8). R17-R18, R21: external calls keyed by `call.Operation` (D7) | as stated | — |

## Departures from Python

Ids are this unit's; oracle cases are named and written with `"then": null` in slice order.

| Id | Python | Go | Why | Case |
| --- | --- | --- | --- | --- |
| D1 | Edits check deletion by hand or not at all | `Fenced` on every write | contracts §11 | `cw-d1-deleting-owner-<route>` per route |
| D2 | `BackgroundTasks` after the response | Obligation document in the same commit | contracts §11 | `cw-d2-delete-obligation`, `cw-d2-merge-job` |
| D7 | R21 send, R17-R18 calendar write repeat on retry | keyed by `call.Operation` | contracts §11 | `cw-d7-share-email-retry`, `cw-d7-calendar-retry` |
| CW-1 | Blind `update` after a separate validity read (`database/conversations.py:3846`, `:5933`, `:5999`, `:4730`, `:4739`) | Read, rules and `UpdateAtVersion` in one transaction | no write based on a row the request did not validate | `cw-stale-<route>` with a seeded concurrent write; mutation run |
| CW-2 | A tombstoned row without `deleted` is editable | 404 `Conversation not found` | the tombstone is the deletion authority every other writer already honours | `cw-tombstoned-<route>` |
| CW-3 | Delete runs the cascade in the request under the gate, or accepts when busy | Always accept: hide + tombstone + obligation; 204 with `X-Omi-Delete-Outcome: accepted_deferred` (or `held_deferred`, `already_deleted`) | one durable commit, no request-time GCS/Pinecone fan-out; the runner already exists | `cw-delete-accept`, `cw-delete-retry`, `cw-delete-held` |
| CW-4 | Action-item mirror is a second, fail-open phase (`:2586`) | Embedded array and mirror rows in one transaction | no divergence between the two copies | `cw-action-items-mirror-atomic` |
| CW-5 | Typesense sync in request, fail-open (lost on failure) | A durable intent in the edit's commit, converged by the Python consumer; routes mount only while it serves | the edit is never left unsearchable and the request makes no external call | `cw-title-index-intent`, `cw-summary-app-no-intent` (effects) |
| CW-9 | Dream dirty mark after the write, fail-open; also on R4's no-op returns | Same documents in the edit's `Fenced` commit, through `DreamDirty`, only when the edit commits | the mark cannot be lost or separated from the edit | `cw-title-dream-dirty-cohort`, `cw-title-dream-dirty-outside` (effects) |
| CW-10 | Heal, then the write, as two separate RPCs | Heal through the port outside the transaction, then a new fenced edit transaction; 503 on `RecoveryUnavailable` as Python | no edit based on a pre-heal read | `cw-locked-healed-<route>`, `cw-locked-recovery-unavailable`, `cw-locked-processing-deferred` |
| CW-6 | R6 reads the receipt back after commit | Revision from the commit result | one fewer read, no second failure mode (503 `receipt unavailable` cannot occur) | `cw-mutation-ok`, `cw-mutation-replay` |
| CW-7 | Merge fast-path run in `BackgroundTasks` | Job document only | the dispatcher already owns it; no work outlives the request | `cw-merge-admit` |
| CW-8 | Merge job id random per admission | Derived from `call.Operation("merge")` | a retried request admits one job | `cw-merge-retry` |

## Subtract list

- `POST /v1/conversations` `:689`, `reprocess` `:1102`, `/topic` `:3144`, test-prompt `:3490`,
  `summary/open` `:3573`: generation (paid LLM calls); they stay Python and are reached later
  through a job (brief). `summary/open` is in the brief's read list but is a generation route: it
  calls `historical_summary.open_summary` (`:3592-3599`) and is moved to this list for that reason.
- `…/finalize` `:951`, `GET …/finalization` `:1068`: the finalization program's.
- `routers/conversation_tasks.py:25`, `:45`: POST but read-only ("Read-only task presence…",
  `:1`): gp-21's.
- The non-dispatch delete paths (`CONVERSATION_DELETE_GATE_WAIT_SECONDS`, inline batch purge,
  `routers/conversations.py:2249-2251`, `utils/conversations/deletion_batch_purge.py:59-68`): only
  for environments where dispatch is not configured ("dev, local, tests"). Go requires dispatch.
- `record_product_event` / PostHog events in these routes: product analytics, replaced by the
  shell's request metric; not a durable effect.

## Decision

Two shapes considered:

- **A. Go queue jobs for every after-response effect** (`queue.Store.Tenant(...).Enqueue` per
  contracts §6). Rejected for this unit: the queue is Postgres and the write is Firestore, so the
  enqueue cannot be in the write's transaction; it would need its own outbox anyway. `b.Queue` is
  nil in wave 0, `cmd/workerd` is frozen, and the consumers that erase, merge and teach already
  exist and already read Firestore obligation documents.
- **B. Firestore obligation documents in the same `Fenced` commit, consumed by the existing
  runners** (erasure runner, Go purge notice reconciler, finalization outbox, speaker-learning
  ledger); the one new consumer is the search-index one, which Captain's answer requires. Chosen: the effect and its record are one commit, a crash cannot separate them, and no
  new runner is invented. Root obligation documents are written inside the tenant's `Fenced`
  transaction, the precedent `finalizationdocs/outbox.go` set; nothing in `docstore` changes.

Layout (contracts §1, §2):

- `internal/api/conversationwrites/` (answered in `requests/docs-dir-name.md`: archcheck resolves it
  to `docs/ports/conversation-writes` by package name on main):
  `unit.go`, `routes.go`, `ports.go`, `handlers.go`, `wire.go`, `reasons.go`, `README.md`.
- `rules/` (stdlib only, table tests), the decisions the adapter calls inside the transaction:
  V1 `Valid(row, tombstoned, allowRecording) → nil | NotFound | Locked`; V2 `RevisionMatches(base,
  current)` at microsecond precision, Python's comparison. That comparison is the only use of the
  client's `base_revision`. The parsed `base_revision`, truncated to microseconds by the wire format,
  is **never** passed as the `UpdateAtVersion` precondition. The precondition is always the
  untruncated timestamp `GetVersion` returned in the same `Tx`; a truncated one would fail every
  write as a false conflict, or a mistakenly widened match would let a stale write through; V3 `ApplyMutation(state, op) →
  (patch, next)` for R6; V4 `EventsPatch`, `ActionItemsPatch(items, idx, values, now)` (index
  bounds skipped as Python); W1 every write helper takes the version `GetVersion` returned in the
  same `Tx` (a blind write does not type-check); `DeleteOutcome(rowExists, tombstoned, held,
  cascade)`; `SummaryTarget(appResults, appID) → overview | index | notFound | ambiguous`.
- Ports (`ports.go`), every method takes `apix.Call`:
  `Store` (one method per route family, each one fenced transaction, returning the committed row);
  `View` (gp-21's renderer for `Conversation` responses); `Holds` (legal hold read);
  `Heal` (paid-lock recovery owner's); `DreamDirty` (dream owner's, `Plan`/`Stage` on our `Tx`);
  `Hints` (Redis visibility keys, epoch bump, people-stats invalidation); `Calendar` (R17-R18);
  `Mail` (R21).
- `internal/adapters/conversationwritestore/`: `Store` over `docstore.Fenced`, stored structs with
  Python's `firestore` names; `Hints` over `redisx`.
- `cmd/apid/mount_conversationwrites.go`: reads `CONVERSATION_ERASURE_DISPATCH` through `b.Env`
  and does not register R12 unless it is set (a deploy fact asserting the runner serves); likewise
  `CONVERSATION_SEARCH_INDEX_INTENTS` for R1, R4, R5 (and R13-R15).
- Registration in `cmd/parityd` only when that binary is on the branch (brief step 3).

## Open dependencies (Captain Round 4 answers)

| Request | Captain answer | Blocks |
| --- | --- | --- |
| `requests/paid-lock-heal-port.md` | open: shared port from the recovery owner, called outside a retriable transaction | every slice-1 route |
| `requests/search-index-convergence.md` | open: a durable intent keyed by conversation and committed version; consumer converges across repeated or out-of-order jobs | R1, R4, R5, R13-R15 |
| `requests/dream-dirty-mark.md` | new in revision 2 | R1, R4, R5, R13-R16 |
| `requests/conversation-view.md` | open: gp-21 pure projection with hold and display options | R1, R2, R8-R10 |
| `requests/erasure-runner-cascade-flag.md` | open: keep DELETE on Python until the runner reads the flag | R12 |
| `requests/speaker-learning-dispatch.md` | open: Python sweeper over the leased ledger | R7-R11 |
| `requests/docs-dir-name.md` | **answered**: keep both names; archcheck resolves through the registry | none |

Answers are under `docs/ports/integration/answers/conversations-write-*.md`.

ETA: 0.5 h design (this), 1 h revision 2; after acceptance: slice 1 6 h, slice 2 10 h, slice 3 6 h, slice 4 8 h,
merge + share-email 6 h, oracle and emulator race tests 8 h. Total about 44 h.
