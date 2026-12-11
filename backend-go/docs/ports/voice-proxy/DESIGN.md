# voice-proxy: STT/TTS proxy, voice preference, auto model pick, legacy desktop release feed

**Rev 2 (2026-12-11), docs only.** Public-doc wording hygiene: the security finding is referenced
once, by the `SECURITY-FINDING:` line; M2, M4, M9, C8 and C10 state only the Go contract.
Accuracy fixes: V9 and V10 `detail` strings and V9 `Retry-After` fallbacks, the V11/V12 401,
V12 channel and validation refusals, M5 (Python records no TTS usage meter), and the Slice 1
snapshot departure now covers propagation delay. Key custody splits `RELEASE_SECRET` into its
own approval.

DESIGN: One Go unit, `voice-proxy` (package `internal/api/voiceproxy`), for the 12 routes of
`routers/stt.py`, `routers/tts.py`, `routers/auto_model.py` and `routers/desktop_tts_updates.py`.
Slice 1 ports the seven routes that make no paid vendor call per request and hold no shared
secret: three tracked reads, one user-owned preference write, one daily-cached model pick and
the public release feed. Slice 2 ports the three paid proxy routes and the two secret-authed
release writes. Slice 2 stays on Python until every gate in
[Slice 2 gates](#slice-2-gates) is met. No route takes traffic before G1–G3
(`docs/ports/README.md`).

Python reference: `origin/main` `eac3c43b5b1de4b8f2b3f047804f960d047016b7`. Integration base:
`origin/go-port/integration` `86d97bfbbd99c5d43514f67e66ce273cb5971fe8`. Citations without a
directory are under `backend/`. Written 2026-12-11. Production configuration, traffic and data
were not read; every "production state" below is unread.

SECURITY-FINDING: count=12 (redacted — see private tracker SCA-8351)

## Route inventory

Auth abbreviations:

- `uid`: `get_current_user_uid` (`utils/other/endpoints.py`), which applies the account fences
  G1–G3. The BYOK middleware (`utils/byok.py:191-231`) runs first and answers 403 to headers
  that don't match the enrolment.
- `uid+rl(P)`: `uid` wrapped by `with_rate_limit(..., P)` (`utils/other/endpoints.py:822-849`),
  one Redis call per request. The policy table is `utils/rate_limit_config.py`:
  `stt:transcribe` = 60 per 3600 s (line 155), `tts:synthesize` = 300 per 3600 s (line 328).
  `RATE_LIMIT_BOOST` and `RATE_LIMIT_SHADOW` apply.
- `public`: no dependency.
- `secret`: header `X-Release-Secret`, compared with env `RELEASE_SECRET` by
  `_release_authorized` (`routers/desktop_tts_updates.py:169-171`). An unset or empty
  `RELEASE_SECRET` refuses every request.

Every route is mounted by `app_roles.py` (`Mount(auto_model)` line 201, `Mount(stt)` 292,
`Mount(tts)` 293, `Mount(desktop_tts_updates)` 307) with no path prefix.

| # | Method | Path | Python | Auth | Money / quota / limit gates | Upstream vendor | Payload | Slice |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| V1 | GET | `/v1/tts/voices` | `routers/tts.py:65-70` | uid | none | none | JSON catalogue from `config/assistant_voices.py` | 1 |
| V2 | GET | `/v1/users/voice` | `routers/tts.py:73-75` | uid | none | none | JSON `{voice_id}` | 1 |
| V3 | PATCH | `/v1/users/voice` | `routers/tts.py:78-82` | uid | none | none | JSON in/out | 1 |
| V4 | GET | `/v1/auto/model-pick` | `routers/auto_model.py:99-127` | uid | none per request; at most one successful vendor fetch per process per 24 h | Artificial Analysis `GET /api/v2/data/llms/models` (`auto_model.py:36,65-68`) | JSON | 1 |
| V5 | GET | `/appcast.xml` | `routers/desktop_tts_updates.py:288-296` | public | none | none | `application/xml`, `Cache-Control: max-age=300` | 1 |
| V6 | GET | `/updates/latest` | `routers/desktop_tts_updates.py:299-313` | public | none | none | JSON | 1 |
| V7 | GET | `/download` | `routers/desktop_tts_updates.py:316-325` | public | none | none | 307 redirect | 1 |
| V8 | POST | `/v1/stt/transcribe` | `routers/stt.py:137-306` | uid+rl(`stt:transcribe`) | body ≤ 200,000,000 B; probed duration; transcription allowance (402), checked twice; 4-slot upstream semaphore, 30 s wait (503); usage write | Parakeet `POST {HOSTED_PARAKEET_API_URL}/v2/transcribe`, or Modulate batch when `STT_GPU_FLEET_OFF` | multipart upload in, JSON out | 2 |
| V9 | POST | `/v2/tts/synthesize` | `routers/tts.py:92-262` | uid+rl(`tts:synthesize`) | generated-compute admission (402) when configured; text ≤ 5,000 chars; Redis 50 req/60 s and 10,000 chars per local day (429); 32-slot semaphore | Gemini TTS SSE (`utils/tts.py:33-36`), or ElevenLabs when `TTS_PROVIDER=legacy` | JSON in, streamed `audio/mpeg` out | 2 |
| V10 | POST | `/v1/tts/synthesize` | `routers/desktop_tts_updates.py:190-285` | uid | generated-compute admission (402) when configured, BYOK-exempt on the legacy path; text ≤ 4,096 chars; Redis 20 req/60 s and 50,000 chars per local day (429), skipped for a validated OpenAI BYOK key on the legacy path | Gemini TTS SSE, or OpenAI `gpt-4o-mini-tts` when `TTS_PROVIDER=legacy` | JSON in; `audio/mpeg` streamed (Gemini) or buffered (OpenAI) | 2 |
| V11 | POST | `/updates/releases` | `routers/desktop_tts_updates.py:328-336` | secret | none | none | JSON; one Firestore add | 2 |
| V12 | PATCH | `/updates/releases/promote` | `routers/desktop_tts_updates.py:339-357` | secret | none | none | JSON; one read, one update | 2 |

Routes V8 and V10–V12 are listed in `route_policy_manifest.yaml` (lines 1135-1165 and 694-737,
1183-1191). V1–V3 are at lines 427-498. V4 and V9 have no row in that file on this ref.

### Why the split falls here

Slice 1 has no per-request vendor spend, no reservation or meter, and no secret beyond the
existing Artificial Analysis key ref. Its writes are a single user-owned merge (V3). Slice 2
holds every vendor key that bills per request (Gemini, ElevenLabs, OpenAI, Modulate and the
internal Parakeet fleet) and the release-write secret. A Go bug there costs money, or ships
a desktop update to every client.

## Python behaviour being replaced

### Slice 1

**V1 voices.** Returns `{"voices": [{"id": v, "name": v} for v in ASSISTANT_VOICES], "default_voice_id": "Charon"}`
(`config/assistant_voices.py:3-36`). No reads. The id is unused, but auth and its fences still
apply.

**V2 get voice.** Reads `users/{uid}` once from the data-plane client
(`database/voice_preferences.py:11-16`). A field `assistant_voice_id` that is missing or not in
`ASSISTANT_VOICE_IDS` answers `Charon`. A missing user document also answers `Charon`.

**V3 set voice.** Body `{voice_id: str}` (required; non-string → 422). The value is normalised
the same way: anything not in the catalogue becomes `Charon`, with no 400. One `set(..., merge=True)` of
`assistant_voice_id` on `users/{uid}` (`voice_preferences.py:19-23`). The response echoes the
stored value. The write creates the document if it is absent.

**V4 model pick.** `uid` must be non-blank, or 401 (`auto_model.py:102-103`). A process-global
cache `{provider, ts, detail}` has a 24 h TTL and an `asyncio.Lock` with a double-check
(`auto_model.py:38-39,105-121`).

On a miss, `_fetch_and_score` runs:
- With no `ARTIFICIALANALYSIS_API_KEY`, the pick is `geminiFlashLive` with reason
  `no ARTIFICIALANALYSIS_API_KEY; default to Gemini`.
- Otherwise it makes one GET with a 20 s timeout. The score of each provider is
  `0.65*clamp(q,0,100)/100 + 0.35*clamp(s,0,250)/250`, taken over models whose slug contains
  `gemini-3-5-flash` (`geminiFlashLive`) or `gpt-5` (`gptRealtime2`), rounded to 4 places.
  On a tie, the first key in `PROXY` order wins. No match: `geminiFlashLive` with reason
  `no matching AA models`.

Any exception while the cache is empty stores `geminiFlashLive` with reason
`model scoring fetch failed; default to Gemini`. The response is
`{provider, updated_at: ts, detail, attribution: "https://artificialanalysis.ai/"}`
(`models/auto_model.py`). The cache must be served, not refetched per request: the vendor's
terms require it (`auto_model.py:17-23`).

**V5–V7 release feed.** Shared reader: `desktop_releases` ordered by `build_number`
DESCENDING, streamed (`database/serving_query_reads.py:33-35`). Each document is validated as
`ReleaseInfo` (`desktop_tts_updates.py:54-64`), and a document that fails validation is
silently skipped (`:140-147`).

- **V5** keeps, for each channel, the first release with `is_live`. The channel is `channel` or
  `"staging"` (`:91-92`). The XML is built by `_appcast_xml` (`:103-137`):
  - Every interpolated value is escaped.
  - The changelog becomes `<ul><li>…</li></ul>`, or `<p>Bug fixes and improvements.</p>` when
    empty, inside CDATA, with `]]>` split.
  - `sparkle:os` is the raw `platform` query (default `macos`), escaped.
  - `<sparkle:channel>` is emitted when `channel != "stable"`. That includes a stored null,
    which is emitted as `staging`.
  - `<sparkle:criticalUpdate />` is emitted when `is_critical`.

  A read failure answers 503 `text/plain` "Desktop update feed is temporarily unavailable".
- **V6** answers the first release with `is_live and channel == "stable"` (a stored null is
  *not* stable here) as `{version, build_number, download_url, is_critical}`. A read failure is
  500 "Failed to fetch releases". No such release is 404 "No live releases found".
- **V7** picks the same release and answers a 307 to `manual_download_url` (stripped) if it is
  non-blank. Otherwise a `download_url` ending in `/Omi.zip` is rewritten to `.../Omi.dmg`, and
  any other `download_url` is used unchanged (`:95-100`). Errors are as for V6.

This feed is separate from `/v2/desktop/appcast.xml`, which belongs to the `updates` unit.

### Slice 2 (described for the Opus review; not built in Slice 1)

**V8 STT proxy** (`routers/stt.py`). The decorator `@allowance_operation('one_shot', live=False)`
(`:138`, `utils/stt/allowance_session.py:224-247`) binds a watch-only ledger scope. The steps
run in this order:

1. **Provider.** `gpu_fleet_off()` (`config/live_stt_gpu_fleet.py:12-14`) selects `modulate`,
   else `parakeet`. A missing `MODULATE_API_KEY` or `HOSTED_PARAKEET_API_URL` answers 503
   (`:146-153`).
2. **Size.** `Content-Length` > 200,000,000 → 413. `file.size` > 200,000,000 → 413.
   `size == 0` → 400. An unknown size is measured by a bounded read (`:160-177`).
3. **Duration.** A probe subprocess (`utils/stt/duration_probe.py`) runs PyAV on the spooled
   file descriptor (`:58-108`). Its exit codes: 2 → 400 "Cannot determine audio duration",
   other nonzero → 503. It has a 20 s deadline (503) and its own 4-slot semaphore
   (`utils/http_client.py:469-470`). The result is `ceil(container duration seconds)`, which
   must be > 0.
4. **Admission #1** (`:111-117`). `resolve_transcription_allowance(uid, source=X-App-Platform, byok_active=False)`
   (`utils/subscription.py:1590-1686`):
   - A transient reason (`allowance_unavailable`, `usage_invalid`) answers 503.
   - An allowance that isn't managed, or `seconds > remaining_seconds`, answers 402.
   - BYOK never exempts this route.
5. **Slot.** `stt_proxy` semaphore, 4 per process, with a 30 s wait, else 503 (`:193-200`;
   `http_client.py:465-466`).
6. **Admission #2.** The same check again, inside the slot (`:204-206`).
7. **Body.** A bounded read into memory, re-checked for empty or oversize (`:211-216`).
8. **Ledger.** The scope's `reserve_async(provider)`, an observation that never refuses
   (`allowance_session.py:130-139`).
9. **Upstream call.**
   - Modulate: `vendor_proxy_payload` (`utils/stt/proxy_vendor.py`). Error kinds
     `credit_refusal`, `rate_limited`, `breaker_open` and `timeout` answer 503, and any other
     kind answers 502.
   - Parakeet: one multipart POST through the `stt_proxy` client (300 s read, 4 connections, no
     keep-alive; `http_client.py:644-662`), with fields `file` (sanitised filename,
     `:120-134`) and `diarize`:
     - a transport error answers 502;
     - an upstream 413 or 503 is forwarded with the upstream `detail`, or "Transcription
       failed upstream";
     - any other status ≥ 400 answers 502;
     - a success body that isn't JSON answers 502.
10. **Meter.** `record_usage(uid, transcription_seconds=seconds, usage_metadata={funding: omi, provider, source: parakeet_proxy})`
    (`utils/analytics.py:67-130`), with no idempotency key. A failed write is logged and the
    transcript is still returned (`:286-298`).
11. **Settle.** On any failure before the upstream call completes, the scope is closed and
    billed 0 (`:300-306`).

The response is the upstream JSON verbatim, `{text, segments[], detected_language}`. The route
timeout is overridden to 350 s (`main.py:198`, `HTTP_STT_TRANSCRIBE_TIMEOUT`).

**V9 mobile TTS** (`routers/tts.py:103-262`). Body `models/tts.py:21-31`: `text` has 1–5,000
chars. `voice_id`, `model_id`, `output_format` and `voice_settings` have defaults. The steps:

1. **Admission.** When generated compute is configured,
   `require_generated_compute(uid, 'desktop_tts', allow_byok=False)` runs and answers 402 with
   the `usage_budget_exhausted` body (`utils/generated_compute.py:113-137`).
2. **Voice.** The `voice_id` comes from the body if it was set explicitly, else from V2's read.
   It must be alphanumeric with 1–128 chars, else 400.
3. **Text.** `text.strip()` must be non-empty (400) and ≤ 5,000 chars (400).
4. **Limiter.** `check_tts_rate_limit_for_user` (`database/redis_db.py:1272-1368`) runs one Lua
   script over two keys:
   - `tts:burst:{uid}`, a ZSET over a 60 s window;
   - `tts:chars:{uid}:{YYYYMMDD in the user's stored time zone}`, a counter that expires at the
     next local midnight.

   The limits are burst 50 and daily 10,000. A rejected request adds nothing. An accepted one
   adds 1 burst entry and `len(text)` chars. Status 1 answers 429 "Rate limit exceeded: too many
   TTS requests. Try again in 60 seconds." with `Retry-After: {retry_after or 60}`. Status 2
   answers 429 "Daily TTS character limit exceeded. Resets at midnight in your time zone." with
   `Retry-After: {retry_after or 3600}`, where `retry_after` is the seconds to local midnight
   (`:139-151`). Go's limiter-unavailable behaviour is M4.
5. **Provider.** `get_tts_provider()` reads `TTS_PROVIDER` at request time; a value other than
   `gemini` or `legacy` answers 503 "TTS service not configured".
6. **Upstream call.**
   - Gemini: `open_gemini_mp3_stream(client='mobile')` (`utils/tts.py:401-461`):
     - it takes a 32-slot semaphore and opens one streaming POST with a 60 s timeout;
     - a missing Gemini configuration answers 503 "TTS service not configured";
     - an upstream status ≥ 400 answers that status as "TTS upstream error";
     - after a 200, it validates the first PCM chunk before the headers go out, then
       transcodes to MP3 128k through an `ffmpeg` subprocess;
     - unavailable or bad-response errors answer 502 "TTS upstream unavailable".
   - Legacy: one ElevenLabs streaming POST with `xi-api-key`. The voice path segment is the
     constant `DEFAULT_VOICE_ID`. The body is built from the request's TTS fields
     (`:185-191`). A status ≥ 400 is forwarded with "TTS upstream error", and the stream is
     piped through (`:175-262`).

**V10 desktop TTS** (`routers/desktop_tts_updates.py:200-285`). Body `{text, voice_id?, instructions?}`
(`:48-51`). The steps:

1. **Text.** `strip` must be non-empty (400) and ≤ 4,096 chars (400).
2. **Provider.** As in V9, but the 503 `detail` is "TTS service is not configured".
3. **Voice.** An empty `voice_id` reads the stored voice.
   - Legacy: a voice that isn't one of the 13 OpenAI voices becomes `cedar` when it is a valid
     name, else 400.
   - Gemini: the name must match `[A-Za-z0-9_-]{1,128}`, else 400.
4. **Admission.** When generated compute is configured,
   `require_generated_compute(uid,'desktop_tts', allow_byok=legacy, provider='openai')` runs.
5. **Limiter.** Unless the request is legacy with an `openai` BYOK key, the same Lua runs with
   burst 20 per 60 s and daily 50,000. Status 1 answers 429 "TTS burst rate limit exceeded" and
   status 2 answers 429 "TTS daily character limit exceeded", both with no `Retry-After`. Go's
   limiter-unavailable behaviour is M4.
6. **Upstream call.**
   - Gemini: as V9 with `client='desktop'` and `style=instructions`, but with different `detail`
     strings: a missing configuration answers 503 "TTS service is not configured", an upstream
     status ≥ 400 answers that status (401 mapped to 502) as "Gemini TTS request failed", and
     unavailable or bad-response errors answer 502 "Gemini TTS request failed" (`:250-265`).
   - Legacy: OpenAI `audio/speech` with model `gpt-4o-mini-tts`, `mp3`, optional `instructions`,
     using the BYOK key or `OPENAI_API_KEY`:
     - up to 3 attempts on statuses {408, 425, 429, 500, 502, 503, 504, 529} or a transport
       error (`:174-187`);
     - a final error status is forwarded with "OpenAI TTS request failed";
     - a success is buffered whole, then returned.

The two TTS routes share the Redis keys of step 4 in V9 but pass different limits. Characters
spent on one count against the other.

Both release writes first check the secret: a missing or wrong `X-Release-Secret` header, or an
unset or empty `RELEASE_SECRET`, answers 401 "Invalid or missing X-Release-Secret header"
(`:330-331`, `:341-342`).

**V11 create release.** Body `CreateReleaseRequest` (`:67-76`): extra fields are ignored and
`build_number ≥ 0`. With the secret: `published_at = now UTC isoformat`, then
`desktop_releases.add(...)` with an auto id. The answer is 201
`{success, doc_id, message: "Release v{version} created successfully"}`. Any write error is
500 "Failed to create release".

**V12 promote.**
1. Read `desktop_releases/{doc_id}`.
2. Missing → 400. A stored document that fails `ReleaseInfo` validation → 400.
3. Channel transitions are `staging→beta` and `beta→stable` (a stored null counts as
   `staging`). Any other channel, `stable` or an unknown value, answers 400 (`:155-166`).
4. `ref.update({"channel": new})`, with no transaction. Every failure is 400 "Failed to promote
   release".

The answer is `{success, doc_id, old_channel, new_channel, message}`.

## Go design

### Slice 1 (this lane builds next)

Package `internal/api/voiceproxy`, mounted from `cmd/parityd/unit_voice-proxy.go` with
`k.Serve`. Ports:

| Port | Shape | Backing | Notes |
| --- | --- | --- | --- |
| `VoicePrefs` | `Get(ctx, uid) (string, error)`, `Set(ctx, uid, v) (string, error)` | data-plane Firestore `users/{uid}` field `assistant_voice_id` | normalisation lives in a shared Go table generated from `config/assistant_voices.py`; one read or one merge write |
| `Releases` | `Live(ctx) ([]Release, error)` | customer Firestore `desktop_releases` ordered by `build_number` desc | a decode failure skips the document, as in Python; served from a per-process snapshot refreshed at most every 60 s, with a fallback to last-known-good on a read error (see Departures) |
| `ModelPick` | `Current(ctx) (Pick, error)` | Artificial Analysis client | per-process cache, single-flight refresh and a 24 h TTL, so that at most one fetch is in flight |

- **Wire parity.** Byte-exact XML for V5 (golden vectors from `_appcast_xml`), JSON field order
  as Python, and the exact `detail` strings.
- **V4 parity.** `updated_at` is a float of epoch seconds. Cases normalise it with the existing
  server-timestamp rule.
- **V7.** A 307 with `Location` only; no body is asserted.
- **Reads.** Parity measures reads. The V5–V7 snapshot cache means Go reads at most what Python
  reads, so `cost_over` cannot trip.
- **Departures.** One departure is expected, with two parts, and one captain ruling must cover
  both, as for `updates` U1:
  - *Error path.* V5's 503 and V6–V7's 500 under a cache that still holds a last-known-good: Go
    answers 200 from the cache where Python answers an error.
  - *Propagation delay.* After a V11 create or a V12 promote, V5–V7 in Go can serve the previous
    feed for up to 60 s, where Python reflects the write on the next request.

### Slice 2 (design only until its gates are met)

- **Order of checks.** The order is exactly Python's (above). Every admission runs before the
  vendor slot, and every vendor call happens after its admission.
- **Per-process caps.** STT upstream 4 with a 30 s acquisition deadline, probe 4, TTS 32, held
  as weighted semaphores released on every exit path, including client cancel.
- **Duration probe.** It runs in a child process with no credentials, a 20 s deadline and a
  probe semaphore. Its output is an integer parsed strictly; the 400/503 split follows the exit
  codes.
- **Meter.** The usage write uses `update_hourly_usage_once` semantics with the idempotency key
  `one_shot:{operation id}`, which makes retries of the write safe. The write runs on a context
  detached from the client request. This changes no user-visible byte; it is listed under
  "Writes" for the reviewer.
- **Streaming TTS.** Response headers are written only after the first validated audio chunk.
  Cancelling the request cancels the upstream body and the transcoder, and the
  semaphore/metrics finish runs exactly once. There is no TTS usage meter (M5).
- **Key custody.** Vendor keys are read from existing Secret Manager refs at start-up into
  typed values that refuse to format (`String()` returns `[redacted]`). They are never logged,
  never in an error body, and never sent to a URL built from client input. Each BYOK key is used
  only when G3 marks it validated for this uid.
- **Release writes.** These use a constant-time secret comparison and refuse with Python's 401
  body. V12 is a Firestore transaction, so concurrent promotes
  serialise. The response is unchanged for a single caller.

## Money and abuse-prevention invariants

Each invariant is a Go test, and a parity rule id where a recorded case can prove it.

| Id | Invariant | Where |
| --- | --- | --- |
| M1 | No vendor call before auth, G1–G3, size or length bounds, and admission have all passed. | V8–V10 |
| M2 | Per-request payload bounds are checked before any buffering or vendor call. STT: body ≤ 200,000,000 B, non-empty, probed duration > 0. TTS: trimmed text non-empty, ≤ 5,000 chars (V9) or ≤ 4,096 chars (V10). Every client-controlled field forwarded to a vendor has an explicit Go-side byte bound. Any input Python accepts that Go rejects is filed as a departure for the captain. | V8–V10 |
| M3 | The entitlement or plan check matches Python's resolver exactly (402 bodies byte-equal). STT never takes a BYOK exemption. Desktop legacy TTS is exempt only with a key G3 validated for this uid. | V8–V10 |
| M4 | Limiters and allowance stores fail closed in Go (503, no vendor call). | V8–V10 |
| M5 | The STT meter equals the admitted probed seconds; a failure before the upstream call completes bills 0. Python records no TTS usage meter: V9 and V10 account only through the limiter's daily character counter (trimmed characters at admission, not refunded on upstream failure) and the generated-compute admission check. Slice 2 adds no TTS meter. | V8–V10 |
| M6 | Provider keys never appear in logs, error bodies, metrics labels or a client-derived URL. A test greps the captured log and response streams for each key fixture. | V4, V8–V10 |
| M7 | No retry may double-bill except the documented desktop OpenAI loop (≤ 3 attempts on the listed statuses). Every other vendor call is single-attempt. | V8–V10 |
| M8 | Upstream error mapping is a table-driven test that mirrors Python, including desktop Gemini 401 → 502 and the STT 413/503 forwarding. | V8–V10 |
| M9 | The V4 vendor fetch is single-flight: at most one in flight per process and at most one success per 24 h. Each stale caller rechecks freshness under the lock and initiates at most one fetch. | V4 |
| M10 | V11 and V12 refuse with 401 "Invalid or missing X-Release-Secret header" when the header is missing or wrong, or the secret is unset or empty. Comparison is constant-time. | V11, V12 |

## Cost per unit

Per-unit vendor prices are not quoted here. The current figures are in the Margin living record
(`omi-knowledge-base` margin meter) with their read time.

| Route | Billing unit | Vendor | Firestore per request (Python) | Redis per request |
| --- | --- | --- | --- | --- |
| V1 | none | none | 0 | 0 |
| V2 | none | none | 1 read | 0 |
| V3 | none | none | 1 merge write | 0 |
| V4 | AA API call | Artificial Analysis | 0 (≤ 1 successful fetch per process per 24 h, warm failures retry on the next stale request) | 0 |
| V5–V7 | none | none | one ordered query of `desktop_releases` | 0 |
| V8 | audio-seconds (probed, ceil) | Parakeet (GPU fleet) or Modulate | allowance resolution ×2 (subscription, usage, ladder), the watch-only lease ledger, and one hourly-usage write. Exact counts come from recording | 1 (rate limit) |
| V9 | input characters | Gemini TTS (input + audio output tokens) or ElevenLabs (characters) | ≤ 1 voice read, 1 time-zone read, generated-compute reads when configured | 2 (rate limit + TTS Lua) |
| V10 | input characters | Gemini TTS or OpenAI `gpt-4o-mini-tts` | ≤ 1 voice read, 1 time-zone read, generated-compute reads when configured | 1 (TTS Lua), skipped for validated BYOK legacy |
| V11 | none | none | 1 add | 0 |
| V12 | none | none | 1 read + 1 update | 0 |

## Implicit state

| State | Scope | Read/written by | Go owner |
| --- | --- | --- | --- |
| `users/{uid}.assistant_voice_id` | data-plane Firestore | V2, V3, V9, V10 | `VoicePrefs` |
| `users/{uid}` time zone (`database/notifications.py:131,180-187`) | data-plane Firestore | V9, V10 (daily key) | read-only port, shared with telemetry/users |
| `tts:burst:{uid}`, `tts:chars:{uid}:{YYYYMMDD}` | Redis | V9 and V10, **shared keys, different limits** | Slice 2 limiter, one Lua script, bit-identical |
| rate-limit keys for `stt:transcribe` and `tts:synthesize` | Redis | V8, V9 | gateway-policy limiter |
| subscription, monthly usage, ladder budget | Firestore | V8 admission | entitlements port (gp-27) |
| `free_allowance_leases` ledger (watch-only) | Firestore | V8 | unported (see requests) |
| hourly usage documents | Firestore | V8 meter | unported (see requests) |
| `desktop_releases` | customer Firestore | V5–V7 read, V11 and V12 write | `Releases` (read); Slice 2 writer |
| model-pick cache `{provider, ts, detail}` + lock | per process | V4 | `ModelPick` |
| semaphores `stt_proxy`=4, `stt_probe`=4, `tts`=32; HTTP pools | per process | V8–V10 | Slice 2 |
| env read per request: `TTS_PROVIDER`, `STT_GPU_FLEET_OFF`, `HOSTED_PARAKEET_API_URL`, vendor keys, `RELEASE_SECRET` | process env | V8–V12 | typed config, read per request where Python does (rollback switches) |
| generated-compute switches (`config/stt_cap_dispatch.py`) | config | V9, V10 | entitlements port |
| BYOK context (`utils/byok.py:108-111`) | request | V10 | G3 |
| allowance operation context var | request | V8 | Slice 2 |

## Crash and race table

| # | Event | Python outcome | Go design |
| --- | --- | --- | --- |
| C1 | Process dies after a V8 upstream success, before the usage write | Transcript lost to the client; no usage recorded; the lease hold remains for reconciliation | Same visible outcome. An idempotent meter key makes a later reconciliation safe |
| C2 | V8 usage write fails | Transcript returned, error logged, fallback metric (`stt.py:294-298`) | Same; detached-context retry with the idempotency key |
| C3 | Client cancels V8 while it waits for a slot or the probe | Probe child reaped under shield (`stt.py:75-90`); slot never taken or released in `finally` | Child killed and waited, semaphore released, no meter |
| C4 | Client cancels mid-stream on V9 or V10 (Gemini) | Generator `finally` closes upstream, stops `ffmpeg`, releases the semaphore, logs `cancelled` | Same, via context cancel; test asserts the semaphore count returns to its maximum |
| C5 | Gemini returns 200 and then an SSE error before audio | Mapped before headers (priming) → 4xx/5xx JSON | Same priming rule |
| C6 | Gemini returns an SSE error after audio started | Stream ends early; the client sees truncated MP3 | Same (headers already sent) |
| C7 | Two V9/V10 requests race the daily counter | Atomic Lua: at most one passes the boundary | Same script |
| C8 | Redis unavailable during V9/V10 | — | Go: fail closed (M4) |
| C9 | Concurrent V4 cache misses | Serialised by the lock; one fetch | Single-flight |
| C10 | V4 vendor down with a warm cache | Stale pick served | Stale pick served; single-flight refresh (M9) |
| C11 | Concurrent V12 promotes of one document | Both read the same channel; last write wins; responses may both claim the same transition | Transaction; the second promote sees the new channel |
| C12 | V11 retried by the release job | Two documents (auto ids); readers pick by `build_number` desc, then id order | Same (no idempotency key in the contract); noted for the release-system owner |
| C13 | Document in `desktop_releases` fails validation | Skipped silently | Skipped, counted in a metric |
| C14 | Process restart | V4 cache and semaphores reset | Same |

## Parity plan

- Unit id `voice-proxy`; corpus `parity/corpus/voice-proxy/`.
- Slice 1 rule ids: `vp-voices`, `vp-voice-get`, `vp-voice-set`, `vp-modelpick`,
  `vp-appcast`, `vp-latest`, `vp-download`.
- Slice 1 cases (floor 30):
  - V1: catalogue.
  - V2: missing document, unknown stored value, valid value.
  - V3: valid, unknown → `Charon`, non-string 422, document created.
  - V4: no key; vendor rows with a tie, no match, non-numeric values, a 5xx on an empty cache,
    and a warm cache.
  - V5: an empty collection; staging, beta and stable live; a null channel; critical; changelog
    escaping including `]]>`; an invalid document skipped; the `platform` query escaped.
  - V6 and V7: no stable, a null channel not treated as stable, the `manual_download_url` strip,
    the `Omi.zip` rewrite, and another URL kept unchanged.
- The V4 provider row is the `artificialanalysis` vendor stub. A V4 case with no row answers 599
  per harness rules, which is the "fetch failed" path.
- Slice 2 cases need multipart upload, binary responses and subprocess probes in the harness.
  See [requests/harness-audio-io.md](requests/harness-audio-io.md).

## Slice 2 gates

Slice 2 merges no mount until all of these hold:

1. **Opus review.** An independent Opus `DESIGN: OK` of this dossier's Slice 2 sections and of
   the private security findings (see the `SECURITY-FINDING:` line).
2. **Gateway.** The gateway (gp-11) serves these paths with the `stt:transcribe` and
   `tts:synthesize` policies from gateway-policy (gp-10).
3. **Fences.** G1–G3 are ported behind `Fence`, or shown off with values-file evidence. G3 is a
   hard prerequisite for V10's BYOK branch.
4. **Entitlements.** `resolve_transcription_allowance` and `require_generated_compute` are
   available as ports from entitlements (gp-27). See
   [requests/entitlement-ports.md](requests/entitlement-ports.md).
5. **Usage writers.** Both have Go ports with idempotency: the hourly usage writer
   (`record_usage`) and the watch-only lease ledger. See
   [requests/usage-meter-writers.md](requests/usage-meter-writers.md).
6. **Key custody.** David approves the Slice 2 vendor-key grant and, separately, the
   `RELEASE_SECRET` custody grant (secret-accessor IAM for the Go service account on existing
   secrets only). See
   [requests/key-custody.md](requests/key-custody.md).
7. **Ramp plan.** A default-off flag per route with a ramp plan (cohort, metric, owner, date),
   and a kill switch that returns the route to Python.

## Subtract list

- Python's per-request `os.getenv` reads become typed config, except the rollback switches
  `TTS_PROVIDER` and `STT_GPU_FLEET_OFF`, which stay read per request.
- The duplicated limiter call-sites in V9 and V10 become one Go function with per-route limits.
- `_reset_cache` (test helper) is not ported; Go tests construct a fresh `ModelPick`.
