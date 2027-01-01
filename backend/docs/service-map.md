# Backend service map

Moved from `backend/AGENTS.md`. Update this map for inter-service call changes.

## Directory structure

```
backend/
  main.py                 # FastAPI entry, middleware, 45+ router registrations
  models/                 # Pydantic request/response schemas (22 files: conversation, memory, app, chat, user subscription, etc.)
  database/               # All persistence — 25+ domain modules
    _client.py            #   Firestore singleton + document_id_from_seed utility
    redis_db.py           #   Cache, rate limiting (Lua scripts), pub/sub, locks, geolocation
    helpers.py            #   Decorators: data protection levels, encryption/decryption on read/write
    conversations.py      #   Conversations with encrypted segments, photos, processing status
    memories.py           #   User facts/learnings with categories, visibility, encryption
    users.py              #   Profiles, subscriptions, people/contacts, private cloud sync settings
    apps.py               #   Custom apps/personas, reviews, payment (Stripe), usage history
    action_items.py       #   Tasks with due dates, completion status
    vector_db.py          #   Pinecone integration for semantic search
    knowledge_graph.py    #   Neo4j entity relationships
    fair_use.py           #   Usage limits and soft-cap tracking
    ...                   #   + folders, goals, phone_calls, daily_summaries, trends, imports, etc.
  routers/                # FastAPI route handlers — 42 files, one per feature domain
    transcribe.py         #   /v4/listen WebSocket — core audio streaming + transcription pipeline (2900 LOC)
    chat.py               #   /v2/messages — AI chat with tool use, voice messages, file uploads
    conversations.py      #   /v1/conversations — CRUD, merge, search, action items, photos
    memories.py           #   /v3/memories — CRUD, visibility, semantic search
    apps.py               #   App marketplace, personas, reviews, payment (2000 LOC)
    sync.py               #   /v1/sync — mobile client data sync (1500 LOC)
    auth.py               #   Google/Apple OAuth callbacks, session management
    users.py              #   Profile, subscription, settings (1200 LOC)
    task_integrations.py  #   Todoist, Microsoft Tasks sync (1200 LOC)
    mcp.py, mcp_sse.py    #   Model Context Protocol server endpoints
    ...                   #   + action_items, goals, knowledge_graph, payment, integrations, etc.
  utils/                  # Business logic — 60+ files (never import from routers/)
    llm/                  #   LLM orchestration (14 files): chat processing, conversation post-processing,
                          #   memory extraction, persona management, proactive notifications, goal tracking,
                          #   app generation, fair-use classification, usage tracking
      clients.py          #     Model instances: OpenAI (Luna/Nano), leftover Anthropic (desktop),
                          #     OpenRouter (gemini-flash), with prompt caching and usage callbacks
    stt/                  #   Speech-to-text: Parakeet/Modulate/Soniox streaming (no Deepgram), VAD gating, speech profiles,
                          #   pre-recorded batch transcription, speaker embeddings
    conversations/        #   Conversation lifecycle (6 files): ingestion, memory extraction, action items,
                          #   merge, post-processing, search
    retrieval/            #   RAG pipeline (25+ files): agentic RAG via gateway Luna (gpt-x-luna) with 18 tool types —
                          #   action items, calendar, Gmail, Apple Health, conversations, memories,
                          #   screen activity, files, Perplexity web search, notifications, etc.
    other/                #   Storage (GCS), auth dependencies, timeout middleware
    log_sanitizer.py      #   sanitize() / sanitize_pii() — required for all logging
    encryption.py         #   AES-256-GCM per-user encryption (HKDF-SHA256 key derivation)
    fair_use.py           #   Rolling speech-hour tracking via Redis minute buckets, soft-cap enforcement
    prompts.py            #   LLM prompt templates for memory extraction, categorization, etc.
    translation.py        #   Multi-language translation coordination
    speaker_identification.py  # Speaker diarization + person matching against speech profiles
  #   Per-subservice internals: backend/docs/subservice-internals.md
  pusher/                 # Subservice: real-time data distribution hub (separate Docker)
  llm_gateway/            # Subservice: internal Omi-managed LLM auto-lane gateway
  diarizer/              # Subservice: speaker audio analysis (separate Docker, GPU/CUDA)
  modal/                 # Serverless GPU services (deployed on Modal) + Cloud Run Jobs
  tests/unit/            # 50+ unit tests (no external service deps)
  tests/integration/     # Integration tests (need Redis, Firebase, API keys)
  scripts/run-unit-ci.sh # Full CI unit-test contract
  test.sh                # Selected-suite executor used by the shared contract
  test-preflight.sh      # Env validator (Python, pytest, packages, Redis)
```

## Call map

[Plugin transport](plugin-transport.md).

```
Shared: Firestore, Redis

backend (main.py)
  ├── ws ──► pushd /v1/trigger/mirror (private-cloud custody comparison, off by default)
  ├── ws ──► pusher (pusher/) or prod-omi-pushd-serve (one latched writer per session, route defaults off)
  ├── ──────► diarizer (diarizer/)
  ├── ──────► vad (modal/; prod: zero)
  ├── ──────► parakeet (parakeet/)
  ├── ──────► modulate / soniox (managed API)
  ├── ──────► workerd GET /internal/batch/session-backfill/{content} (owner HMAC, committed journal or hold receipt)
  ├── ──────► workerd POST /internal/batch/session-paid-release (owner HMAC; after a paid plan is stored)
  ├── ──────► workerd POST /internal/batch/session-summary-delivery (owner HMAC, after first usable Firestore commit, default on for intake)
  ├── ──────► workerd POST /internal/batch/session-repeats (owner HMAC; once per unbound upload for its receipt, and per unit of one that may be trimmed, before staging)
  └── ──────► llm-gateway (llm_gateway/main.py)

pusher
  ├── ──────► diarizer (diarizer/)
  └── ──────► parakeet / modulate / soniox (STT)

pushd (Go, dark; chart replicas=0)
  ├── ──────► backend-sync POST /internal/pushd/realtime-integrations (dedicated OIDC; route disabled)
  └── ──────► backend-sync POST /internal/pushd/realtime-audio-bytes (same OIDC and gate; route disabled)

Cloud Scheduler (paused by default)
  └── OIDC ──► backend-sync POST /v1/conversations-v3/sweep-transcript-parts (transcript cleanup only)

backend-sync (main.py, Cloud Run)
  ├── ──────► Cloud Tasks queue `conversations-v3` ──► POST /v1/conversations-v3/early-name (OIDC) ──► LLM gateway
  ├── ──────► Cloud Tasks queue `sync-jobs` ──► POST /v2/sync-jobs/run (OIDC, same service; fresh lane)
  ├── ──────► Cloud Tasks queue `sync-backfill` ──► backend-sync-backfill POST /v2/sync-jobs/run (OIDC; historical lane)
  ├── ──────► Cloud Tasks queue `audio-merge` ──► POST /v2/audio-merge-jobs/run (OIDC, same service)
  ├── ──────► Cloud Tasks queue `account-deletion` ──► POST /v1/users/account-deletion-wipes/run; `conversation-erasure` ──► POST /v1/conversations/deletion-batch-purges/run (OIDC, same service)
  ├── ──────► Cloud Tasks queue `import-jobs` ──► POST /v2/internal/imports/limitless/run (OIDC, workers role)
  └── ──────► Cloud Tasks queue `conversation-finalization` ──► POST /v1/conversation-finalization-jobs/run (OIDC, same service)

Cron jobs: notifications (`modal/job.py`), X sync (`modal/x_connector_sync_job.py`), and frame retention (`modal/frame_request_retention_job.py`).
```

Dream agent: `docs/runbooks/dream-agent.md`.

Required intake: canonical capture normalizes inline; Dream retries. Ownership
and bounds: `docs/runbooks/dream-agent.md`.

Helm charts: `backend/charts/`.

STT policy: `config/stt_provider_policy.py`. Windowed live rollout: `docs/operational/windowed-live-stt.md`.

- **Deliberate Finish** uses a private Unix socket from Python record admission to a co-located `apid --finish-socket` process. It forwards authorized WAV units to the L4 Parakeet v2 live queue. The v3 notes worker publishes encrypted sections over Redis to the authenticated API subscriber. See [Finish delivery](listen_pusher_pipeline/changes/2026-12-15-direct-finish.md#delivery-details).
- **backend** (`main.py`) — REST API. Streams audio to pusher via WebSocket (`utils/pusher.py`). Calls diarizer for speaker embeddings (`utils/stt/speaker_embedding.py`). VAD is local ONNX under fleet-off (`utils/stt/vad.py`). Live STT serves Parakeet/Modulate/Soniox per `STT_SERVICE_MODELS` and `config/stt_provider_policy.py` (`utils/stt/streaming.py`). Deepgram retired 2026-08-27: no policy admission, `dg-*` slots refused, batch client raises. Translates through Luna per `TRANSLATION_SERVICE_MODELS` (`config/translation.py`, `utils/translation.py`).
- **hosted MCP OAuth** (`routers/mcp_sse.py`) — Provider-neutral OAuth for `/v1/mcp/sse`. Configure public or confidential clients with `MCP_OAUTH_CLIENTS_JSON`; allowlist the exact connector callback URI from the provider. The temporary `MCP_OAUTH_CHATGPT_*` envs still define the legacy confidential ChatGPT test client, and `MCP_OAUTH_PUBLIC_*` can expose a no-secret PKCE public client. Also set `MCP_AUTHORIZATION_SERVER_URL`, optional `MCP_RESOURCE_URL`, and token TTL env vars.
- **llm-gateway** (`llm_gateway/main.py`) — Internal FastAPI service for Omi-managed LLM auto lanes. Called by backend with service auth for `omi:auto:*` chat-completions routes; not exposed to clients. Public shared-conversation chat uses only the dedicated `omi:auto:public-shared-conversation-chat` lane and returns unavailable on every gateway fault. Also owns the `/v1/embeddings` surface and the company-paid desktop-Vertex lanes (see `docs/llm/model_endpoint_inventory.yaml`).
- Conversation notes v2 is on for every processing host; the legacy branch still hosts the gateway shadow gates. Calendar/OCR context reads are dev-on/prod-off. Generated `docs/feature-flag-registry.md` catalogs declarations, not an enablement lever.
- Remote flags move off PostHog per key to the Omi flag store (dedicated Firestore project, `utils/omi_flags.py`, `GET /v1/flags`, writer `scripts/omi_flags.py`): [runbook](runbooks/omi-flags.md).
- Meeting identity reaches the summarization prompt through `utils/conversations/meeting_context.resolve_meeting_context`, called before `_get_structured`. Sources, best first: stored calendar-backed meeting (exact `redis_db` conversation→meeting mapping, else a time-overlap query over `users/{uid}/meetings`) → `calendar_meeting_context` on the create request → overlapping Google Calendar event (read-only) → stored on-device screen-derived identity → server-side conferencing-window OCR. Every layer degrades to no context; none may fail the conversation. Defaults on: `CONVERSATION_STORED_MEETING_CONTEXT_ENABLED`, `WAKE_WORD_ADJUDICATION_ENABLED`.
- `users/{uid}/meetings` is populated only through `POST /v1/calendar/meetings`. The macOS client writes flag-gated EventKit identity as `system_calendar` and minimum on-device OCR-derived identity as `screen_activity` before conversation processing; the resolver always ranks a real calendar event above `screen_activity`.
- Calendar capture (SCA-381): overlap retains scraps; `GET /v1/calendar/capture-gaps` surfaces gaps. See `.github/agent-docs/calendar-capture.md`.
- **batch-pipeline-worker-cohere** pulls only the Go workerd Cohere queue. Its three PyAnnote processes share one L4 with a BF16 vLLM server on pod loopback. Only workerd can send failed work to the original vendor. See the [cutover runbook](runbooks/batch-vendor-routing-capacity.md#cohere-gpu-lane).
- **pusher** (`pusher/main.py`) — Receives audio via binary WebSocket protocol. Internal opcode 104 may mark a [background rollover](listen_pusher_pipeline/conversation-lifecycle.md#21-durable-finalization-ownership) for notes routing. Calls diarizer and the configured Parakeet/Modulate STT provider for speaker sample extraction (`utils/speaker_identification.py` → `utils/speaker_sample.py`).
- **pushd** (`backend-go/cmd/pushd`) — Go listen/pusher replacement candidate, held at zero replicas and dark. Its realtime app integration adapter delegates to backend-sync's dedicated OIDC route; Python retains app ownership, webhook delivery and user-visible effects. Authorization and measured backend-sync headroom remain activation gates.
- **diarizer** (`diarizer/main.py`) — `/v2/embedding`, `/v2/diarization`. Batch seam: `utils/stt/diarization.py`; naming: `utils/stt/speaker_match.py`. Backend/pusher use `HOSTED_SPEAKER_EMBEDDING_API_URL`.
- **vad** (`modal/main.py`) — GPU `/v1/vad`; prod at zero, no HPA (2026-11-28); callers run local VAD. [Rollback](operational/streaming-gpu-retirement.md#hosted-vad-retirement-2026-11-28).
- **Deepgram** — Retired 2026-08-27. Absent from `config/stt_provider_policy.py`, no `DEEPGRAM_*` env in serving manifests, self-hosted chart deleted ([fleet retirement](runbooks/audio-fleet.md#self-hosted-deepgram-retirement)). Do not route or add keys.
- **parakeet** (`parakeet/`) — Shared GPU STT; prod fleet-off selects Modulate then Soniox live and Modulate prerecorded/PTT/proxy. Clients use `/v1/stt/transcribe`. Batch workers run Parakeet and VAD in-process; diarizers stay. [Retirement/LID](operational/streaming-gpu-retirement.md).
- **modulate / soniox** — Managed STT. Pre-recorded refusal failover and rollback: [transcription](transcription.md).
- **pushd speaker learning** hands opcode 105 to backend-sync through the dedicated `speaker-learning` Cloud Tasks queue. The route, task creation, and serving gate default to dark. [Speaker learning contract](listen_pusher_pipeline/speakers.md#pushd-speaker-learning)
- **backend-sync** (`main.py`, same image as backend) — Cloud Run `/v2/sync-local-files` admission: batches ≤6 hours old enter `sync-jobs`; older/untrusted batches enter `sync-backfill` → **backend-sync-backfill**. Fresh keeps its bounded inline fallback; backfill never falls into fresh/inline capacity. Backfill defaults to one in-flight job per UID, four processed speech hours per UID/day, 555 processed speech hours globally/day, a 30-day lookback, and thirty concurrent dispatches (30/second cap). Live fair-use reads only `realtime + sync_fresh`; `sync_backfill` is separately metered. A 45-day Firestore content ledger protects transcription and usage side effects across job expiry and re-upload. Audio playback merges (`/v1/sync/audio/*`) follow the same pattern via queue `audio-merge` building 30-day MP3 artifacts under `playback/` (`AUDIO_MERGE_DISPATCH_MODE`) — per-part files plus one dense per-conversation `conversation.mp3` whose spans manifest + audio_files fingerprint are stamped on the conversation doc (`conversation_audio`); a fingerprint mismatch after late chunks re-enqueues the build. In production, account deletion requires `ACCOUNT_DELETION_DISPATCH_MODE=cloud_tasks` and complete Cloud Tasks bindings to enqueue opaque job IDs to queue `account-deletion`; startup rejects inline or incomplete configuration, reconciliation only re-dispatches tasks so the OIDC handler is the sole wipe executor, and the post-deploy queue-drain window accepts the former sync OIDC audience only for legacy UID payloads. Only `?grace=true` requests with the kill switch on and a positive window persist a pending-deletion marker and complete immediate billing/session revocation before API success; requests without opt-in dispatch an immediate wipe. The reconciler dispatches grace wipes after `wipe_due_at`. See `docs/runbooks/account-deletion-grace-period.md`.
- **backend-sync app integration adapter** (`routers/pushd_app_integrations.py`) — Default-off, dedicated OIDC endpoint for Go pushd. It revalidates deletion and app eligibility before acceptance, then Python owns webhook processing and fenced notification/message effects.
- **notifications-job** (`modal/job.py`) — Every-15-minute cron job for local-hour delivery, reads Firestore/Redis, sends push notifications and emits the read-only Redis memory check. Automatic Chat materialization and its weekly decision review are retired. No canonical maintenance flags or Typesense secrets; its deploy removes only those bindings and keeps notification env. Recipient reads + run lock: `docs/runbooks/daily-summary-cutover.md`.
- **monitoring** (`backend/charts/monitoring/`) — Prometheus/Grafana, Loki/Alloy, alerts and HPA adapters. Sync export flags, sizing and CPU audit: [runbook](runbooks/sync-cloudrun-rightsizing.md).
- **backend-secrets** (`backend/charts/backend-secrets/`) — ExternalSecret and SecretStore resources that sync backend runtime secrets into GKE namespaces.

[Reset recovery](locked-content-reset-recovery.md). Dark funded-STT admission and held-audio recovery: [dispatch contract](stt-cap-dispatch.md).
