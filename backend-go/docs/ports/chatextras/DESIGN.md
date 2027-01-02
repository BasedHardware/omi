# Chat extras

Dark HTTP unit at Python revision e3483f333da38d49c2adb821e5837684e258628b.
No binary imports it. All paths below are relative to backend/. Every route
requires a tenant and GateEnforced. Auth follows route_policy_manifest.yaml:137,
1976–2090, 3245–3266 and 4157–4188. The legacy realtime policy at
route_policy_manifest.yaml:678 and 1185–1190 has unknown mechanisms, so this
unit requires Firebase there. The Go shell owns authentication, BYOK validation,
body bounds, cancellation and initial deletion admission. Only the three
rate-limited handlers spend Redis counters, to preserve the order below.

## Routes and side-effect ledger

| Method | Path | Python source | Success and effects |
|---|---|---|---|
| POST | /v1/chat-first/blocks/validate | routers/chat_first.py:148–191 | 200 typed receipt. Reads control and referenced entities. No journal write. |
| POST | /v1/chat/materialize-prompts | routers/chat_first.py:194–212 | 200 empty intents only. |
| POST | /v2/chat/materialize-prompts | routers/chat_first.py:215–241 | 200 empty intents, receipt_outcomes and rejection_outcomes. |
| POST | /v1/chat/deferrals | routers/chat_first.py:244–265 | 200 released receipt and current UTC due_at. No scheduling. |
| POST | /v1/chat/receipts/{receipt_id}/undo | routers/chat_receipts.py:13–23 | 200 block and status, 404 malformed or missing, 409 forbidden. Claims, restores, audits and updates a message. |
| POST | /v2/files/video | routers/chat_video.py:43–98 | 200 singleton file array. Spends upload budget, processes frames, persists metadata and signs thumbnail. |
| POST | /v2/chat/generate-reply | routers/chat_generation.py:37–122 | 200 text and nullable app_id. Spends send budget, checks quota, resolves app, drains generation. No question, message or session. |
| POST | /v1/screen-task/gate | routers/desktop_task_gate.py:24–91 | 200 extraction decision. Stop, floor, burst, daily and managed-compute checks precede inference. |
| GET | /v1/screen-task/admission | routers/desktop_task_gate.py:94–107 | 200 enabled and lease_seconds 55. No budget or inference. |
| POST | /v2/realtime/session | routers/desktop_realtime.py:148–200 | 200 ephemeral token, best-effort session metadata. No question increment. |
| POST | /v2/realtime/usage | routers/desktop_realtime.py:206–304 | Empty 204, empty 502 on recording failure. Atomically stores usage and optional event. |

## Implicit state

* The authenticated owner is the only path authority. Chat-first compares the
  owner before the control generation (routers/chat_first.py:64–74). A missing
  control starts at zero. The universal rollout includes off-mode accounts.
  Task, goal, capture, completed desktop meeting and every memory row are
  checked as in routers/chat_first.py:77–145. Cold-start input cannot be
  journaled. The seven schemas are in models/chat_first.py:16–182. Stable IDs
  hash owner, generation and ordered compact JSON including defaults but
  excluding nulls (models/chat_first.py:462–467). Duplicate IDs reject the
  entire batch. A schema failure is a 200 invalid_request for validation and
  a 422 for prompts or deferrals. Retired materialization still validates the
  disjoint outcome lists (models/chat_first.py:306–382). UUIDv5 depends on
  owner and continuity key, never the retry time (models/chat_first.py:423–440).
* Receipt pointers live at users/{uid}/chat_receipts/{id}. The encrypted
  presentation and payload live in chat_receipt_payloads or the session's
  channel_undo subcollection (utils/messaging/undo.py:24–80,229–290).
  A linked session must still match channel identity, generation and owner.
  Snapshot restore compares only reversible fields (database/chat_edits.py:14–35,93–119).
  A task commit increments ail:ver:{uid} with seven-day expiry, fail open
  (database/action_items_cache.py:102–123). Person generation changes atomically.
  Canonical memory inverses, reminder reconciliation, conversation refresh and
  projections are domain effects (utils/messaging/undo.py:427–541). The
  injecting Go implementation must fence any further writes and check memory
  versions. No raw credential, OCR text or inverse is logged.
* Video accepts at most 48 images of 512 KiB, one audio part up to 20 MiB,
  three scalar fields and 32 MiB total (routers/chat_video.py:23–28,57–98).
  Times must fall within 0–36000 before clipping to positive duration and checking order. JPEG and PNG headers are limited to 2048² pixels (utils/media/video_frames.py:468–503).
  The media port digests, transcribes and uploads. Only the overview file,
  strip metadata and encrypted transcript survive in users/{uid}/files
  (utils/media/video_upload.py:29–51,78–95, database/chat.py:701–719).
  The public video object contains duration alone (models/chat.py:381–406).
  CachedMedia accepts canonical owner paths, reuses signatures with 48 hours
  remaining and evicts after deletion (utils/other/chat_file_thumbnails.py:108–181,
  database/redis_db.py:508–529). Signer failures return an empty thumbnail.
* Generation request bounds follow models/chat.py:822–838. A missing or unusable
  app yields 404. The generator receives prior turns plus a final human turn
  in chronological order, with no session. The callback error takes precedence
  over any staged answer, missing answer gives 502, and numeric citations are
  stripped on success (routers/chat_generation.py:56–122).
* Desktop stop takes precedence over floor. Only consistent macOS identities
  below build 12435 are refused (utils/llm/desktop_reservation_policy.py:43–77,
  utils/llm/screen_task_admission.py:28–56). Related tasks are clipped to 512
  code points after validating their 576-character bound. The judge owns
  classification and audit sampling. Stopped admission disables the lease.
* Mint names the model in its response. OpenAI requests with server_model=true
  get the current model; the rest get gpt-realtime-2, which released apps dial
  by name. Of those, a Mac or Windows app below OpenAIVoiceMinimum (Python:
  OPENAI_VOICE_MIN_MACOS_VERSION, OPENAI_VOICE_MIN_WINDOWS_VERSION) gets the
  provider_not_configured 503 and switches to Gemini voice. Gemini uses models/gemini-3.1-flash-live-preview. Gemini has
  one use, a two-minute start window and a thirty-minute lifetime. OpenAI expiry
  is compact JSON rendered as a string. Only SHA-256(token) identifies the
  session document (routers/desktop_realtime.py:56–102,126–145).

## Quota and idempotency traps

Redis uses rl:{policy}:{uid} with atomic INCR and first-hit EXPIRE. Denials
also spend attempts (database/redis_db.py:1209–1230). Default limits from
utils/rate_limit_config.py:140,150,175–176 are 120 sends and 40 uploads per
hour, fail open, and 30 gate attempts per minute followed by 6000 per day,
fail closed. The second refusal cannot refund the first. Gate refusals carry
X-Omi-Retryable false and rate refusals include Retry-After
(utils/llm/screen_task_admission.py:72–85, utils/other/endpoints.py:780–809).

Monthly reads current UTC month daily documents and counts root questions,
legacy fallback calls and desktop cost exactly once per source
(database/user_usage.py:45–62,174–263). Catalog facts, funded exhaustion,
validated BYOK and shared ladder meter come from the billing port. Shared
caps override BYOK. Finite zero blocks immediately. Legacy overage is allowed
below funded limits. Realtime never exempts BYOK or provisions Free. Session
also checks realtime funded admission (utils/subscription.py:909–1019,
utils/ladder_v1.py:77–93, utils/generated_compute.py:113–137).

Usage checks admission even on retries and zero reports. Clamp negatives
independently. Cached tokens count again in telemetry totals, while pricing
allocates cache text-first and rounds half-up to micro-USD. Client model is
ignored and unknown providers use Gemini (utils/llm/realtime_usage.py:99–122,
324–371). Nonempty turn IDs hash uid:realtime_hub:{turn_id} across days.
One backend_chat question and desktop token/cost telemetry share the transaction.
Without an ID each report increments desktop_chat and its account breakdown
(database/llm_usage.py:300–332,335–388,659–728).

## Crash and race table

| Interruption or race | Durable result and retry |
|---|---|
| Deletion starts after shell admission | Each Firestore mutation reads the marker inside docstore.Fenced. A conflict retries or refuses. Redis attempts may remain. |
| Control changes after validation | No journal is written. Local kernel owns its own generation check. |
| Two ready receipt claims | One becomes running. Expired or running returns unavailable. A changed target refuses restoration and leaves running. |
| Crash after inverse | Never replay running. Done and audit commit together, erase payload. A done retry repairs message content_blocks by public ID. |
| Upload succeeds before file commit | A failed write requests orphan deletion and cache eviction. Process death can leave an orphan. No background work. |
| Mint succeeds before record | Metadata failure does not suppress the token. Retrying mint can create a second session. |
| Two stable usage reports | One event wins. No partial cost or question. Admission remains a separate snapshot so different turns can race at the cap. |
| Redis outage | Gate returns 503. Send and upload continue. Task cache invalidation is best effort. |

## Dark integration limits

The composition root must inject trusted catalog and retrieval, model, canonical
memory, refresh and media implementations. No credential lookup or network client
for those services is included. The tests substitute those boundaries only.
The JSON decoder uses bounded Go numbers and emits a compact validation detail
instead of reproducing every Pydantic coercion and error string. Transport errors
are sanitized. The shell applies body limits before handler logic. Operational
boosts, shadow mode, dynamic stop refresh and locale-specific copy require
configuration from the future host. No production route is mounted.
