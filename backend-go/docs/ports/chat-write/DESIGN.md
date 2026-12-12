# gp-chat-write

Base db62e6235634. Dark. Only a test composition mounts the unit.
Paths below are relative to backend. All 15 registrations are authenticated,
deletion-gated first-party chat mutations. The GETs at routers/chat.py:376
and routers/chat.py:1845 belong to reads.

| Method | Path | Source |
|---|---|---|
| POST | /v2/messages/device-tool/{call_id}/result | routers/chat.py:278-310 |
| POST | /v2/messages/{message_id}/report | routers/chat.py:313-324 |
| DELETE | /v2/messages | routers/chat.py:327-363 |
| POST | /v2/initial-message | routers/chat.py:366-373 |
| POST | /v2/voice-message/transcribe | routers/chat.py:576-925 |
| POST | /v2/files | routers/chat.py:1533-1603 |
| POST | /v1/files | routers/chat.py:1609-1673 |
| POST | /v1/messages/{message_id}/report | routers/chat.py:1676-1692 |
| DELETE | /v1/messages | routers/chat.py:1695-1729 |
| POST | /v1/initial-message | routers/chat.py:1732-1744 |
| PATCH | /v2/messages/{message_id}/rating | routers/chat.py:1750-1814 |
| POST | /v2/messages/share | routers/chat.py:1820-1842 |
| POST | /v2/chat-sessions | routers/chat_sessions.py:130-135 |
| PATCH | /v2/chat-sessions/{session_id} | routers/chat_sessions.py:160-169 |
| DELETE | /v2/chat-sessions/{session_id} | routers/chat_sessions.py:172-178 |

## Implicit state

The requested session CRUD lives in the sibling router. Its desktop journal
and generation routes are separate. There is no standalone reaction, single
message DELETE or file PATCH/DELETE in routers/chat.py. Rating is the thumbs
action. Cleanup belongs to clear. Policy limits come from utils/rate_limit_config.py:141-150.

## Crash and race table

| Point | Durable result and retry |
|---|---|
| Marker appears before commit | docstore.Fenced reads the owner marker in every transaction, including each page. A blocked page commits nothing. |
| Two reports | The transactional loser rereads reported and gets 400. |
| Clear or cascade interrupted | Completed pages remain deleted. Retry scans remaining rows. |
| Device submission races | A single Redis script checks and consumes the marker and sets the result. The loser receives 404. |
| Provider succeeds before metadata commit | An orphan is possible. Adapters must recover by operation id and reconcile unreferenced objects. |
| Redis or provider after Firestore check | The two systems cannot commit atomically. The caller's context bounds the operation. |

## Side-effect ledger

| Operation | Firestore | Redis | Provider or other effect |
|---|---|---|---|
| Report | Query users/{uid}/messages by public id. Update the physical row, increment chat_context_generation and invalidate existing shaped context in one transaction. | None | None |
| Rate | Same lookup, nullable rating, global analytics score and feedback_events ledger with prompt coordinates. | None | Best-effort LangSmith through Services.Feedback for a known run. Score 1, 0 or 0.5. Notification kind is metadata only. |
| Share | Validate each message under this owner. | chat_share:{token}, 30 days, ordered IDs and display name. | Delivery supplies Firebase first name or Someone and a random UUID4 hex token. ShareBase defaults to https://h.omi.me. |
| Device result | Shell gate only. | EVAL consumes device_tool_inflight:{uid}:{call_id} once and writes device_tool_result:{uid}:{call_id} for 600 seconds. | No push. A waiting coroutine reads Redis. |
| Create, patch, delete session | users/{uid}/chat_sessions. Patch requires existence. Delete cascades by chat_session_id only and is idempotent. | None | None |
| Clear | Filter plugin_id plus resolved chat_session_id, 200 per page. Invalidate derived context and advance generation once per nonempty page. Delete only the selected session's file metadata. Drop an implicit session, retain an explicit one. Then run initial. | None | Blobs.Remove owns provider cleanup. Python attempts OpenAI deletion, without deleting GCS thumbnails here. |
| Initial | Acquire current session or create one. Store protected AI text and link message_ids together. | None directly | Services.Initial owns history lookup (last five), app/persona resolution, model or vector access and protection. Reveal handles decryption on response and replay. |
| Files | users/{uid}/files/{id} in upload order. Persist storage paths, never signed links. | No direct write | Blobs.Upload owns MIME validation, OpenAI IDs, thumbnails and GCS upload. Only v2 enables clip processing. Sign derives temporary URLs. The client sees duration only for video. |
| Transcribe | No direct chat history write. | Rate and budget enforcement via shell and service. | Services.Transcribe owns language resolution, allowance, STT, usage accounting and safe failure mapping. |

No adapter here initiates a GCS, OpenAI, Pinecone, Firebase Auth, LangSmith,
notification or transcription request. No mutation directly enqueues a push.
The streaming implementation owns future retrieval and notification decisions.

### Python storage and wire references

* database/chat.py:585-645 and database/chat_context_mutations.py:6-18 define
  public ID lookup, report, context invalidation and rating. See
  database/users.py:1815-1861, database/document_ids.py:1-12,
  utils/chat_rating_triage.py:33-65, utils/feedback.py:33-85 and
  database/feedback.py:145-210 for the global writes. models/chat.py:840-850
  allows any integer or null. models/feedback.py:59-82 and
  models/feedback.py:133 define reasons and the 1,000-character comment limit.
* database/chat.py:648-719 and database/chat.py:783-802 describe deletion and
  file writes. utils/chat_session_target.py:51-59 selects the session's app.
  database/chat.py:810-912 and database/firestore_index_registry.py:1510-1516
  select newest first, falling back to a document ID scan for missing timestamps.
  utils/other/chat_file.py:619-636 restricts cleanup to session file IDs.
* routers/chat_sessions.py:53-61, models/chat_session.py:22-62,
  database/chat.py:1024-1064 and database/chat.py:1113-1132 define session
  shape, nullable updates, time defaults and app/plugin mirroring.
* utils/chat.py:65-123, database/chat.py:103-167 and database/chat.py:937-941
  describe initial acquisition, protection and message linking. Message wire
  fields and ID mirroring are in models/chat.py:560-619.
* models/chat.py:364-406, routers/chat_video.py:31-41,
  utils/other/chat_file.py:249-306 and utils/other/chat_file_thumbnails.py:183-193
  describe attachments, stills, provider rejection and signing.
* utils/device_tools.py:77, utils/device_tools.py:129-149 and
  utils/device_tools.py:183-202 define the atomic handoff and 64 KiB JSON cap.
  database/redis_db.py:1491-1495, utils/users.py:4-12 and utils/share_links.py:42-46
  specify share storage, display name and URL.
* routers/chat.py:158-186, routers/chat.py:224-241, routers/chat.py:602-661,
  routers/chat.py:752-763 and utils/stt/outcomes.py:23-105 specify PCM and
  multipart transcription. The adapter returns the released outcome vocabulary
  from models/transcription_wire.py:17-41, with a safe apix.Error on failure.

## Streaming adapter contract

These routes have no registration in this unit. ChatGenerator receives the
request context, live apix.Call and a synchronous event callback.

| Future method | Transport | Contract |
|---|---|---|
| Generate | POST /v2/messages | Turn carries plugin, app, session, platform and SendMessageRequest. routers/chat.py:255-275, models/chat.py:734-810 and utils/chat_turn.py:73-93 define the mobile sink and base64 JSON done frame. |
| Voice | POST /v2/voice-messages | AudioRequest carries ordered parts and language. routers/chat.py:425-444 and routers/chat.py:525-573 require message, quota accounting and error handling. |
| Live | WS /v2/voice-message/transcribe-stream | AudioRequest carries codec, sample rate, channels and keywords. Read binary frames until EOF or cancellation. Emit segment lists without creating a conversation. See routers/chat.py:944-970 and routers/chat.py:1098-1124. |

Use call.Operation for paid steps. The generator owns quota, context retrieval,
turn persistence and deduplication. The HTTP adapter owns validation, framing,
flush and disconnects. Deliver events in order with backpressure, including
tool requests identified by CallID. A terminal done carries ResponseMessage.
Typed error frames may precede fallback done. Stop on callback failure or
cancellation and release resources before returning. Never retain a call.

## Composition and verification

At this revision tools/archcheck/roles.go:264-304 assigns internal/store to
the family role. A family cannot import docstore, redisx or apix, and an API
unit cannot import a family. The store accepts opaque docstore.Ref values
through Owner, docstore.Doc and a bounded scan callback. The composition root
must supply docstore.Store.Fenced(ctx, call, call.Tenant(), callback) for
every Fence. It also binds redisx.Client.Do and SetEX to the request context.
No command or shared infrastructure changes are required for this dark slice.

The executable consumer in internal/store/chatwritestore/testdata/integration
is test-only composition. Go wildcard discovery omits testdata. Include it
explicitly from backend-go to exercise every handler through the shell.

```sh
set -- ./internal/api/chatwrite ./internal/store/chatwritestore ./internal/store/chatwritestore/testdata/integration
./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race -count=1 -v "$@"
REDIS_TEST_ADDR="" TEST_REDIS_REQUIRED=0 ./scripts/with-firestore.sh go test -race -count=1 -v "$@"
```

## Departures and limits

* Missing or foreign ratings return ok without writing global rows. The score
  owner is checked. Score, ledger and rating commit together. Python records
  feedback even when lookup fails and treats ledger failure as best effort.
* Operation-derived UUIDs deduplicate initial messages, session creation, files
  and feedback for matching idempotency keys. Replay of a completed clear
  returns its greeting while that document exists. A fresh share always
  issues a new random token. Concurrent clears and interrupted multi-page
  deletes have no cross-request lock. Providers must deduplicate by operation.
* JSON is bounded at 1 MiB and multipart requests at 201 MiB total, with at
  most 500 files. Device IDs containing a colon are rejected to avoid ambiguous
  Redis key boundaries. JSON spelling differences can affect the byte limit.
  Validation uses FastAPI-style locations without echoing private inputs.
* The dark slice uses explicit ports for provider behavior. Production wiring,
  real protection keys, billing, provider retries, display-name lookup and
  transport streaming remain outside the unit. Tests use deterministic ports.
