# Conversation actions, live polls and Home

All polls and episode actions can refresh the beta marker. Only conversation live marks a capable build.
The unit requires full selection and the normal auth activity hooks. No production allowlist
changes. The retired Episodes replies are retained for released clients.

- TestCompactLockedCard checks the locked projection and fractional timestamps.
- Run TestLivePolls in cmd/apidreplay with scripts/with-firestore.sh and scripts/with-redis.sh
  for the recorded HTTP replies, deletion gate, Firestore changes and marker TTLs.
  Record from backend with the port_goldens README command using unit convwrite and
  directory ../backend-go/cmd/apidreplay/testdata/convwrite.

TestConversationActionsOutsideProduction checks both units against the production
selection files. The 30,000 series limit applies to the entire registry. Registration
does not enable traffic.

The Episodes list validates from, to, limit and cursor after the beta marker dependency.
Malformed live response fields can produce Python's plain-text 500. The episode admission fence runs after the deletion gate and before the shared
episodes:write counter. Wrap-up and dismiss spend the counter even when the episode is
unavailable. Speaker assignment still validates the submitted selections. The JSON
limits are 1 MiB for wrap-up and 16 MiB for assignment.

The shared live comparison runner excludes mutations, including these GETs.
Recheck TestRegisteredDeclarations after integrating other units. A capped lookup
keeps v3 enabled but omits Python's holdout fallback metric. The replay checks HTTP and
stored markers. TestMarkerEviction checks the two separate refresh bounds.
TestBetaMarkerRefresh checks release after failure and the cross-replica TTL.

Starred and visibility edits use the existing conversation read model with redirects
disabled and the same Home receipt writer as sync. A version precondition covers
the gap between that read and the fenced commit. A racing edit can fail the write.
Active paid locks still return the detail reader's recovery refusal. Leave these
routes out of production until paid recovery and concurrent edits are resolved.
Visibility uses the shared Redis set and a one-day owner hint after commit.

Summary waits subscribe on the sync stage's Redis channel, recheck at five seconds
and stop after twenty. The final reply uses the existing detail projection. The
fast_end_feedback experiment controls admission. Deferred enrichment and paid-lock
recovery still need Python. TestSummaryWakeReadsCommittedTitle covers a real wake.

Finalization status accepts complete recordings, checks the job binding and projects
only public status fields. The Go-owned job lookup uses WORKER_FINALIZATION_STATUS_ORIGIN
and WORKER_FINALIZATION_STATUS_AUDIENCE. No worker, an invalid reply, or four busy lookups
make the durable status retryable. Replay covers that fallback and folded handback.
TestWorkerProjection uses a local HTTP server for the worker protocol.

Title and summary update Home receipts in the same commit. Summary edits target either
one app result or the native overview. The recorder restores the real Python Typesense
client only for local index cases. Check index requests, owner filtering, and the
one-minute retry job in TestLivePolls. The adapter uses TYPESENSE_HOST,
TYPESENSE_HOST_PORT, TYPESENSE_PROTOCOL, TYPESENSE_API_KEY,
TYPESENSE_CONVERSATION_INDEX_WRITES and TYPESENSE_CONNECTION_TIMEOUT_SECONDS.
The HTTP transport makes one attempt before scheduling repair. The Python SDK can retry
transient failures inside the first request.

### Embedded edits

Event state follows the ordered index/value pairs. The released item rename
accepts any path index, changes the first exact description in the conversation
and mirrors every matching standalone task after the Home commit. The standalone
writes share the task list reader and its cache invalidation tickets. Check the
list read budget against large conversations before enabling this route.
Completion and removal also affect reminder delivery and the proactivity ledger.
See Task state and removal below for those effects.

Share proposals use the existing Firestore project for Firebase Auth account
lookup (Identity Toolkit, firebaseauth.users.get). No mail is sent. The test
recorder points the Firebase Admin user manager at a synthetic loopback project.
The Go reader checks the deletion marker in the same snapshot as the meeting.
Python repeats that check before resolving the owner.

Calendar unlink clears the field and invalidates people statistics. Capture
separation writes exclusions, remaining group membership and Home receipts in
a single fenced transaction. It reuses the single-conversation Home writer,
so for N changed members there are N writes to the same control document in
the commit. Python coalesces these into one. The stored control state matches.

Analytics batches people lookups by ID. It uses stored names and skips Python's
voice-learning projection. Check malformed person records before rollout. Speaker
labels are assigned before the eight-voice overflow guard. Total talk time sums
turns, including overlapping speech.

### Optimistic offline edits

Mutations use Firestore update time as the base revision. A changed document
and its receipt are written atomically. A no-op keeps the previous revision.
The recorder substitutes the emulator's real seed time for `<seed-revision>`
and checks the matching fingerprint before replacing that derived value.
Stale revision and replay cases use literal fingerprints computed by Python.
The replay compares every field, including the fingerprint, after binding
its own seed time. The postcommit read costs one additional deletion check.

### Conversation search

POST /v1/conversations/search uses the Python default OMI_PINECONE_ENABLED=off.
Keep vector-enabled search on Python. The local Typesense fixtures specify that
setting because the hermetic Python suite normally enables its simulated vector
index. The request uses the existing Typesense connection and OMI_SHARE_BASE_URL.
The search client reads only candidate IDs. The Firestore snapshot supplies the
response, visibility, and deletion checks. The speaker scan pages on created_at
descending with an optional equality filter on discarded.

Before serving, verify the paid lock recovery path. The Go reader omits locked
rows while Python can restore them (routers/conversations.py:3930).
The search deadline starts at handler entry. Python charges authentication to
the same budget and can retain a verified partial page on more timeout paths.
Go enforces a 1 MiB JSON limit. For large conversation fixtures the recorder
stores the compact JSON of body and firestore_after as gzip with mtime zero,
base64 encoded in body_gzip or firestore_after_gzip. Replay inflates the whole
value before substituting the isolated owner or comparing any field.

### Compact Home

GET /v1/home/feed rechecks deletion, batch authority and generation after
projection. It uses the existing home_visible ASC, home_sort_at DESC,
document ID DESC index. Python passes a standalone parameter to CONVERSATIONS
but that query only filters home_visible (database/home_feed_queries.py:16).
The Python feed-page cursor is also the input to feed-next. These cases share
a fixed synthetic owner because the display encryption and cursor bind it.
Each replay still creates a new emulator project.

POST /v1/home/feed/prepare advances at most 50 history rows or dirty receipts.
The source updates, receipt changes and control document are one fenced commit.
The parity harness compares the authenticated, decrypted display objects and
masks generated display revisions. Keep HOME_FEED_ENABLED and HOME_STEP_PROJECTION
consistent across services. Preparation reads the same dirty sources without the
projection mask before selecting fields locally. A history row lacking created_at
costs an extra document read for its server creation time. Check byte boundaries
on legacy values and placeholders. Python measures serialized writes and its
own default=str encoding (database/home_feed.py:203-369). Go uses bounded
card fields and a JSON estimate (convwritestore/prepare.go:83, feed.go:145).

### Exact-ID finalize

POST /v1/conversations/{conversation_id}/finalize records End before lookup.
The response for an accepted job is the caller's processing snapshot. Firestore
is authoritative even after a failed enqueue. The same Python worker and
reconciler must own the queue, job collection and terminal-outcomes-v1
counters. Keep LISTEN_FINALIZATION_DISPATCH_MODE=cloud_tasks, SYNC_TASKS_PROJECT,
SYNC_TASKS_LOCATION, LISTEN_FINALIZATION_TASKS_QUEUE, LISTEN_FINALIZATION_TASKS_HANDLER_URL,
LISTEN_FINALIZATION_TASKS_INVOKER_SA (or SYNC_TASKS_INVOKER_SA), and optional
LISTEN_FINALIZATION_TASKS_OIDC_AUDIENCE aligned. Grant task creation and actAs
on the invoker to apid, invocation to that account, and use the same
BYOK_FINGERPRINT_PEPPER as enrollment. The REST handler never runs inference.
The recorder captures the Python SDK task protobuf locally. Replay compares
the REST body digest, jobs, projection counters, End marker, Home receipts,
ledger, quiet retirement and Redis state with the same isolated owner.

TestRetryDuringDispatch holds the first enqueue open, retries after the source
commit, then returns a 503. The queue name is stable and a newer live pointer
survives. A client projection binds again against the transaction's transcript.
For a new job with corrections Python reads the overlay after staging a write.
The SDK aborts that transaction with a 500. Keep the End marker in this case
(database/conversation_finalization_jobs.py:632-640,897-945 and
convwritestore/finish.go:159-168). Later projection-only requests can succeed.
Keep the route dark pending review of deferred dispatch and lifecycle experiments. The admission body limit
is 16 MiB. The recorder stores common Python provenance in MANIFEST.json.
Missing empty maps, effect lists and zero cost counters mean empty or zero.
Complete seeds and outcomes are compressed only where gzip saves space.

### Task state and removal

PATCH and DELETE action-items commit the conversation first. Follow-up task
changes, list version invalidation, server outcomes and reminder sync are
best effort. Enable these routes only with OMI_PINECONE_ENABLED off (the
Python default). An enabled vector index still requires Python's partitioned
delete. Preserve the proactivity_items index on source_id, producer, state
and created_at DESC. Reminder delivery needs Firebase Cloud Messaging send
permission for the primary project. The collapse digest in livepoll follows
pushdfcm's private implementation. Consolidate it when that package exports
a data-only notification builder.

The reminder corpus uses a fixed synthetic owner for collapse tags and
account-generation binding. The SDK encoder produces each expected payload
before the local stub responds. A firestore_from reference uses only the
named sibling's Firestore seed. It never shares mutable emulator state.

### Review before serving

Compare the following paths under backend and backend-go. Unless qualified,
Go files here are in internal/adapters/convwritestore. The recorder exercises
the default deployment options with loopback dependencies. It does not establish
equivalence for unrecorded settings, races or transport failures.

| Area | Python | Go | Review |
| --- | --- | --- | --- |
| Live | database/conversations_v3_live.py:96 | store.go:210 | Stream the remainder of a 200-document allowance per band. Python pages 50 at a time. |
| Episodes | routers/episodes.py:81-154 | internal/api/convwrite/episodes.go:76, unit.go:86-110 | Check malformed datetimes and integer overflow. Body caps are 1 MiB for edits, mutations, search and wrap-up, 16 MiB for episode assignment and finalize (finish.go:30 in the API package). |
| Locks | utils/conversations/paid_lock_recovery.py:50-87, routers/conversations.py:3930 | internal/adapters/conversationviews/readmodel/detailread/detailread.go:118, hits.go:48,214 | Active paid recovery can return 503 or omit a result. |
| Summary wait | routers/conversations.py:4431,466 | cmd/internal/livepoll/wait.go:23 | Deferred enrichment remains in Python. |
| Edits | routers/conversations.py:2319,3364,3578 | edit.go:25, cmd/internal/livepoll/edit.go:28 | A precondition can reject a racing write. |
| Capture group | database/capture_groups.py:297-322 | group.go:100-104 | One Home control write per changed member. |
| Analytics | database/users.py:1399 | analytics.go:40 | Stored display names only. |
| Search | routers/conversations.py:3825-3869 | search.go:98 | No vector retrieval. Compare partial pages when exhausting the deadline. |
| Index repair | utils/conversations/search.py:175-198 | index.go:45-91 | SDK retries can change repair timing. |
| Task mirrors | routers/conversations.py:3166, utils/notifications.py:220 | items.go:116, cmd/internal/livepoll/reminder.go:38 | No vector deletion. Sequential sends can time out earlier. |
| Home | database/home_feed.py:203-369 | prepare.go:83, feed.go:149 | Compare near-limit write and page sizes. |
| Finalize | utils/conversations/lifecycle.py:1365, utils/conversations/demand_processing.py:104 | finish.go:98 | Eager enqueue only. |

Budget a deletion-marker read for each additional tenant snapshot and fenced
transaction, including follow-up writes. Status combines source and job in
one snapshot. Wait uses one snapshot per poll and the final detail read.
Live uses the existing v3_derived, finished_at, started_at ascending index.
Keep the current Firestore, Redis and activity access, ENCRYPTION_SECRET,
ADMIN_KEY and REDIS_DB_PASSWORD. No additional Postgres grants are needed.
Use the existing deployment process to allow individual methods only after
checking the differences above.

### Routes retained in Python

- DELETE conversation coordinates the destructive gate, holds, tombstones,
  audio erasure and memory retraction (routers/conversations.py:2565-3005).
- Create drains a checkpoint and can cut a live capture without an exact ID
  (755-1018). Reprocess can execute inline (1177-1333). Neither path always
  hands off to the exact-ID queue.
- Summary open, stream and live catch-up own generation leases and streaming
  responses (4288 onward). Topic and test-prompt run model work (3643,4207).
- Speaker and segment assignment require training and voice evidence (3199-3351).
  Text corrections journal encrypted Undo and repair vectors
  (database/review_transcript_changes.py:321).
- Suggested apps need catalog viewer and billing projection (4126-4181).
  Calendar linking needs provider authorization (2363-2485). Email sharing
  sends mail (3416-3570). Recipient previews are separate.
