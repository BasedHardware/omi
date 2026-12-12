# Chat core | Python contract for waves 7–8

Baseline `origin/main` at `0b67d477fb38cc1f01e352f62e5438c394845f8c`. Paths below are relative to
`backend/` unless prefixed with `../`. Line numbers refer to that tree. This is a migration
inventory, with proposed changes confined to the final section. Keep Python authoritative
until each method, host and path passes replay including the ordered effects.

## Dispatch and wire inventory

41 production operations in the ten chat and agent routers, three harness operations and
two related operations in users and MCP. Count a method and path once even when mounted
twice. Main mounts the API group, including the entire chat.py router also on realtime,
and gates the harness (`main.py:165`, `app_roles.py:157-176,212-225,285-304`).
Separate desktop service also mounts completions (`desktop_backend.py:150-168`).
Its **13 retired bindings** are listed separately below. Generic transports such as MCP
JSON-RPC, channel webhooks and realtime model sessions have their own ingress contracts.
This inventory covers their chat-specific HTTP operations and shared turn boundary.

All table outputs are HTTP 200 JSON unless marked stream or WS. Path variables are strings.
Q means query, ? optional, B JSON object, F multipart. U means get_current_user_uid.
U/policy adds with_rate_limit after auth. P means optional X-App-Platform. A means
Q app_id?, plugin_id? in that precedence. T adds chat_session_id? to A.
D means Q app_id?, session_id?. Page means Q limit=100 [1,1000], offset=0 [0,∞).
Errors below are additional to the common failures. FastAPI wraps HTTPException in
`{"detail":...}` including when detail is an object. Preserve 422 validation arrays
(loc with source and field/index, type, msg, input and optional ctx), distinguishing
missing, null and bad types. Raw JSONResponse and in-band errors bypass that wrapper.
An uncaught pre-header exception can still produce 500. Main maps erased mutations
to 410 with detail `Account has been erased.` (`main.py:121-123`).

| Method | Path | Auth and input | Output and failures | Python |
|---|---|---|---|---|
| POST | /v2/messages | U/chat:send_message T P B Send | mobile event stream despite ResponseMessage declaration, 402/404 | routers/chat.py:255-275 |
| POST | /v2/messages/device-tool/{call_id}/result | U/chat:device_tool_result B result object | status accepted, 400 Invalid call_id (>100), 413 Device tool result too large, 404 No such in-flight device tool call | routers/chat.py:278-310 |
| POST | /v2/messages/{message_id}/report | U | message Message reported, 404 Message not found, 400 Only AI messages can be reported or Message already reported | routers/chat.py:313-324 |
| POST | /v1/messages/{message_id}/report | U | same checks, dict | routers/chat.py:1676-1692 |
| DELETE | /v2/messages | U T | new greeting Message, 404 Chat session not found, 500 Failed to clear chat | routers/chat.py:327-363 |
| DELETE | /v1/messages | U A | current clear + greeting Message, same 500 | routers/chat.py:1695-1730 |
| POST | /v2/initial-message | U/chat:initial A | greeting Message | routers/chat.py:366-373 |
| POST | /v1/initial-message | U/chat:initial A | greeting Message | routers/chat.py:1732-1744 |
| GET | /v2/messages | U T Page | Message[], 404 Chat session not found | routers/chat.py:376-422 |
| POST | /v2/voice-messages | U/voice:message P F files[] language? | voice event stream, 400/402/429/502/503/504 | routers/chat.py:425-574 |
| POST | /v2/voice-message/transcribe | U/voice:transcribe P octets + PCM query or F files[] language? | transcript, language?, stt_provider?, stt_model?, outcome?, 400/413/429/502/503/504 | routers/chat.py:158-186,576-916 |
| WS | /v2/voice-message/transcribe-stream | get_current_user_uid_ws_listen P Q language=en sample_rate=16000 codec=linear16 channels=1 keywords? | binary in, JSON segments out, close codes below | routers/chat.py:944-1026,1390-1530 |
| POST | /v2/files | U/file:upload F files[] | FileChat[], 400 unsupported or unreadable | routers/chat.py:1533-1606 |
| POST | /v1/files | U/file:upload F files[] | FileChat[], 400 unsupported | routers/chat.py:1609-1673 |
| POST | /v2/files/video | U/file:upload F frames[], frame_times JSON string ≤4096, duration_seconds 0–36000, name=video.mov ≤255, audio? | one-element FileChat[], 415 non-multipart, 400 bad times, count, size or unreadable | routers/chat_video.py:43-98 |
| PATCH | /v2/messages/{message_id}/rating | U P X-App-Version/Build optional, B Rating | status ok even on missing row | routers/chat.py:1750-1814 |
| POST | /v2/messages/share | U B message_ids string[]= [] | url, token, 400 No message IDs provided, 404 Message {mid} not found, 500 Failed to create share link | routers/chat.py:1820-1842 |
| GET | /v2/messages/shared/{token} | public | sender_name, messages[], count, 404 Share link expired or not found, 503 Shared chat unavailable | routers/chat.py:1845-1881 |

| Method | Path | Auth and input | Output and failures | Python |
|---|---|---|---|---|
| POST | /v2/chat-sessions | U B title? ≤500 app_id? ≤200 | Session | routers/chat_sessions.py:53-55,130-135 |
| GET | /v2/chat-sessions | U Q app_id? limit=50 [1,500] offset=0 ≥0 starred? bool | Session[] | routers/chat_sessions.py:138-146 |
| GET | /v2/chat-sessions/{session_id} | U | Session, 404 Chat session not found | routers/chat_sessions.py:149-157 |
| PATCH | /v2/chat-sessions/{session_id} | U B title? ≤500 starred? bool | Session, same 404 | routers/chat_sessions.py:58-60,160-169 |
| DELETE | /v2/chat-sessions/{session_id} | U | status ok even if absent | routers/chat_sessions.py:172-178 |
| POST | /v2/desktop/messages | U P B Save | SaveMessageResponse, 409 client_message_id payload conflict | routers/chat_sessions.py:63-75,188-212 |
| GET | /v2/desktop/messages | U D Page | Message[] | routers/chat_sessions.py:215-236 |
| GET | /v2/desktop/messages/reconcile | U D Q limit=100 [1,100] cursor? length 1–200 | messages[], next_cursor nullable, has_more bool, 400 invalid message reconciliation cursor | routers/chat_sessions.py:239-277 |
| DELETE | /v2/desktop/messages | U D | status ok, deleted_count | routers/chat_sessions.py:280-287 |
| PATCH | /v2/desktop/messages/{message_id}/rating | U B desktop Rating | status ok, 400 Rating must be 1, -1, or null, 404 Message not found | routers/chat_sessions.py:88-97,290-326 |
| POST | /v2/chat/initial-message | U/chat:initial B session_id nonempty app_id? | message, message_id, 404 Chat session not found | routers/chat_sessions.py:100-102,334-347 |
| POST | /v2/chat/generate-title | U/chat:initial B session_id nonempty messages[{sender,text}] 1–50 | title, 404 Chat session not found, 402 | routers/chat_sessions.py:105-112,350-379 |
| GET | /v1/users/stats/chat-messages | U | count integer | routers/chat_sessions.py:382-388 |
| POST | /v2/chat/generate-reply | U/chat:send_message P B text 1–100000, history=[] ≤50 {sender,text same bounds}, app_id? ≤200 | text, app_id nullable, 402, 404 {error:app_not_found}, 502 {error:reason} | routers/chat_generation.py:37-122, models/chat.py:822-837 |
| POST | /v2/chat/completions | U P B Completion, version/request headers below | OpenAI JSON or event stream, 400/402/413/426/429/502/503 | routers/desktop_chat.py:213-241,1787-2032 |
| GET | /v1/agent/tools | U | tools[{name,description,parameters}] see schema below | routers/agent_tools.py:32-96 |
| POST | /v1/agent/execute-tool | U/agent:execute_tool B tool_name, params={} | result and error nullable strings, 404 Tool '{tool_name}' not found | routers/agent_tools.py:99-173 |
| POST | /v1/chat/receipts/{receipt_id}/undo | U 32 lowercase hex | status + block, 404 Receipt not found, 409 Receipt can no longer be undone | routers/chat_receipts.py:13-23 |
| POST | /v1/chat-first/blocks/validate | U B Validate | accepted, code, blocks[], domain rejection still 200 | routers/chat_first.py:148-191 |
| POST | /v1/chat/materialize-prompts | U B Materialize | intents=[], 404/409 | routers/chat_first.py:194-212 |
| POST | /v2/chat/materialize-prompts | U B Materialize | intents=[], receipt_outcomes=[], rejection_outcomes=[], 404/409 | routers/chat_first.py:215-241 |
| POST | /v1/chat/deferrals | U B Deferral | deferral_id, due_at, state released, 404/409 | routers/chat_first.py:244-265 |
| POST | /v1/conversations/shared/chat | trusted frontend B Shared | message, remaining_free_questions nullable, 400/401/402/403/404/413/429/503 | routers/public_shared_conversation_chat.py:96-150,255-318 |

### Additional surfaces

| Method | Path | Auth and input | Output and failures | Python |
|---|---|---|---|---|
| POST | /v1/users/analytics/chat_message | U Q message_id, value int, reason? optional version/build headers | status ok, 0 clears | routers/users.py:930-1006 |
| GET | /v1/mcp/chat | get_uid_with_mcp_chat_read Q limit=50 clamped 1–200 offset=0 floored 0 cursor? | [{id,text,sender,type?,created_at?}], conditional X-Next-Cursor, tool errors including 400/403/429/503 | routers/mcp.py:83-116,141-144,171-187,1132-1157 |
| POST | /v1/dev-harness/chat-first/prepare | local harness U B fixture_case enum | snapshot, 404/409 | routers/chat_first_e2e.py:16-47 |
| POST | /v1/dev-harness/chat-first/advance-clock | local harness U B seconds 1–172800 | snapshot, 404/409 | routers/chat_first_e2e.py:48-59 |
| GET | /v1/dev-harness/chat-first/snapshot | local harness U | snapshot, 404/409 | routers/chat_first_e2e.py:60-68 |

Desktop-only tombstones (`routers/desktop_deprecated.py:7-11,42,66-67`, handler at
`routers/desktop_deprecated.py:104-121`) ignore input without U. POST /v2/chat-context,
POST /v2/chat/initial-message, POST /v2/chat/generate-title, GET and POST /v2/chat-sessions,
GET, PATCH and DELETE /v2/chat-sessions/{id}, GET /v1/users/stats/chat-messages,
GET, POST and DELETE /v2/messages, PATCH /v2/messages/{id}/rating return raw 410
`{error:"gone",message:"This endpoint ({method} {path}) is deprecated and no longer served by the desktop backend. See https://api.omi.me for supported endpoints.",migration:"https://api.omi.me"}`.

## Shared authentication effects for U

1. U reads Authorization, X-App-Platform, X-Device-Id-Hash and X-App-Version within
   the request deadline. The parser checks two space-separated pieces and credential
   family, then verifies identity. Missing or invalid gives 401 (Authorization header
   not found / Invalid authorization token or family detail). Bind owner, check
   deletion (403 pending/in progress, 503 state unavailable), cutover and directory
   plane before activity. Preserve tagged deadline, routing and saturation 503s.
   `utils/other/endpoints.py:55-135,156-214,245-278,312-364`.
2. Best effort, even on history reads and before BYOK rejection or rate limiting.
   Redis SET NX EX 600 on `users:{uid}:platform_write:{coarse}` and
   `users:{uid}:client_device_write:{device}` throttles individually, falling through
   on cache fault. Read user, stamp last_active_platform/os/at and per-platform time,
   union platforms_used and set missing signup fields. Read and merge client_devices
   child with device class, platform, optional version, last_seen_at and first_seen_at
   for new devices. Skip insufficient headers. `utils/other/endpoints.py:368-401`,
   `database/users.py:181-275`, `database/redis_db.py:1376-1399`.
3. Check enrolled provider fingerprints, 403 on mismatch, bind validated context.
   GET/POST/PATCH/PUT with Request can perform flagged monthly unlock recovery.
   Under `users:{uid}:locked_content_reset` check :done:YYYY-MM until next UTC
   month, take :retry for 60s and token :lease for 300s. Read
   locked_content_recovery/reset, recheck eligibility, unlock bounded pages of
   memories, action items and conversations, signal credits_invalidated:{uid} (120s),
   persist completion when drained and release by token. Load rollout cohorts.
   `utils/other/endpoints.py:264-268,400-409`, `utils/byok.py:308-320`,
   `database/users.py:396-431`, `utils/locked_content_recovery.py:51-146`,
   `database/redis_db.py:1651-1662`, `config/rollout_cohorts.py:118-122`.
4. Shared snapshot cache uses request deduplication and generation-fenced
   `fsr:s4:v2:` family/uid namespaces with variants by plane. Respect switches,
   bypasses and TTL ceilings (deletion 30s, subscription and usage-month 60s).
   Absent deletion markers and flag-enabled found states cache separately from
   the durable authority. `database/account_deletion_marker.py:37-72`,
   `database/fsr_read_cache.py:104-145,173-190,224-244,307-364`.
5. U/policy runs on critical executor. Hourly bases for chat:send_message 120,
   chat:initial 60, chat:device_tool_result 600, voice:message, voice:transcribe
   and voice:transcribe_stream 60 each, file:upload 40, agent:execute_tool 120.
   Apply boost unless exempt, truncate with floor one. Atomic INCR
   `rl:{policy}:{uid}`, EXPIRE on first hit, denied hits count. RedisError
   defaults open here, shadow logs, otherwise 429 detail
   `Rate limit exceeded. Try again in {retry_after}s.` with Retry-After seconds,
   X-RateLimit-Limit and X-RateLimit-Remaining 0. Desktop and public have their
   own meters. `utils/rate_limit_config.py:47-48,140-164,337-353`,
   `database/redis_db.py:1140-1150,1209-1230`, `utils/other/endpoints.py:770-807,838-866`.

## Documents, views and commands

Unless qualified, collection names below are under `users/{uid}`. Use the resolved
tenant plane for every read, batch, transaction and side effect.

**Wire models.** Send requires text (no min length), optional nullable file_ids
(default []), device_tools string list, time_zone (strip, blank becomes null,
validate IANA) and context {type conversation/task/memory/recap, id?, title?,
start_date?, end_date?}. Dates require offset-aware ISO strings, blank maps to null.
`models/chat.py:738-807`. Message has id, text, created_at, sender human/ai, type
text/day_summary. Include both app_id and plugin_id (non-null app wins), both
session_id and chat_session_id independently, false reported/from_external_integration,
empty memories_id/memories/files_id/files/content_blocks, nullable report_reason,
rating, metadata string, data_protection_level, langsmith_run_id, prompt_name,
prompt_commit, client_message_id, message_source, journal_revision, chart_data and
evidence. Only absent content_blocks triggers legacy metadata JSON extraction.
ResponseMessage adds ask_for_nps default false. Keep datetime ISO strings including
offsets (UTC model JSON may use Z, explicit isoformat uses +00:00). Evidence has
millisecond integers and ≤24 references. Avoid Go omitempty for model defaults.
`models/chat.py:18-36,409-539,560-636,734-735`.

**Sessions.** Session exposes id, title, preview?, created_at, updated_at, app_id?,
plugin_id?, message_count, starred, channel?, channel_link_id?, surface?. DB fills
missing counts with 0, missing timestamps from each other then UTC now. Model repairs
falsey title to New Chat, null count from message_ids length, null star to false,
mirrors app aliases. Create UUID doc with both IDs, null preview, same UTC times,
0/false. PATCH existence read, update timestamp even on {}, apply non-null fields,
reread. Explicit mobile T rejects missing owner session and derives app from the
session even if query disagrees. Fold literal "null" and empty app to None in
send/history/clear, unlike initial-message. Implicit lookup matches plugin, newest
created_at then document name descending, fallback first name ascending for legacy.
List uses plugin_id equality even for null, updated_at descending and optional
star filter. For main app, cohort-visible channel_links and matching chat_sessions
are merged by updated_at before slicing. `models/chat_session.py:22-63`,
`utils/chat_session_target.py:14-58`, `database/chat.py:810-889,1024-1130`,
`database/channel_visibility.py:7-19`.

**History.** Match chat_session_id if truthy, otherwise plugin_id including null.
Order created_at descending, start_after last snapshot, batches ≤100. Skip automatic
rows without consuming scan budget (intent metadata, proactive origin/source,
AI notification continuity, task/goal/question/day_summary, cold-start blocks).
Reported true consumes scan budget but no offset. Stop after offset+limit+1000
non-automatic scans or requested visible rows. Only mobile history bulk-fetches
conversations and files by ID, restores reference order and drops missing references.
Sign thumbnails and skip malformed models *after* paging, allowing short or empty
pages. Count uses two aggregates, max(0,total−reported), including automatic rows.
MCP uses one extra visible row, cleaned fields and owner/kind/filter-bound offset
cursor (offset validation through 100000). `database/chat.py:42-85,332-451,545-559`,
`routers/chat.py:393-422`, `routers/chat_sessions.py:223-236`,
`utils/mcp_server/handlers/other.py:107-131`.

**Reconcile.** Read cursor as Firestore document name, require existence, matching
scope and timestamp. Scan raw rows up to min(1000,max(100,4×limit)), including
hidden. Advance next_cursor on each examined document. A full return page or
exhausted scan budget sets has_more even at exact EOF. An empty page can advance.
No progress and no messages clears the cursor. Filtering malformed models cannot
rewind it. `database/chat.py:457-542`, `routers/chat_sessions.py:251-277`.

**Two message identities.** Mobile add stamps protection level, encrypts text for
enhanced users, drops hydrated memories, uses messages.add (generated doc name).
Point lookup queries stored id limit one, decrypts and validates, malformed maps
to missing. Preserve verified encrypted reads. Session links use ArrayUnion and
ignore concurrently removed sessions. A human mentor message also attempts to
record replied against ready mentor items from 48h with a 24h exposure window.
`database/chat.py:103-168,585-600,914-947`, `database/proactivity_producers.py:59-75`.

Desktop Save has text 1–100000, sender human/ai, optional app_id/session_id ≤200,
metadata string?, content_blocks object[]?, client_message_id matching
`^[A-Za-z0-9_-]{1,128}$`, message_source desktop_chat (default) or realtime_voice,
journal_revision? 1 through 2^53−1. It builds a separate document directly, without
the mobile add decorators. Return id, created_at isoformat string, session_id?,
created, updated=false, journal_revision?. `routers/chat_sessions.py:63-75`,
`models/chat_session.py:65-78`, `database/chat.py:1163-1257,1370-1382`.

- Use client ID or new UUID as doc name. **Before** auto-acquiring session, hash
  caller app_id, message_source, metadata, sender, session_id, text and only
  non-null content_blocks. Prefix SHA-256 hex with `sha256:`. Use sorted compact
  UTF-8 JSON with ensure_ascii false. Read client doc before acquiring session.
  Create with transaction.create for client IDs, set otherwise, both session and
  app aliases, text type, reported false, null rating. Read session inside transaction,
  increment count and update timestamp and first 100 characters preview only if
  it exists. A supplied nonexistent session can leave an orphan. Contention retry,
  AlreadyExists/Conflict re-arbitrates. `database/chat.py:1163-1257,1424-1446`.
- Transactionally reread existing row, require sender/source/app aliases and
  supplied session identity. Stored revision defaults to 1. Lower returns stored,
  absent/equal compares digest (legacy field comparison when missing), mismatch
  409. Higher replaces text, metadata, hash, revision and supplied blocks,
  invalidates context, leaves count and preview untouched. Existing returns
  created=false, updated only on enrichment. Emit chat_message_sent ok even for
  replay, error on payload conflict. `database/chat.py:1274-1421`,
  `routers/chat_sessions.py:195-212`.

**Invalidation and destructive differences.** Invalidate by reading distinct
existing sessions, deleting shaped_context and incrementing shaped_context_revision.
Bump user chat_context_generation in the same batch/transaction where indicated.
`database/chat_context_mutations.py:6-18`.

| Operation | Reads, effects and partial failure | Source |
|---|---|---|
| Report | Point read then reread actual doc, invalidate + generation and set reported=true in batch. Router ignores helper failure dict. | database/chat.py:603-619, routers/chat.py:313-324 |
| Mobile clear | Check user, repeatedly delete ≤200 by plugin AND optional chat_session_id, invalidate + generation per batch. Cleanup session files, delete implicit session only, generate greeting. Explicit session retains old link arrays. No rollback across batches or greeting failure. | database/chat.py:648-698, routers/chat.py:334-363,1704-1730 |
| Desktop message delete | Scope session OR plugin. Group ≤200 by session, read session snapshots, version-condition deletes and session updates, invalidate + generation, array-remove logical IDs, decrement positive count bounded at zero, clear matching preview. Retry fresh scan until third consecutive FailedPrecondition. | database/chat.py:42-45,1449-1529 |
| Session delete | Check existence, cascade batches ≤500 by chat_session_id, delete session. No file cleanup, greeting or corresponding user generation bump here. | database/chat.py:892-911, routers/chat_sessions.py:172-178 |

**Rating.** Mobile Rating has nullable integer rating, FeedbackReason? and comment?
≤1000. Desktop adds app_version? and surface text(default)/voice/notification,
validates −1..1 then explicitly rejects 0. Mobile accepts integer 0, legacy analytics
converts it to null. Query id, update rating and return prior snapshot, missing/failure
maps to None. Desktop stops with 404, others continue. Upsert global analytics at
document_id_from_seed('chat_message'+message_id), value null→0, UTC, platform,
optional version/build, reason, notification_kind/app triage. Mobile PATCH defaults
unknown platform to desktop, legacy stamps mobile. Reread message coordinates for
best-effort feedback_events append. Mobile PATCH and legacy reread for nonfatal
LangSmith chat_message_rating score +1→1, −1→0, else .5. Legacy includes reason
comment. `models/chat.py:840-849`, `models/feedback.py:133`, `database/chat.py:622-645`,
`database/users.py:1815-1860`, `utils/feedback.py:33-89`, `database/feedback.py:48,205-210`,
`routers/chat.py:1750-1814`, `routers/users.py:947-1006`, `routers/chat_sessions.py:290-326`.

**Sharing messages.** Read every logical ID, resolve display name, SET
`chat_share:{uuid4.hex}` JSON uid/display_name/message_ids in Redis for 30 days,
build /chat/{token} URL. Public GET checks sender deletion (blocked looks expired,
authority error 503), rereads live rows in supplied order including duplicates,
skips missing and emits only id/text/sender/created_at.isoformat() or null. No
reported filter on point read. `routers/chat.py:1820-1881`, `database/redis_db.py:1488-1504`,
`database/chat.py:585-600`.

## Admission, charges and model ownership

Separate permission to spend, question accounting and token cost. They have different
failure boundaries and no single transaction.

- Check ladder/shared budget first (release probe has a separate generated-compute
  check). At ≥100% reject even BYOK with 402 detail {error:usage_budget_exhausted,
  trigger:usage_budget,chat_at_cap}. A handled under-cap ladder returns immediately.
  Otherwise apply funded compute first (402 same error and trigger with feature,
  next-month UTC epoch reset_at, period_id YYYY-MM, choices [on_device,upgrade]).
  Then allow active BYOK with required provider or eligible LLM key. Mobile
  text/voice require Anthropic for the direct quota setting. Desktop always
  specifies Anthropic on customer Firestore with provision=false.
  `utils/ladder_v1.py:77-92`, `utils/generated_compute.py:113-137`,
  `utils/subscription.py:188,909-1016`, `utils/chat_turn.py:248-251`.
- Snapshot reads valid subscription (ordinary provision may merge Free, promotional
  grant separately, active basic or valid paid period), allocation and current UTC
  month llm_usage. Respect plan attribution, nested and dotted legacy counters and
  missing cost. Compare questions or cost_usd strictly below limit, unlimited when
  null. Overages pass after funded check. Hard cap 402 detail
  {error:quota_exceeded,plan,plan_type,unit,used rounded to 4 decimals,limit,reset_at
  epoch seconds}. `database/users.py:2837-2891`, `database/user_usage.py:174-307`,
  `utils/subscription.py:853-906,967-994`.
- Read subscription for plan attribution. Hash UTF-8 `uid:idempotency_key` with
  SHA-256 for chat_quota_events doc. In transaction, existing event returns false.
  Otherwise set key/source/message_id/chat_session_id/platform/created_at/date/plan
  attribution and merge backend_chat.quota_questions +1 plus plan bucket and cost
  status in llm_usage/YYYY-MM-DD. Release rereads event, once marks released and
  decrements question counters using **stored plan but release-day UTC date**.
  It leaves the event present. Test a midnight rollover. `database/llm_usage.py:48-84,301-449`.
- Usage callbacks capture model, input/output and cache tokens, meter by surface,
  flush or buffer under usage context. Daily merges can batch a hashed
  chat_agent_turns child with usage. Desktop bucket and BYOK cost exclusion have
  separate writers. Preserve unknown cost vs zero. `utils/llm/usage_tracker.py:95-187,210-281`,
  `database/llm_usage.py:174-297,615-747`.
- Treat gatewayd as a **future** transport behind a model port. Existing Go gateway
  design separates policy from HTTP (`../backend-go/docs/ports/gateway-policy/DESIGN.md:1-12`).
  For get_llm, resolve feature, profile and effective BYOK provider, check generated
  budget, route company-paid generation by gateway policy. Optional BYOK gateway
  requires matching lane provider and excludes Gemini. Preserve direct provider
  adapters for other BYOK and explicit direct paths. The chat-agent switch alone
  does not determine the get_llm provider. `utils/llm/clients.py:769-949`,
  `utils/llm/gateway_client.py:256-289`. Keep embeddings, Files, STT and third-party
  tools as distinct interfaces. Never replay paid traffic to compare implementations.

### Non-streaming generation

Greeting resolves or acquires session, reverses last five visible messages in explicit
session or app, skips malformed rows and reads available app. Cache redacted projection
`apps:projection:v2:{app_id}` for 600s with DB fallback and availability check.
Persona uses persona_chat or persona_chat_premium with persona usage. Otherwise
load user name and prompt memories and invoke chat_responses under chat usage.
Add UUID AI then union link. No chat question event. Title verifies session, checks
session_titles compute, passes first ten sender/text pairs under chat usage, trims
quotes, defaults New Chat and updates session. `utils/chat.py:65-123`,
`utils/apps.py:547-560`, `database/redis_db.py:197-209`, `utils/llm/persona.py:18-35`,
`utils/llm/chat.py:73-95`, `routers/chat_sessions.py:357-379`.

Generate-reply checks quota and available app, normalizes empty/"null", makes
ephemeral UUID history plus human at one UTC time, drains execute_chat_stream
uncited without session. No history writes or question event from the route.
Shared tool execution can still cause effects. Reset usage even on exception.
Reject staged errors even with canned text, map exceptions to stream_failure and
empty to no_answer, record exhausted fallback. Strip literal numeric bracket
markers on success. `routers/chat_generation.py:56-122`.

## Mobile stream state machine

**Before streaming.** Authorize Principal. Non-app turns require matching runtime,
reentry requires originating task. Resolve T and check surface. Only HTTP 402 with
detail.error quota_exceeded converts to canned HTTP 200. Persist human then AI
and link each when session exists, no model. On ordinary admission generate human
UUID. Acquire missing session only for nonempty attachments. Union file IDs and
hydrate only new IDs. Record question `v2_messages:{human UUID}` before linking
and adding human. Accounting exception yields in-memory unavailable reply without
human add, though file links may already exist. No client retry deduplication.
`utils/chat_turn.py:97-207,254-385,754-772`.

Then SET NX `users:{uid}:goal_extraction_lock` EX 300 outside channel runtime,
submit goal extraction on LLM executor (read up to 100 goals, extract and update
progress), resolve app, project visibility fields for entire scope and reread
newest visible N, reverse to chronological. N=total through 10, thereafter
10+(total−10)%8. This keeps a provider prefix stable over eight additions.
Record chat_message_sent (ok at response construction, quota_exceeded or error
for early exits). Observe mobile_chat and inner journey separately. Product event
counters use closed labels and local daily thresholds. `utils/chat_turn.py:388-411,530-560,743-751`,
`database/redis_db.py:1679-1682`, `utils/llm/goals.py:317-450`,
`database/chat_context_reads.py:11-48`, `database/chat_history_window.py:3-22`,
`utils/product_metrics.py:248-325`.

**Wire.** UTF-8 text/event-stream. Each row below is followed by exactly two LF
bytes. No event id, retry field, standard event-name envelope or [DONE].
Substitute literal `__CRLF__` for embedded LF on forwarded chunks. B64 denotes
standard base64 of UTF-8 JSON. Preserve the space after each prefix.

| Frame | Meaning |
|---|---|
| `think: Preparing response…` | Setup finished. This does not satisfy the producer first-event deadline. |
| `think: {text}` or `think: {text}\|app_id:{id}` | Tool display, guard warning, calendar status. Idle progress is `think: Still working…`. |
| `data: {text}` | Visible text delta, no JSON quoting. |
| `memory: saved` or `memory: updated` | Recognized preference result prefix. |
| `tool: {B64}` | Device request {call_id,tool,arguments}, omit null arguments and injected config. |
| `error: {text}` | Timeout or failure. Text clients can still get done. |
| `message: {B64}` | Voice only, persisted human Message. |
| `done: {B64}` | ResponseMessage.model_dump_json(), including ask_for_nps. |

Sources `utils/retrieval/agentic.py:232-235,367-400,565-584,1613-1614,1836-1899`,
`utils/chat_turn.py:603-636,663-709`, `utils/device_tools.py:291-301`, `utils/chat.py:536-540`.
Only when X-Omi-Chat-Failure-Protocol equals 1, prepend the corresponding frame
below before canned done. Ordinary provider errors use the separate text grammar.
`utils/chat_turn.py:279-315,369-380`.

```text
error: {"error":"quota_exceeded","message":"quota_exceeded"}

error: {"error":"server_error","message":"quota_accounting_unavailable"}

```

**During streaming.** Sync changed timezone on user and fill missing daily summary
schedule fields atomically. Cohort app access can install history tool/runtime and
append encrypted awareness events (migrate fences, transaction reads session and
channel_event_fences, checks link, creates sequenced channel_events and fence,
advances sequence). Set CHAT usage, invoke graph cited with context, device names,
platform, timezone and shaped_invocation. `utils/chat_turn.py:600-602,638-662`,
`database/notifications.py:131-139,168-209`, `utils/messaging/app_awareness.py:10-39`,
`database/messaging.py:610-638`.

**Terminal path.** Internal None signals completion. Use staged answer, checking
again at exhaustion. Suppress `<<<FOLLOWUP>>>` and partial delimiter across chunks.
Only valid, non-generic question after a successful non-question answer becomes
{type:followUp,id:"{ai_id}:followup",text}. Resolve numeric citations one-based,
first mention order, preserve Markdown links, strip unknown markers. Edit receipts
can replace visible answer and clear cards. Persist AI with memory IDs, chart,
validated evidence, prompt/trace metadata and blocks, link before add, bind
reversible receipts, then safely hydrate first five conversation cards for wire.
Best-effort app usage_history keyed by AI message ID. On terminal processing fault
still send fresh in-memory AI ID with NPS false. Earlier writes may have committed.
`utils/chat_followup.py:23-24,97-128,144-216`, `utils/chat_citations.py:9-21`,
`utils/chat_turn.py:413-526,570-636`, `database/apps.py:512-534`.

| Exit | Persistence and settlement |
|---|---|
| Normal | Persist staged answer. NPS follows non-heartbeat producer thoughts. Keep charge. |
| Setup or producer timeout / exception | Stage failure. Keep accumulated visible answer without follow-up if available, otherwise emit error and stage timeout or failure text. A staged answer goes through done and retains charge even for a failed journey. |
| Exhaustion without answer | App attempts release then persisted canned fallback, degrading to in-memory done. Original channel runtime instead stages its own failure answer. |
| Unhandled ordinary exception inside stream body | Best-effort release and rethrow. Earlier synchronous preparation outside this try has no equivalent compensation. |
| Disconnect / cancellation | Propagate cancellation, reset usage/runtime and close nested iterators in owning task under shield (2s). Cancel producer, grace 2s then cancel again and consume late exception. No guaranteed partial save or release. Human, completed tools and outstanding executor writes can survive. |

`utils/chat_turn.py:535-560,666-741`, `utils/chat.py:408-498`,
`utils/retrieval/agentic.py:1457-1479,1810-1831,1901-1942`,
`utils/closing_streaming_response.py:13-44`.

## Agent and tool boundary

Graph routes selected personas through the shared agent. The standalone persona
stream and native Anthropic loop are not the live mobile dispatch. The old runner
uses OpenAI-compatible chat_agent, streaming with tools auto, 8192 output tokens.
Construct time/location outside cached prefix. Trim oldest input to 120000 estimated
tokens, newest alone too large stages INPUT_TOO_LONG_MESSAGE. Preserve whitespace
between iterations, assemble tool IDs and argument fragments, append assistant
calls and correlated tool results, hold unverifiable transcript recall. Retry
transient transport or 500/502/503/504/529 before visible text in that attempt
with 45s headroom, 1s backoff and at most three attempts per iteration. Excludes
429. Do not rerun a completed tool round on provider retry.
`utils/retrieval/graph.py:52-64,228-303`, `utils/retrieval/agentic.py:787-849,1121-1373,1511-1582,1697-1809`,
`utils/retrieval/safety.py:270-332,355-417`.

Default budgets in seconds (`utils/retrieval/agentic.py:208-227,1532-1614,1836-1866`).
One absolute setup deadline 25 includes metadata, prompt and app tools. First
producer event 25, then idle heartbeat 20, total producer budget 150. None of
these bounds pre-stream Firestore work. Warnings at 80% of 25 calls or 500000
estimated context tokens. Validate in order before dispatch, detect repeated
canonical calls, stub when collected context suffices, stop on guard rejection.
Emit thoughts then gather under semaphore 8 preserving input order. Individual
tool exceptions become result text. There is no general per-tool 150s retry
allowance. Pass immutable owner/config, authorize projected registry, initialize
turn references, prepare channel writes, observe memory_retrieval and quote
untrusted results. `utils/retrieval/safety.py:77-194,214-230`,
`utils/retrieval/agentic.py:499-589,621-665`, `utils/messaging/projection.py:13-36`.

### Shaped turns and background state

- For shaped invocation old stays on the compatibility loop. Shadow starts a
  background shaped model with simulated tool results and no refresh while old
  serves. New or active runtime runs shaped, 12 turns, 25 calls, 150s, explicit
  cache only if enabled and supported. Channel skips legacy prompt I/O. Bind
  timezone, context IDs, principal, thread UUID, surface, evidence, receipt list
  and selected app style. Limit evidence references to first 24.
  `utils/retrieval/agentic.py:1385-1414,1697-1809`, `utils/retrieval/chat_mount.py:40-56,78-125`,
  `utils/retrieval/shaped_chat.py:35-85,119-171`.
- Overlap 1s continuity and recent activity digest reads with setup, 150ms
  on-demand prepare and fence validation. Batch-read account/session and linked
  identity, reject stale generation, decrypt summary, read visible messages and
  recent activity excluding current session. Background refresh once per session,
  at most two per process, deadline 60s. Source pages 40, bound source 12000,
  summary 2400, digest 3200 chars. chat_graph summary has one turn, no tools,
  30s. Transaction rereads session/user, checks access, generation and expected
  revision, writes encrypted shaped_context and increments revision.
  `utils/messaging/context.py:28-36,79-130,186-305,306-329`,
  `utils/messaging/history.py:16-50`, `database/chat_context.py:19-103`,
  `database/chat_context_prefetch.py:35-112`, `database/chat_context_reads.py:51-75`.

### Tool effect ledger

The core list originates at `utils/retrieval/agentic.py:252-285`. Chat gates
process_recent_conversations and get_daily_recaps_tool, adds enabled apps, supported
advertised device tools and Perplexity, then projects runtime permissions. Standalone
GET instead projects CORE_TOOLS and app schemas, removes config from properties and
required, degrades on load/malformed app schema. Standalone POST authorizes principal,
reloads apps, strips caller config, runs coroutine or DB executor invoke, sanitizes
memory results and returns 200 with error "Tool execution failed" on execution
exceptions. No explicit chat question event or chat loop deadline around standalone
invoke. `routers/agent_tools.py:42-96,118-173`, `utils/retrieval/agentic.py:1567-1582,1663-1710`.

References in the next table are under `utils/retrieval/tools/` where indicated
by the full path. Preserve these domain calls behind ports, including conditional
writes even during stateless generation.

| Capability | Calls, bounds and effects | Source |
|---|---|---|
| Conversation list/search | Page scope takes conversation id and ≤300 title only for conversation type, plus date bounds. Intersect requested dates. Read scoped ID or list, hydrate people, exclude unavailable rows, collect citation/evidence. Search keyword, summary Pinecone ns1 and transcript ns_tchunks sharing query embedding, merge IDs and reread authoritative conversations. Bound 100 rows / 60000 chars. | utils/retrieval/chat_scope.py:16-34,96-140, utils/retrieval/tools/conversation_tools.py:70-125,165-245,418-470,736-887, database/vector_db.py:224-249,1344-1346,1384-1430 |
| Memory list/search | Respect hard scope and channel private filter. Page MemoryService.read to target ≤5000, search ≤20 with up to 3× candidates capped 60. Canonical first, eligible history merge, canonical failure never grants historical access. Keep vector candidates separate from authoritative memory_items. | utils/retrieval/tools/memory_tools.py:234-282,389-475, utils/memory/memory_service.py:2856-2902,3539-3625, database/vector_db.py:351,807-868 |
| Preference and memory changes | Dedup search, private agent-learned system memory with user_stated mapped to manually_added, or replace by ID. Service owns indexing despite compatibility upsert flag. Read before/after for edits, reversible removal distinct from permanent purge, record receipts. | utils/retrieval/tools/preference_tools.py:44-79,140-166,228-316, utils/retrieval/tools/edit_tools.py:130-182, utils/memory/memory_service.py:4760-4778,4817-4891 |
| Task list/create/update | Read action items, optional related conversation, validate aware due instant with one-day grace, leave absent due unset, create and reread. Due reminders request FCM data push (late channel exception). Update checks prior state and rereads, record write. | utils/retrieval/tools/action_item_tools.py:271-300,464-565,662-741 |
| Conversation/person | Read and patch manual title/overview or rename person. Compare encoded prior fields in transaction, check lock/deletion and disarm or rearm summary schedule. | utils/retrieval/tools/edit_tools.py:37-126, database/chat_edits.py:77-163 |
| Recap and daily summary | Resolve recap days and read daily summaries. Settings reads enabled/hour, toggles and sets local hour, may re-enable. | utils/retrieval/tools/daily_recap_tools.py:328-392, utils/retrieval/tools/notification_settings_tools.py:101-138 |
| Fresh processing | Promote pending obligations for 1–6h, 1–20 items. Stage prefix demand-processing:v1: + hashed owner :process_recent_rate NX 30s, pending and queue/ready sorted sets plus obligation records TTL two days, wake processing. Preserve ready=false. | utils/retrieval/tools/demand_processing_tools.py:9-20, utils/conversations/demand_processing.py:33-54,146-210,321-333 |
| Screen, graph, chart | Read summary, semantic screen ns3 or bounded recent scan ≤500 and hydrate screen_activity. Traverse knowledge graph, place chart_data in turn config for terminal persistence. | utils/retrieval/tools/screen_activity_tools.py:459,585-591,734-812, database/vector_db.py:965,1018-1050, utils/retrieval/tools/graph_tools.py:50-81, utils/retrieval/tools/chart_tools.py:25-87 |
| Calendar and Gmail | Read integration/scopes and device meetings, merge calendars. Contacts resolution, Google list/get/create/update/delete, Gmail list and message fetch. Refresh can persist integration on retry. External writes can survive disconnect. | utils/retrieval/tools/device_calendar_events.py:37-40,124-171, utils/retrieval/tools/calendar_tools.py:69-90,213-430,636-660,972,1162,1413, utils/retrieval/tools/gmail_tools.py:42-108,232, utils/retrieval/tools/google_utils.py:44-133 |
| Apple Health | Read apple_health integration for steps, sleep, heart rate, workouts and summary. | utils/retrieval/tools/apple_health_tools.py:63-115,172,232,289,376 |
| Product and web | Product docs lookup, bounded public URL fetch, quote extracted evidence. Perplexity uses gateway web search with 30s request timeout. | utils/retrieval/tools/omi_tools.py:21-73, utils/app_integrations.py:170-211, utils/retrieval/tools/web_tools.py:234-302, utils/retrieval/tools/perplexity_tools.py:71-163 |

**App tools.** SMEMBERS users:{uid}:enabled_plugins, read each app, skip disabled
or invalid, enforce MCP ownership/approval, build schemas. MCP and HTTP actions
check disabled state and breaker, HTTP uses cached users:{uid}:geolocation (30m),
registered transport and signing, 120s client timeout. Record success/failure by
endpoint. Redis app_webhook_health:{app_id}:{endpoint}, app_webhook_disabled:{app_id}
7d, disabled check local 60s, redirect notices. Push owner on redirect or day
one/two warning, at 72h disable in Firestore, evict app cache and notify. No
implicit retry of an uncertain external mutation. `database/redis_db.py:385-389,540-555`,
`utils/retrieval/tools/app_tools.py:42-93,229-287,312-432,462-490,495-546`,
`database/webhook_health.py:13-14,169-204,252-263,288-302`.

**Device handoff.** UUID call, SETEX device_tool_inflight:{uid}:{call_id} 600
before emitting tool frame. Poll every 250ms. Wait min(remaining, max(15,
integer remaining−30)) seconds bounded below at zero. Reject result serialized
by Python json.dumps above 65536 UTF-8 bytes. Lua checks inflight, SETEX
device_tool_result:{uid}:{call_id} 600 and deletes marker atomically. Replay
returns 404. Clear result after read and marker in finally. `utils/device_tools.py:52-77,129-202,228-255,266-317`,
`utils/retrieval/agentic.py:1665-1683`.

**Undo.** Five-minute encrypted presentation/inverse under chat_receipt_payloads
for app scope or chat_sessions/{session}/channel_undo. Fenced transaction writes
payload, chat_receipts pointer and optional chat_edit_audit, later bind message_id.
Owner undo reads pointer and presentation, claims ready unexpired row as running
transactionally after checking session/link. Done replays already_undone and
repairs block. Unclaimable can return unavailable. Apply kind-specific inverse
outside claim, write undo audit, mark done with undone_at, delete payload and
transactionally patch message by logical id. Inverse failure can leave running,
never blindly replay. Return editReceipt with receiptId, targetKind, action,
targetId, summary, undoable false and undoneAt. `utils/messaging/undo.py:16-80,82-179,229-289,427-542`,
`database/chat_receipts.py:6-16`, `models/chat.py:541-557`.

Additional reads include Firebase first name (share fallback Someone), initial
prompt ledger and legacy memory context until migration proof, timezone, iOS/Android
location consent before cached coordinates and city lookup, goals, selected app,
attachment history and cached LangSmith template with inline fallback. Product docs
use generic cache get_github_docs_content_{repo}_{path} via cache:{base64(path)} for 10080s despite the 24h docstring. Receipt recording
prunes up to 100 rows expired for a day. `database/redis_db.py:164-179,504-506`, `utils/users.py:4-12`, `utils/llms/memory.py:42-68`,
`utils/retrieval/agentic.py:825-841`, `utils/llm/chat.py:458-478,514-666`,
`utils/app_integrations.py:170-211`, `utils/messaging/undo.py:143-155`.

First name falls back to Firestore and AI identity, caches users:{uid}:name 3600s.
Prompt intake limit 1000 with local 1024-entry 30s TTL cache. City uses
geocode-city:{lat:.3f},{lon:.3f} for 172800s and Google Maps on miss.
`database/auth.py:82-98`, `utils/llms/memory.py:22-30,132-171`,
`utils/conversations/location.py:180-216`.

## Desktop completions are a separate protocol

Completion is a dictionary. Bound declared and received bytes at 16 MiB before
handler (bad length 400, too large 413). X-Omi-Chat-Contract-Version absent or
1, else 426 Unsupported chat contract version. Echo 1 and X-Request-Id from
X-Omi-Request-Id or generated UUID. X-App-Version and User-Agent inform metrics.
Only literal JSON true selects streaming, with Cache-Control no-cache. Stub mode
returns before quota/metering. `routers/desktop_chat.py:68-70,213-241,1787-1814,1864-1889,1969-1990`.

- Managed mode accepts omitted/blank model, Luna/auto, Sonnet/Opus aliases,
  Haiku/structured and omi-luna-think. Anthropic BYOK diverts to direct except
  thinking. Gateway messages must be role objects, normalize user content and
  missing nonuser content. Forward only frequency_penalty, logit_bias, logprobs,
  max_completion_tokens, max_tokens, metadata, n, presence_penalty, prompt_cache_key,
  prompt_cache_options, response_format, seed, service_tier, stop, stream,
  stream_options, temperature, tool_choice, tools, top_logprobs, top_p, user.
  Structured applies cache opt-out. Thinking strips tools, accepts reasoning_effort
  high (default) or xhigh. Gate public web by request, tool history, latest user
  instruction and assistant settings read, withholding on uncertainty. Managed
  web search switches lane and removes tools. Direct web search max five uses.
  `routers/desktop_chat.py:71-84,246-343,409-486,529-578,641-666,730-785,1677-1693,1814-1854`.
- Direct Anthropic validates exact model map, messages array, maps system/developer,
  user text/images, assistant function calls and tool replies. Preserve dropped
  orphan/malformed rounds and repair metrics. Require remaining user/assistant,
  positive non-bool integer max_completion_tokens else max_tokens default 8192,
  cap 16384, optional numeric temperature and converted tools/choice. Cache control
  ephemeral 1h. Pause-turn continuation at most three times, merge usage.
  `routers/desktop_chat.py:289-295,787-1000,1146-1186`.
- After translation and desktop quota, skip Redis for Anthropic BYOK. Otherwise
  rl:desktop_chat:{uid} 120/60s, fail closed 503 Chat metering is temporarily
  unavailable or 429 detail {error:{message:"Rate limit exceeded",type:rate_limit_error,
  code:429}} with Retry-After. Runtime config 503, invalid parameters 400.
  Gateway semaphore and circuit, record first byte and outcomes. Non-stream upstream
  error 502, open circuit 503. Record question `desktop_chat_completions:{request_id}`
  after accepted upstream on stream, after successful response on JSON. A reused
  ID deduplicates only that counter. Usage is separate customer DB desktop_chat
  bucket, input/output/cache, web requests × $0.01 with partial cost else missing,
  BYOK exclusion. Observe desktop_chat_completion product and journey. No messages
  collection writes. `routers/desktop_chat.py:1212-1286,1552-1652,1659-1675,1853-2032`.

Direct JSON {id:"chatcmpl-…",object:"chat.completion",created:epoch seconds,model,
choices:[{index:0,message:{role:assistant,content:string or null,tool_calls?},
finish_reason}],usage}. Omit empty tool_calls, function.arguments is compact JSON
**string**. end_turn/stop_sequence/default→stop, max_tokens→length, tool_use→tool_calls.
Usage prompt_tokens includes cache creation and reads, completion_tokens, total_tokens,
conditional prompt_tokens_details.cached_tokens and web_search_requests.
`routers/desktop_chat.py:1020-1045,1081-1118`.

Direct SSE emits `data: {compact JSON}\n\n` with object chat.completion.chunk,
same id/model/created, choices index 0, first delta role assistant before provider
accepts, then delta.content or indexed tool_calls name/id and argument fragments,
finish_reason null until final empty delta. Optional usage chunk with choices=[],
then `data: [DONE]\n\n`. Error frame
`data: {"error":{"message":"Upstream provider error","type":"server_error","code":502}}\n\n`
then [DONE]. Shield usage recording, on cancellation schedule known unrecorded
usage and propagate. Gateway JSON passes through. Gateway SSE relays nonempty
bytes as received, separately buffers to LF LF, joins data lines and meters first
usage object. Skip malformed frames for accounting. No added success terminator,
heartbeat or partial chat save. On gateway failure synthesize error and terminator,
on cancellation record cancelled and propagate. `routers/desktop_chat.py:1273-1511,1565-1656,1905-1926`.

## Public transcript questions

Shared forbids extra fields. Strict stripped nonblank conversation_id 1–128,
question 1–2000, required history ≤8 {role user/assistant, content same as question}.
No-store on all responses. Before body parse require gateway mode and configured
audience/invoker (503), Google bearer identity and X-Omi-Public-Chat-Subject
64 lowercase hex (403). Optional X-Omi-User-Id-Token verified with revocation,
invalid raw 401 {reason:invalid_token}. Anonymous minute meters precede body
size checks. Invalid/negative length 400, declared or streamed >80 KiB 413.
`models/conversation.py:107-142`, `routers/public_shared_conversation_chat.py:42-150,156-228`.

- Anonymous fixed-window rl:public_shared_conversation_chat:per_ip:{subject}
  8/min then rl:public_shared_conversation_chat:global:all 20/min. Daily Lua uses
  Redis TIME and sorted sets, prune 24h, check all before adding UUID and PEXPIRE
  24h. Under public_shared_chat:v2: use free:{subject}:{conversation_id} 3,
  conversation:{conversation_id} 60, anonymous_global_daily 3000. Signed uses
  signed:{uid} 30 and signed_global_daily 2000 instead. On signed user lookup
  failure/absence remove reservation from both, 503 or raw 403 {reason:no_omi_account}.
  Denied raw 429 {reason,retry_after} plus Retry-After, meter fault 503. Count
  bounded public_shared_conversation_chat_outcomes_total.
  `utils/conversations/shared_chat.py:14-47,73-151`, `routers/public_shared_conversation_chat.py:53-66,269-296`.
- Resolve owner via memories-visibility:{id} Redis hint (86400s refresh), Firestore
  discovery and bounded public read. Require shared/public, unlocked and live,
  else 404 Shared conversation not found. No general refund after lookup failure.
  If configured check generated compute as signed uid or owner with BYOK disabled.
  Bound quoted transcript to 24000 chars at segment boundaries, append history
  and question. Dedicated gateway-only lane, no stream, max 600 completion tokens,
  circuit/transport/invalid response 503. Return remaining free count or null for
  signed. `database/redis_db.py:579-619`, `utils/conversations/shared_chat.py:154-210`,
  `routers/public_shared_conversation_chat.py:231-252,298-318`, `utils/llm/gateway_client.py:378-429`.

## Chat-first compatibility

Strict objects forbid extra fields. Common source_surface main_chat, control_generation
integer ≥0 and owner_fence StableId (1–128, alphanumeric first, then alphanumeric
or ._:-). Read task workflow control and resolve rollout after owner check.
Materialize/Deferral reject disabled or foreign with 404 Not found, stale generation
409 account generation mismatch. `models/task_intelligence.py:8-11`,
`models/chat_first.py:12-25`, `routers/chat_first.py:50-75`.

- Validate adds run_id, attempt_id, 1–8 discriminated blocks. Manual validation
  inside Body[Any] returns accepted=false, blocks=[] and invalid_request,
  capability_unavailable, generation_mismatch or entity_unavailable. Check
  taskCard unlocked/live task, goalLink existing goal, captureLink live Omi
  capture, conversationLink completed desktop meeting, memoryLink and each
  memoryReviewCard item via memory reads. questionCard validates subject
  (reject cold_start). Stable ID cfb_ plus first 24 SHA-256 hex of
  `uid:generation:model_dump_json(exclude_none=True)`, reject duplicates.
  Return ID plus fields excluding null, no journal write.
  `models/chat_first.py:35-181,462-467`, `routers/chat_first.py:77-191`.
- Materialize adds window_foreground and initial_page_loaded false, receipts,
  rejections, deferrals and cold_start_sequence_terminal_receipts each default []
  max 16. Unique sequence IDs and disjoint unique intent outcomes. V1 excludes
  conversationLink. Both retired, no queue fetch or acknowledgement. Deferral
  adds continuity_key, subject, question and returns UUIDv5 URL namespace over
  `chat-deferral:{uid}:{continuity_key}` with fresh UTC due_at, no state write.
  `models/chat_first.py:306-383,419-440,456-459`, `routers/chat_first.py:194-265`.
- Harness only, hidden from schema. Enforce isolated fixture identity. Prepare
  reads revision, batches reset of intent/deferral/budget, seeds control, goals,
  task, capture, case intents and state. Advance clock adjusts deferrals,
  snapshot reads fixture state and counts. Return fixture_case/revision, expected
  shell, control mode, advanced seconds, materialized/ready/proactive and pending
  counts. Missing capability 404, unprepared 409. Keep out of production.
  `models/chat_first_e2e.py:8-49`, `routers/chat_first_e2e.py:16-68`,
  `utils/task_intelligence/chat_first_e2e_fixture.py:348-386,392-502`.

## Files and video

Multipart route pre-parses and caches form, sizes in binary MiB. File part 50,
voice part 200, parser faults 400 including `Part exceeded maximum size of {n}KB.`.
Video requires multipart (415), ≤32 total, ≤49 files and three fields, part 20,
≤48 stills at 512 KiB each. frame_times must be a JSON array with one finite
non-bool number per frame in [0,36000]. The actual test does not compare
duration_seconds or require sorted times. `utils/multipart.py:20-28,98-114,157-202,225-244`,
`routers/chat_video.py:23-28,43-98`.

1. Copy to UUID temporary basename, unlink input in finally. V2 diverts video/*
   or mp4/mov/m4v/webm/mkv/avi/3gp. Normal image/document upload validates
   type, creates thumbnail where applicable and uses OpenAI Files directly.
   Upload private thumbnails via owner storage gate to {uid}/{basename} with
   private max-age=3600, evict signed cache, remove local thumbnail. Batch-set
   files/{UUID} by 499, sign responses. V1 has no video diversion. Partial
   failure does not roll back provider files or earlier saved videos.
   `routers/chat.py:1533-1673`, `utils/other/chat_file.py:203-237,262-307`,
   `utils/other/storage.py:2483-2511`, `database/chat.py:42-44,701-720`.
2. Clip and frame paths digest distinct frames and run optional decoded audio
   STT concurrently on shared four-thread pool. Cancel pending speech on digest
   exception. Direct upload contact sheet and best-effort filmstrip, poster to
   GCS. Persist row including size, video timings, strip metadata and transcript.
   Unlink optional audio. Reassemble mixed upload order. FileChat fields id, name,
   thumbnail default empty, mime_type, openai_file_id, created_at, thumb_name
   default empty, video nullable. model_dump excludes thumb_name, client_dump
   projects video to duration_seconds. FastAPI response-model validation can
   reintroduce empty defaults, so compare final JSON separately from storage.
   `utils/media/video_upload.py:22-94`, `utils/other/chat_file.py:309-359`,
   `models/chat.py:364-406`, `routers/chat_video.py:31-40,84-98`.
3. On history and upload, owner-check relative and same-bucket GCS URLs, reject
   invalid paths, pass unrelated URLs. Redis `urls:chat_files/{bucket}/{path}`
   stores V4 GET for six days less one second. Reuse with ≥2 days remaining.
   Cache failure signs afresh, signer failure yields empty, flag off returns
   local/public URL. Re-sign metadata attachments.thumbnail and resources
   thumbnailURL/thumbnailUrl, remove rejected keys. `utils/other/chat_file_thumbnails.py:28-105,108-181,196-251`,
   `database/redis_db.py:508-525`.
4. search_files_tool reads owned session, intersects requested file IDs or uses
   linked files. DB chunks IN by 30, newest first, limit min(10,max(9,count)),
   skip malformed. Direct file downloads, optional video window from strip,
   gateway file-chat vision/documents 2048 output tokens, 120s gateway timeout.
   Direct model if disabled/misconfigured or gateway model_not_found, distinguish
   stale provider file. Cleanup rereads session files, best-effort provider
   deletes including strip (30s each), Firestore batch deletes even on provider
   failure. No corresponding GCS thumbnail delete. `utils/retrieval/tools/file_tools.py:146-227`,
   `database/chat.py:722-802`, `utils/other/chat_file.py:37-48,74-169,244-260,360-369,397-500,512-636`,
   `utils/llm/gateway_client.py:699,732-746`.

## Voice and push-to-talk (PTT)

**Common accounting.** Language trims explicit value, auto/multi maps to multi,
otherwise read user language and single_language_mode preference, default multi.
Keywords comma-split, trim, length 2–80, case-insensitive unique first 100.
Duration Lua prunes rolling 86400s, sums signed millisecond entries in sorted
set voice_duration:{uid}, unique :seq counter, both expire after 90000s.
Budget 7200000ms, equality allowed, Redis failure open. Pre-consume REST,
reserve and force-settle delta on WS. Missing WAV duration charges 120s but
provider metrics count only measured time. Exhaustion REST 429 Daily transcription
budget exhausted. `utils/chat.py:126-148`, `routers/chat.py:224-241,473-483,812-839`,
`utils/voice_duration_limiter.py:32-130,140-172,185-253,270-279`.

PTT REST and live also bind watch-only allowance operation. Entitlement and
provider funding determine reservation. One operation across retries, verified
monthly baseline recovery, 30s live lease renewal and transaction settlement
with daily_ptt on billing. Track free_allowance_months, free_allowance_receipts
and free_allowance_operations. Would-refuse telemetry does not itself block
service. `utils/stt/allowance_session.py:1-6,68-141,153-214,224-247`,
`database/free_allowance_leases.py:19,69-78,118-225,247-307,363-438`.

**REST.** Octet stream Q language?, keywords?, encoding=linear16,
sample_rate=16000 [8000,48000], channels=1 [1,2]. Reject declared or actual
>200000000 bytes 413, empty 400. PCM duration truncates bytes/(rate×channels×2)
to milliseconds. Raw VAD/STT skips GCS. Multipart missing files or filenames
400. Stage wav/webm/mp4 first, append converted others, consume summed durations
before processing, join nonempty transcripts with one space. In multi mode
one detected language returns it, several return multi. Preserve Soniox if any
segment used it. Silence returns empty transcript with expected silence outcome.
Settle allowance in finally, persist enabled PCM parity capture and clean local
files. `routers/chat.py:600-762,785-920`, `utils/chat.py:265-350`.

WAV worker stages in temporary syncing bucket with owner gate, custom time
now+1 day, signs for 15 minutes and schedules generation-bound deletion on
sign failure or worker finally after VAD/provider, including on caller cancellation.
Runtime failure detail {error,outcome,provider,retryable,message} maps stt_invalid_input
400, stt_timeout 504, stt_provider_configuration_error 503, stt_empty_unexpected,
stt_upstream_error and stt_provider_budget_exhausted 502 (last uses upstream
outcome). `utils/other/storage.py:651-692`, `utils/chat.py:152-264`,
`utils/stt/outcomes.py:23-49,88-106`.

**Voice answers.** Enforce chat quota before decoding. Only first decoded WAV
consumes duration and gets transcribed. After headers, no speech emits compact
`error: {"error":"no_speech","outcome":"expected_silence","provider":"…","retryable":true,"message":"No speech was detected."}\n\n`.
Early transcription exception emits compact failure detail after error prefix.
No done in these branches. On success link existing current session, add human,
before forwarding message frame record best-effort question
`v2_voice_messages:{human_id or first_wav}`. Use ten reversed main messages,
no app, uncited graph. Resolve current session again for AI, link/add and hydrate
up to five cited cards. Suppress staged plain error in favor of single done.
Empty final answer uses generic fallback. No matching voice question release.
Late exception can propagate. Shield temporary cleanup.
`routers/chat.py:425-574`, `utils/chat.py:500-705`.

Register answer push before done even on degraded terminal persistence.
Response finally dispatches at most once under shield after send returns or
fails, 2s timeout, no uncertain retry. High-priority client-displayed chat_answer,
title omi says, plugin omi, navigate /chat/omi, message ID, plain text and
dedup tag. Read FCM tokens, remove permanent failures and emit invalidation
analytics. Text route has no equivalent answer push.
`utils/chat.py:602-649,707-743`, `utils/voice_answer_delivery.py:14-64`,
`utils/notifications.py:214-244,270-398,455-482`, `database/notifications.py:396-465`.

**WebSocket.** Verify upgrade on critical executor, bind telemetry, deletion,
cutover, plane and validated BYOK in async context. Token refresh 4001, relogin
4004, invalid 1008, BYOK 4003, deletion 4005, cutover 4006, unavailable 1013.
No U activity writes. After accept require linear16 mono 8–48 kHz, inline
voice:transcribe_stream limiter fails open. Reserve up to 120000ms atomically
before connect. Reject validation, rate, budget, 60s audio idle and post-finalize
audio with 1008. Skip >5 MiB frames. Buffer 30ms PCM chunks, only count accepted
upstream bytes toward final settlement. Text `finalize` flushes, drains and
bills once, then continues reading. Queue forwards JSON segment arrays with
speaker, start/end seconds, text, is_user and nullable person_id. No chat rows.
Exclude failed providers on reselection, max two failovers. Terminal upstream
failure sends service_status with status stt_failed, status_text, outcome,
provider, retryable and reason then closes 1011. Connect failure can close 1011
directly. On exit flush and drain healthy tail, settle once or refund undrained
reservation even during failed close. Signal sender sentinel, wait 2s then cancel,
finalize journey and parity capture. `utils/other/endpoints.py:51-54,137-150,472-501,530-604`,
`routers/chat.py:970-1073,1096-1127,1146-1321,1341-1530`, `utils/stt/live_failure.py:56,590-618`.

## Proposed Go delivery and verification

Use one unit per route group under internal/api, pure rules for field presence,
scope, ordered effects, framing, visibility, revision decisions and charge state.
Domain ports take the shell Call. Put Firebase, Firestore, Redis, GCS, gateway,
direct SDK, Pinecone, integrations and FCM in adapters wired by cmd. Paid worker
steps use guarded operation identities. Keep user content out of jobs and logs.
`../backend-go/AGENTS.md:8-17,27-46`.

**Prerequisites to land or prove in internal/platform first**

- Reuse apix policies, GateEnforced, header allowlists, StreamWithCall and
  StreamWriter.Flush. Never retain the handler Call after return. Classify U GET
  as EffectMutation for activity and recovery. MountReadOnly cannot serve it.
  Extend admission for ordered activity/BYOK/plane/rollout, preparse public
  metering, streaming multipart limits, WS upgrade and after-send shielded
  cleanup. Prove exact FastAPI validation/detail mapping and nonstandard frames.
  `../backend-go/internal/platform/apix/README.md:3-22`,
  `../backend-go/internal/platform/apix/effects.go:8-39`,
  `../backend-go/internal/platform/apix/types.go:110-150`.
- Build on docstore fencing and crypt. Need scoped projected scans, snapshot
  cursors, multi-get hydration, aggregate counts, transaction/batch transforms,
  update-time preconditions, deletion-aware customer plane and Python-compatible
  encryption. Prove redisx supports the required Lua, sorted sets and TTLs.
  Expose operation receipts separately from token telemetry and plan admission.
- Share bounded executor equivalents, injected clock/UUID, cancellable provider
  streams, generation-specific scratch cleanup, signing and scoped background
  work. Keep prompt and tool policies in family rules. Require gateway lane,
  usage and cancellation conformance before enabling managed traffic.

| Slice | Independently switchable scope | Required replay before rollout |
|---|---|---|
| 1 | History, sessions GET, count, reconcile, shared GET, metadata signing | Legacy missing timestamps, tied rows, >1000 hidden, malformed, encrypted, scoped cursor, deletion, U effects and signer cache. |
| 2 | Session writes and desktop Save/delete, reports, ratings and shares | Race same/mismatched ID, stale/higher journal, preview conflict, app aliases, partial batch, ledger and analytics failure. |
| 3 | Chat-first validation and retired responses, public transcript and greeting/title behind separate flags | Disabled generations, exact empty arrays, public preparse rate and refunds, budget errors. Enable mobile clear only with greeting and file cleanup. |
| 4 | File POSTs and video, then file search | Mixed order, rejected later file, stale ID, URL expiry, oversized form, interrupted STT and upload cleanup. |
| 5 | Desktop completion JSON then SSE | Managed/direct/BYOK, replay split frames, tool history repair, pause continuation, usage-only tail, cancellation at acceptance. |
| 6 | Tool discovery, invocation and undo, stateless reply, then mobile turns with device callback | Record adapter fixtures, shadow with simulated writes, tool order, receipts, deadline before/after text, midnight release, disconnect at each frame, failure after AI add. |
| 7 | PTT REST, WS, then voice answers | PCM and multipart silence, concurrent reservations, failover drain/refund, disconnect at done, one push. |

For each switch compare status, headers, decoded JSON **and** raw frame boundaries,
ordered store operations and resulting emulator state with injected clock and IDs.
Use real Firestore emulator and Redis for contention and TTL, recorded provider
responses for failures. Roll back by host/method/path to Python for new requests,
drain in-flight streams on their original owner, keep device callback keys shared.
Do not dual-write user turns, trigger real tools in shadow or silently repair
observed quirks. Treat changes to billing, persistence or disclosure as separate
reviewed decisions.
