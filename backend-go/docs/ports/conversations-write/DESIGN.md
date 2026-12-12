# gp-conversations-write

Dark port at db62e623563416e09f8a24ce0e7609cbd394c832. Only tests mount
`convwrite.Unit`. No production clients, workers, credentials or route changes.
All references below are relative to backend/. The pinned tree lacks the
separate conversations read package. This unit shares no API implementation.

## Routes

Every row requires the authenticated tenant, account gate and EffectMutation.
C means `/v1/conversations/{conversation_id}`. JSON bodies have a local 1 MiB
limit. Success is 200 unless shown. OK means `{"status":"Ok"}`. Snapshot means
OK plus conversation. Assignment returns the conversation directly.

| Method | Path | Inputs and response | Python |
|---|---|---|---|
| POST | C/reprocess | language_code, app_id, source queries → processing port | routers/conversations.py:1105-1275 |
| PATCH | C/title | title query → snapshot | routers/conversations.py:1925-1931 |
| DELETE | C/calendar-event | store null → OK | routers/conversations.py:1934-1946 |
| POST | C/calendar-event | event_id JSON → CalendarEventLink | routers/conversations.py:1949-2030 |
| POST | C/calendar-event/auto-link | overlap → CalendarEventLink | routers/conversations.py:2033-2094 |
| POST | C/capture-group/separate | sticky departure → ok or unchanged | routers/conversations.py:2097-2109 |
| PATCH | C/summary | content, optional app_id → OK | routers/conversations.py:2112-2128 |
| PATCH | C/segments/text | segment_id, text → OK | routers/conversations.py:2131-2144 |
| DELETE | C | cascade query defaults false → empty 204 with X-Omi-Delete-Outcome | routers/conversations.py:2167-2257 |
| PATCH | C/events | events_idx, values → OK | routers/conversations.py:2540-2557 |
| PATCH | C/action-items | items_idx, values → OK | routers/conversations.py:2560-2645 |
| PATCH | C/action-items/{action_item_idx} | old_description, description → OK | routers/conversations.py:2648-2682 |
| DELETE | C/action-items | description, completed → OK | routers/conversations.py:2685-2720 |
| PATCH | C/segments/{segment_idx}/assign | assignment queries → conversation | routers/conversations.py:2800-2822 |
| PATCH | C/assign-speaker/{speaker_id} | assignment queries, optional start/end and bulk body → conversation | routers/conversations.py:2825-2857 |
| PATCH | C/segments/assign-bulk | segment_ids, assign_type, optional value → conversation | routers/conversations.py:2860-2876 |
| PATCH | C/visibility | value query → OK | routers/conversations.py:2884-2902 |
| POST | C/share-email | recipient_emails → sent_to | routers/conversations.py:2914-3085 |
| PATCH | C/starred | starred query → projected snapshot | routers/conversations.py:3088-3098 |
| POST | /v1/conversations/merge | conversation_ids, reprocess → merging, message, warning, IDs and target | routers/conversations.py:3546-3584 |

There is no standalone discard, folder, tag, soft-delete or undo decorator here.
Deferred DELETE hides the row. Discard restoration belongs to successful
reprocessing. Correction Undo is a Review operation (database/review_transcript_changes.py:154-235).
Capture end and finalization are distinct processing flows, outside this
non-LLM unit (routers/conversations.py:692-951 and :954-1068). They admit
processing or finalization, can persist a dispatch outbox and trigger generated
results. Search, topic, test-prompt and summary/open are retrieval or generation
(routers/conversations.py:3155, :3272, :3504-3538 and :3587-3609).

## Implicit state

* Tenant comes only from apix.Call. Fenced transactions read the account
  deletion marker, users/{uid}/conversations/{id} and deleted_conversations
  marker. Ordinary writes reject hidden, missing and recording rows with 404
  and locked rows with 402. Discarded remains eligible. See
  routers/conversations.py:306-331 and database/conversations.py:1134-1149.
  Python can heal eligible locks. Go conservatively refuses them.
* Scalar queries take the last occurrence. An empty title is valid. Title
  writes structured.title and user_title and nulls summary_due_at. Starred
  changes only starred. The wrapper is models/conversation.py:884-888.
  The default batch hold affects the starred wire copy only
  (utils/conversations/transcribing_hold.py:66-105, :139-179, :315-361).
  Go projects an allowlist of common Conversation fields. It does not replicate
  every optional Pydantic default, nested serializer, feature flag or empty
  capture projection (models/conversation.py:510-769).
* Default overview replaces structured.overview, deletes sections, clears
  native notes visibility on blank content and advances updated_at. An app
  edit changes exactly one apps_results entry, with 404 for none and 409 for
  ambiguous IDs (database/conversations.py:3837-3909 and
  database/conversation_processing_result.py:11-18). Starred is at
  database/conversations.py:6041-6044.
* models/conversation.py:1150-1217 requires
  parallel arrays and 1–10000 Unicode characters for text and content.
  Out-of-range list indices are ignored. Completion backfills creation time
  and sets or clears completed_at. The description route ignores its path
  index and edits the first exact match. Delete requires completed but removes
  every matching description. Revision tokens follow database/conversations.py:4729-4744.
  Validation uses apix issues. Multiple-error ordering, exact messages, malformed
  JSON offsets and some non-strict Pydantic coercions can differ.
* Visibility accepts private, shared and public (models/conversation_enums.py:73-76).
  Both visible modes set owner_uid. Private removes the field
  (database/conversations.py:5967-5977). Redis stores memories-visibility:{id}
  for 86400 seconds and public-memories membership, or removes both in one
  script. Firestore remains authoritative (database/redis_db.py:579-595, :622-627).
* The assignment query has assign_type, optional value and default-true
  use_for_speech_training. Only true and 1 mean self. Literal null clears.
  not_a_person and not_me disable teaching. Optional speaker JSON still
  requires assign_type, though the query wins. Ranges contain whole segments.
  Completed rows accept #index:N. Whole-speaker decisions supersede per-segment
  overrides. Selected rejections can affect other segments in the same voice
  scope. Ranges are segment-only. See routers/conversations.py:2723-2797,
  utils/manual_speaker_assignments.py:227-390, models/transcript_segment.py:64-66,
  database/conversations.py:5210-5350. Donor traversal is bounded to 16 hops.
  Assignment clears client_processing and returns a filtered projection.
* Text is trimmed after validation. Identical edits do nothing. Original speech
  stays immutable. A user correction adds an encrypted overlay, dependency IDs,
  encrypted review journal and before/after field states. Matching sections and
  tasks lose their complete reference lists and dependent claims disappear.
  Sources are database/conversations.py:3913-3920, :4934-4983,
  database/review_transcript_changes.py:29-145, :273-376,
  database/review_store.py:363-389 and utils/agent_capabilities/errors.py:5-11.
  Go supports inline user transcript replacements. Unsupported correction kinds,
  unreadable blobs and offloaded transcripts fail closed. Journal JSON sizing,
  fingerprint serialization and review context can differ. Cross-runtime Undo
  and the memory-ledger append are not certified by these tests.

## D5 side-effect ledger

| Boundary | Ownership and ordering |
|---|---|
| **DELETE C, destructive hard purge** | routers/conversations.py:2180-2257, :2287-2353 and database/conversation_tombstones.py:76-180, :299-361. Observe existence, check holds and cascade gate, then register identity-only intent. Erasure.Arm must stage Go session purge, immediate and delayed batch obligations and any accepted erasure with retained merge donor IDs. An existing marker with absent row yields already_deleted. held_deferred and accepted_deferred hide the row atomically without physical purge. Held erasure must preserve prior obligations. A changed target returns 409. |
| **DELETE C, cleanup after intent** | routers/conversations.py:2399-2527. Purger must honor the same gate, evict owner prompt embeddings, and for cascade retract canonical memories, delete tasks, cancel open dated reminders, remove task vectors, preserve audio source IDs, owe audio redrive before response and dispatch GCS cleanup. A hold defers audio and settlement is revision-bound. Always remove screen frames before evidence and parent, delete conversation and transcript chunk vectors, then record conversation_deleted. The success outcome is tombstoned. No live purge implementation is linked. |
| **Recursive storage cleanup** | database/conversations.py:3964-4021. Retract speaker enrollment, leave and close capture group, enumerate children including photos, provider text, analytics and emotion data, delete through epoch and Go purge authority, stop quiet checks, remove backlog, transcript corrections, summary retry and pipeline ledger, invalidate people stats, remove proactivity source items, resweep children, delete search projection. This is part of Purger. |
| **POST /merge, durable dispatch and destructive source cleanup** | routers/conversations.py:3555-3584 and utils/conversations/merge_conversations.py:138-217, :410-533, :1057-1179. Validate 2–100 distinct completed sources, reject transferred corrections, warn on gaps over one hour. Lifecycle.Merge must recheck versions, admit job and dispatch generation, create target, copy media, persist photos, optionally reprocess, transfer corrections and claims, notify webhooks and client, retract source memories/tasks/reminders/vectors and remove source photos, audio and documents subject to retention. No source deletion at HTTP admission. |
| **POST C/reprocess, generated work** | routers/conversations.py:1087-1102, :1157-1275, :1299-1383. Python waits for a result. Lifecycle.Reprocess must validate app access, pending transcription, historical quota, generation and active processing claim, enforce deadline, run selected notes/apps and derived memory/task/vector work, register restored recording before reviving discarded data, schedule learning, finish attention and release retryable reservations. No fabricated enqueue success. Merge and reprocess limits are 5 and 10 per UID per hour (utils/rate_limit_config.py:123-128). |
| Task and search projections | routers/conversations.py:2597-2644, :2674-2681, :2699-2719 and database/conversations.py:958-977. Effects.Mirror is best effort after commit. Linked target_task_id wins over description fallback. Standalone completion mirrors reminders, rename fans out, deletion removes task vectors and cancels open dated reminders. Title and default overview refresh search. |
| Speaker and review | database/conversations.py:5296-5350, utils/speaker_assignment_teaching.py:24-106 and routers/conversations.py:2773-2797. Effects receives resolved IDs and teaching intent. Full legal gate, multipart retirement, atomic label evidence, learning receipts, sample removal, exclusion markers, telemetry and review ledger integration remain cutover dependencies. No blob, training or vector client runs here. |
| Calendar and group | routers/conversations.py:1984-2028, :2044-2094 and database/capture_groups.py:265-323. Lifecycle.Calendar owns connection, token refresh, lookup and event conversion. Commit rechecks eligibility, then Mirror receives the backlink. Separation stores sticky exclusions and dissolves singleton groups or rewrites remaining membership. |
| Email | routers/conversations.py:2954-3085 and utils/conversations/share_email.py:44-78. Normalize and deduplicate at most five addresses. Lifecycle.ShareEmail owns claims, daily quota, conditional publication and cache, dispatch, sent ledger, uncertain delivery and version-guarded rollback/refund. |

## Crash and race table

| Interruption | Durable state and recovery |
|---|---|
| Fence fails or transaction aborts | No local patch. Retry reads a fresh row and rebuilds the edit. No network effect inside the retry callback. Arm may only stage transaction writes. |
| Two edits overlap | Firestore retries on changed reads. Each correction projects the latest overlay. Response slices are independent of staged speech. Completion timestamps and assignment generations may advance on a new request. |
| Visibility commits before Redis fails | The document is authoritative. Return 503 and repeat the idempotent hint update. Out-of-order cache updates cannot grant access. |
| Commit precedes Mirror | The primary write survives. Secondary mirrors can lag or be lost. No durable worker exists in this unit. |
| Tombstone precedes physical failure | Intent survives. A remaining row permits re-drive. Absent row plus marker is idempotent. A production adapter must settle independent obligations even after a 204. |
| Admission races delete or another writer | Lifecycle ports receive source versions for conditional admission. Lost merge admission maps to 409. Absent required ports fail closed. |

The prescribed directory names conflict with the pinned checker. tools/archcheck/roles.go:60-89
classifies internal/store as a job family and :286-307 rejects its platform and
HTTP imports. tools/archcheck/docs.go:159-195 expects docs/ports/convwrite
without a registry mapping. No checker, registry, mount or workflow is modified.
