# Local inference architecture

`LocalInference/` owns on-device generation and embeddings. Local engines never
open a cloud LLM client. Capture and OCR remain independent of vector generation.

## Screen vector entitlement and routing

`ScreenEmbeddingPolicy` synchronously peeks `ScreenCloudEntitlementService`'s
owner-session-bound server subscription cache. The five-minute TTL bounds stale
paid grants. Missing/expired/revoked authority denies cloud spend and coalesces a
background refresh (15-second deadline, 30-second failure retry floor); capture
never awaits it. Launch/sign-in/checkout's existing `FloatingBarUsageLimiter`
fetch also seeds it. Fresh Free/Plus replies beat persisted paid UI hints.
Owner transitions invalidate receipts, including same-user reauthentication;
late subscription replies cannot repopulate a replacement session's cache.
Free, Plus, mobile-only Unlimited-v2, missing and unknown plans never authorize
Gemini embeddings. Active Pro (`operator`), Architect (including legacy `pro`),
and Neo (`unlimited`) before its server-reported desktop grandfather deadline may
embed a search query with Gemini to search the vectors already stored on this Mac.

**Screen text is never sent out to be embedded, on any plan.** There is no cloud
document embedding, no backfill and no switch to bring them back. Capture makes
on-device vectors only, and stored vectors are never uploaded.

TODO(#21488 follow-up): replace the temporary plan derivation with the server's
`cloud_screen_vectors` capability when the subscription wire supplies it. Main
currently exposes no such capability. Plan identity alone must never imply that
Plus has Pro-only screen context.

Local embeddings default **on in Stable, Beta and dev** (David, 2026-10-18).
`LocalEmbeddingRuntime.makeDefault()` registers Apple `NLContextualEmbedding`
(`apple_nlce`, macOS 14+). A bounded synthetic probe verifies assets, vectors and
latency before selection. Probes are cached for 60 seconds by model, thermal state
and kill switches. Missing assets or a failed/slow engine use FTS-only without
calling Gemini for plans lacking cloud vectors. A query failure after selection
also remains FTS-only. Rewind UI and chat use `ScreenHistorySearchRoute`.

Capture schedules local indexing after OCR without awaiting it; local backfill is
AC-bounded. Local vectors live only in `local_embeddings`, keyed by source kind,
source id and model id. Hybrid search fuses FTS and cosine via RRF. On a paid plan
without an on-device engine, search compares the query with the vectors stored
before cloud embedding stopped; newer captures are found by keyword search.

Every outbound embedding (search queries and task titles) requires an explicit
runtime owner snapshot, pinned before reads. Authority is checked after auth and
immediately before HTTP; owner transition or missing authorization cannot use the
next account's token, regardless of a cached paid plan. Local writes retain owner
mutation commit leases.

Both sync paths deliver OCR text only and retain a durable receipt per row.
Legacy cursor delivery waits for completed five-minute buckets and skips empty
captures. A delivered row is `textSynced` (`fullySynced` marks rows older versions
sent with a vector) and is never sent again. Failed/revoked pushes never acknowledge
rows. Sync headers and acknowledgement commits bind the captured owner. The
legacy cursor has owner-keyed persistence and monotonic saves under a session
mutation lease. A missing owner key starts at zero; the unowned historical cursor
is never adopted or claimed. Legacy pending rows may be re-delivered once in
100-row batches rather than risk skipping another owner's history.
Cloud screen rows remain readable by time/app even without vectors.

## Kill switches and capability signal

- `OMI_LOCAL_EMBEDDINGS=0` (also `false`/`off`) or UserDefaults
  `localEmbeddingsEnabled=false`: disable local vectors. Entitled plans use legacy
  Gemini search; other plans keep FTS. Explicit environment wins over defaults.
- `OMI_DISABLE_LOCAL_EMBEDDINGS=1` or `disableLocalEmbeddings=true`: hard kill local
  vectors and omit `X-Omi-Local-Embeddings`. **This deliberately does not restore
  Gemini for unentitled plans**, unlike the closed, unmerged #13473 design.
- `OMI_FORCE_LOCAL_EMBEDDING_ENGINE=<id>` or `forceLocalEmbeddingEngine`: unknown
  engine ids fail closed to FTS.
- Every Gemini proxy request, including generation/streaming clients, sends
  `X-Omi-Local-Embeddings: 1` through `applyGeminiProxyHeaders` unless hard-killed.
  The signal declares client capability, not a successful model probe or spend
  authorization. Local opt-out still sends it so it cannot bypass server policy.

The existing remote `free-tier-kill-switch-v1` stops local vectors and summary
attachment on a definitive boolean true. `LocalCapabilityRemoteKill` reads only
the SDK cache, without fetching or emitting exposure events. Missing/unknown
values leave defaults on. The normal SDK refresh owns delivery latency; in-flight
local model calls may finish. This never grants absent cloud-vector entitlement.
No new PostHog row or production remote configuration is created here. The backend
follow-up must add macOS to this existing row's registry surfaces (the current
registry lists backend only) and retain `FREE_TIER_EMERGENCY_STOP` server-side.

Route and local embedding fallback telemetry stores only bounded decisions and
emits on changes. There is no per-frame event or hourly heartbeat, content, path,
query, or unknown raw plan identity.

## Conversation summaries and funding

`FreeTierLocalProcessingFlag` defaults on in every channel. Explicit
`OMI_FREE_TIER_LOCAL_PROCESSING=0` or `freeTierLocalProcessing=false` stops local
projection attachment. `OMI_DISABLE_LOCAL_INFERENCE=1` / `disableLocalInference`
stops generation; the existing deterministic minimum remains available. AFM is
selected only when its availability probe succeeds (macOS 26+, Apple Intelligence
ready). macOS 14 and unavailable AFM retain the existing loopback-engine then
deterministic-minimum fallback; no cloud fallback is introduced.

`LocalProjectionFinalization.fundingUnavailable` consumes the subscription's
`transcription_allowance`: `managed` keeps uploads unchanged. `on_device` with
zero remaining seconds and `usage_budget_exhausted` proves a ladder shared cap.
Legacy `plan_allowance_exhausted` / `subscription_inactive` attach only for basic;
a paid user's legacy STT cap does not prove summary funding is exhausted. Unknown
reasons, `allowance_unavailable`, `usage_invalid`, malformed or blocked allowance
do not classify a funded user as unfunded. Without this
field, only identified basic without BYOK takes the current-main legacy local
processing path. BYOK leaves processing server-owned.

TODO(#21488 follow-up): after #21488 and the backend fold, consume a dedicated
funded-processing capability if introduced. #21488 projects the ladder shared
funding answer through `transcription_allowance` with `usage_budget_exhausted`.
Its legacy shared-cap path reuses `plan_allowance_exhausted`, which is ambiguous
with current main's STT-only snapshot: paid legacy overflow needs a dedicated
funding signal in the follow-up. Current main's transcription exhaustion alone
does not enforce a shared cloud-processing cap on the server.

Upload reuses the existing schema-v1 `client_processing` projection and transcript
hash contract (`backend/models/client_processing.py`, read-only inspection).
Projections remain display-only, never canonical `structured`, task/memory/vector
input. Stored retry bytes and thermal stored-only behavior are unchanged. Backend
policy chooses whether to display a projection; this client change neither changes
backend admission nor guarantees it is active in production.

## Rollout and measurement gates

Parent PR must remain draft: Beta first, inspect local/hybrid/FTS routes, vectorless
sync, and funded-versus-local upload behavior; then explicitly promote Stable.
Backend dependency: #21488 (open at implementation) followed by the entitlement
and capability fold of `BASIC_PLAN_GATE_PROXY_EMBED_ENABLED`,
`BASIC_PLAN_GATE_EAGER_EXTRACTION_ENABLED`, and `FREE_TIER_LOCAL_PROCESSING`.
No deployment, remote flag, production channel or account was changed here.

The default-on ruling supersedes #13456's default-off implementation, but does
**not** supply its measurement evidence: current real-Rewind-DB retrieval/latency
and an actual eight-hour energy measurement remain production acceptance gates.
#13473's historical one-Beta-DB results are not current measurements. Hermetic
fixtures and synthetic hash benchmarks establish correctness only, never model
quality or energy. Do not read customer databases to fill this evidence gap.
