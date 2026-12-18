# Backend (Python) — Developer Guide

Speaker text: `utils.speakers.display.display_participants` + `DiarizationLabel`; raw ids are storage keys.

## Setup

Python 3.11 required (Dockerfile pin, not 3.12+). `.python-version` + `uv` lock. Also FFmpeg, Opus (`opuslib`), Redis (optional). Harness typecheck: `make lane-backend` (wheels; not lock-hash identical). Locked env: `make setup-backend`.

```bash
cp .env.template .env          # Fill in required values (see .env.template for full list)
./scripts/sync-python-deps.sh  # creates .venv from .python-version + pylock.toml
source .venv/bin/activate
uvicorn main:app --host 0.0.0.0 --port 8080
```

Dependency changes: edit the relevant `requirements*.txt`, then `./scripts/update-python-lock.sh` (keeps locked versions; `PYLOCK_UPGRADE=1` only for an intentional upgrade).

Env stages, key env vars, chat SSE deadlines, gateway routing and the runtime env contract: [runtime env reference](docs/runtime-env-reference.md). Rules that always apply:

- Never commit `SERVICE_ACCOUNT_JSON` / `GOOGLE_APPLICATION_CREDENTIALS` or any key file.
- Never restore a production `OMI_LLM_GATEWAY_URL` static IP: the deploy derives it after `verify-llm-gateway-serving.py` validates the serving workload.
- `desktop-backend` is a **separate** Cloud Run release with env inline in `.github/workflows/desktop_backend_*.yml`; backend-wide rollouts do not reach it.
- Keep `backend/deploy/runtime_env.yaml` aligned with Helm values and Cloud Run env; run `backend/scripts/pre-deploy-check.sh` after runtime env or deploy workflow changes.

## Services

Directory layout, the inter-service call map and per-service detail: [service map](docs/service-map.md); subservice internals: `docs/subservice-internals.md`. `backend` (`main.py`) calls `pusher/`, `diarizer/`, `parakeet/`, managed Modulate/Soniox STT, `nllb_translation/` and `llm_gateway/`; `backend-sync` (same image) serves sync, audio merge, account deletion and conversation finalization through Cloud Tasks. Helm charts: `backend/charts/`. STT policy: `config/stt_provider_policy.py`.

- **Deepgram** is retired: do not route to it or add `DEEPGRAM_*` keys.
- In production, account deletion requires `ACCOUNT_DELETION_DISPATCH_MODE=cloud_tasks`; the OIDC handler is the sole wipe executor ([runbook](docs/runbooks/account-deletion-grace-period.md)).
- Prod batch-worker `BATCH_PIPELINE_SHADOW_PERCENT` changes run only through Release's guarded writer: [runbook](../.github/agent-docs/worker-shadow-percent.md).
- Remote flags move off PostHog per key to the Omi flag store: [runbook](docs/runbooks/omi-flags.md). `docs/feature-flag-registry.md` catalogs declarations; editing it enables nothing.
- Meeting context and calendar capture must degrade to no context, never fail the conversation: `utils/conversations/meeting_context.py`, `.github/agent-docs/calendar-capture.md`.
- Subscription plan contract: edit `config/plan_catalog.json`, then run `python scripts/generate_plan_catalog.py`; runtime code imports `config.plan_catalog`, never JSON or a copied plan set. Before review run `python scripts/generate_plan_catalog.py --check --base-ref origin/main`. Current Stripe amounts are import-blocked; follow `.github/agent-docs/plan-source-of-truth.md` and never publish or rebind a Price from an ordinary code-change workflow.
- Dream agent: `docs/runbooks/dream-agent.md`. [Reset recovery](docs/locked-content-reset-recovery.md). Funded-STT dispatch: [contract](docs/stt-cap-dispatch.md). [Plugin transport](docs/plugin-transport.md).

Update the service map for inter-service call changes. For audio, transcription, conversation lifecycle (including advisory cross-device overlap links), speakers, or listen/pusher WebSocket changes, add a note under `docs/listen_pusher_pipeline/changes/` in the same PR (see its README); for an env/wire/payload contract change edit the owning topic doc under `docs/listen_pusher_pipeline/` (index: `docs/listen_pusher_pipeline.mdx`).

**Go port.** Python files listed in `backend-go/docs/port-map.yaml` are mirrored in `backend-go/`. A PR touching one runs `Backend Go Checks` (`make check`). Port the behavior in the same PR or say in the PR body why Go needs no change. The ordinary-sync Python/Go replay harness is deleted, so that check no longer replays it.

## Import Rules

All imports at module top level — never inside functions. Strict hierarchy:

```
database/  →  utils/  →  routers/  →  main.py
```

Higher imports from lower, never reverse. Cross-importing between routers will break. Code paths are shared across backend, pusher, and diarizer — trace imports before assuming a change only affects one service.

Runtime-selected providers must keep model-token parsing and required environment bindings in a pure `config/` module. Read mutable env at the call boundary rather than snapshotting it during import, and construct SDK clients lazily. For pre-recorded STT, `config/prerecorded_stt.py` is the single source of truth used by both `utils/stt/pre_recorded.py` and the deploy manifest validator; adding a provider or model token requires updating that contract and its runtime/deploy tests together.

## Database

**Firestore** (primary store): use `get_firestore_client()` from `database._client` at call time, and add optional keyword-only `firestore_client` parameters on converted database helpers so tests can inject fake clients. `db` remains a legacy lazy compatibility proxy only; do not use it in new code. Never construct Firestore clients at import time. Segments are encrypted at rest — direct Firestore reads return opaque blobs. Feature gating via user fields: e.g., translation requires `users/{uid}.language` non-empty — silently disabled if missing.

See [Firestore queries and indexes](../.github/agent-docs/firestore-queries-and-indexes.md) for query-driver, index-declaration, deployment, oracle, and alert-response workflow.
Change checklist (driver registry, Dream drivers, `BODY_DIGEST` re-pin, index declaration, enforcing guard tests): [docs/firestore-query-checklist.md](docs/firestore-query-checklist.md). The changed-file unit selector runs the Firestore guard set for every serving-query inventory source, manifest, registry and guard-support change.

**Redis** (cache/rate-limiting/locks): `from database import redis_db` — **fail-open** (all errors caught and logged, requests proceed). Rate limiting via Lua scripts. `try_acquire_listen_lock(uid)` prevents duplicate WS connections.

## Auth

HTTP endpoints: `uid: str = Depends(get_current_user_uid)` from `utils.other.endpoints`.

WebSocket endpoints: use `WebSocketException(code=1008)`, **not** `HTTPException` — HTTPException exits ASGI without handshake, causing LB 5xx.

Rate limiting: `Depends(auth.with_rate_limit(get_current_user_uid, "policy_name"))` — policies in `utils/rate_limit_config.py`.

## Logging Security

Never log raw sensitive data. Use `sanitize()` and `sanitize_pii()` from `utils/log_sanitizer`.

- `sanitize()` for `response.text`, API responses, error bodies.
- `sanitize_pii()` for names, emails, user text.
- Keep UIDs, IPs, status codes visible for debugging.
- Never put raw `response.text` in exception messages.
- BYOK provider failures are user account state: typed 429 + one WARNING (`byok=true ...`), never ERROR — [runbook](docs/runbooks/byok-provider-failures.md).

## Error Composition & Memory

- **Composition errors** — step helpers raise a typed error caught once at the composition boundary. Do not add assigned-call `isinstance(...): return` flow control; `.github/scripts/check_isinstance_return_ratchet.py` ratchets existing occurrences.
- **Memory management** — `del` byte arrays after processing, `.clear()` dicts/lists holding data.

## Testing

```bash
bash test.sh tests/unit/test_x.py  # Start here: just these files
bash test.sh                       # Local default --changed: CI's PR selection
bash test.sh --all                 # Full suite: CI's job; opt-in locally
bash test-preflight.sh             # Verify env
npm run test:listen-lifecycle:emulator  # Real Firestore transaction contention for listen cleanup/content
```

**Tests are selector-driven.** `scripts/run-unit-ci.sh` is the full CI contract; every test file keeps its own pytest process (`sys.modules` contamination). Tests that need live services go in `tests/integration/` (not auto-selected); note in the PR how you ran them. Shard layout, runtime image contracts, workflow contract mappings, the OpenAPI runner and app-client compatibility: [testing contracts](docs/testing-contracts.md).

- **Import purity** — never mutate `sys.modules` at module scope in tests; production modules must not construct clients or do IO at import time. Enforced by `scripts/check_module_stub_pollution.py` and `scripts/scan_import_time_side_effects.py`; prescription: `docs/test_isolation.md`.
- **Firestore transaction fakes** must enforce ordering: use `tests.unit.fixtures.strict_firestore_transaction.StrictFirestore` (rejects reads after the first write).
- Use `patch.object(target_module, "func")`, not string `patch("module.func")`, which silently patches the wrong reference after import.
- **Memory continuity gates** — a green live gauntlet does not prove hermetic invariants and vice versa ([gates](docs/memory-continuity-gates.md)); live suites record `NOT_RUN` without credentials — never fake `GO`.

## Self-Testing a Change (run the real path)

Before a PR, exercise the endpoint:

1. **Serve locally**: `./scripts/dev-serve.sh` (per-worktree port) or `uvicorn main:app --port 8080`. No GCP credentials? Use the offline harness — `PROVIDER_MODE=offline make dev-up` from the repo root (fake providers).
2. **Authenticate without a client**: set `ADMIN_KEY` in `.env`, then call endpoints as any uid with `Authorization: Bearer <ADMIN_KEY><uid>` (the key concatenated with the uid).
3. **Hit the changed endpoints** with curl and read the server logs — verify the behavior changed as intended, not just that the route returns 200.
4. **Record the commands and output** in the PR description (root `AGENTS.md` → Definition of Done).
5. **Capture, Finish, v3, Home**: run `python -m testing.pipeline_lab affected` and its scenarios (`testing/pipeline_lab/`).

## Formatting

```bash
black --line-length 120 --skip-string-normalization <files>
```

`--skip-string-normalization` is critical — without it, black flips all quotes and diffs explode.

## Async I/O (3-Lane Architecture)

Never block the event loop — it freezes health checks, HPA scaling, and all concurrent connections. Pool sizes, the deadlock rules in full, the `.result()` audit and pool observability: [async executors](docs/async-executors.md).

- **Lane 1 — Async HTTP** (`utils/http_client.py`): shared `httpx.AsyncClient` pools; always wrap calls in their semaphore; external targets use `get_webhook_circuit_breaker(url)`. Never `requests.*` or sync `httpx.*` in async code.
- **Lane 2 — Executors** (`utils/executors.py`): named pools only, never ad-hoc `Thread`/`ThreadPoolExecutor`. `await run_blocking(executor, fn)` when the caller needs the result; `start_background_task(coro, name=...)` for async fire-and-forget (never bare `asyncio.create_task()`); `submit_with_context` only for short sync fire-and-forget.
  - Worker threads are leaf operations: never `.result()` on another pool from inside a worker. Orchestration stays in async code, and a coordinator never shares a pool with its children.
  - Long-running pipelines are async coordinators: never hold a pool slot across awaits or for >60s.
- **Lane 3 — Lint**: `python scripts/scan_async_blockers.py --dirs routers utils` from `backend/` before committing; it follows module-local sync helpers transitively, so offload the helper at the async boundary with `run_blocking`.
- **Shutdown**: `close_all_clients()` + `shutdown_executors()` wired in `main.py` and `pusher/main.py`.

## WebSocket Concurrency (Long-Lived Connections)

WS handlers in `transcribe.py` and `pusher.py` manage 5-11 concurrent tasks per connection. Use `utils/async_tasks.py` utilities — never raw `asyncio.gather()` or bare `await receive_task`.

- **Supervision**: `supervise_tasks()` wraps `asyncio.wait(FIRST_COMPLETED)` — detects both client disconnect and bg task crashes immediately. Classify tasks as finite (can complete during session) or lifetime (completion = session ending).
- **Drain**: `drain_tasks()` cancels remaining bg tasks with bounded timeout, force-cancels stragglers via `asyncio.wait` (not `asyncio.gather`, which hangs if a task suppresses CancelledError).
- **Fan-out**: `gather_safe()` replaces `asyncio.gather(return_exceptions=True)` — semaphore-bounded concurrency, per-item exception logging, typed `GatherResult[T]` return.
- **Interruptible sleep**: `wait_for_event(event, seconds)` replaces `asyncio.sleep()` in polling loops — wakes instantly on disconnect via per-connection `asyncio.Event`. Never bare `asyncio.sleep()` in WS task loops.
- **Receive timeouts**: every `websocket.receive()` must be wrapped in `asyncio.wait_for(..., timeout=WS_RECEIVE_TIMEOUT)`.
- **Gauge placement**: `GAUGE.inc()` inside `try` body, `GAUGE.dec()` in `finally`. Init `bg_main_tasks = []` before `try`.
- **Task naming**: `create_named_task()` for WS-scoped tasks (tracked in task_set for supervise/drain). Use `start_background_task()` from `utils/executors.py` for fire-and-forget work that outlives the handler.
- **Prometheus labels**: static low-cardinality only (e.g. "pusher", "listen") — never uid/session_id.
- **Module-level dicts**: add TTL-based eviction or cap size — they grow forever otherwise.

## Common Gotchas

1. **Python 3.11 only** — no 3.12+ syntax (nested same-type quotes in f-strings break the Docker build)
2. **Never `time.sleep()` in async** — use `asyncio.sleep()`. For blocking work: `await run_blocking(executor, fn)` with the appropriate pool
3. **Sync `requests` in async is silent poison** — no error raised, just blocks the entire event loop. All connections freeze, health checks fail, HPA can't scale.
4. **Semaphores are event-loop-bound** — `http_client.py` handles this via `(loop_id, name)` keying. Don't create raw `asyncio.Semaphore` outside that module.
5. **Webhook timeout = 30s** — partner integrations depend on this window. Don't change `httpx.Timeout(30.0, connect=2.0)`.
6. **Sync WAL codec is filename-driven** — `decode_files_to_wav` routes on the filename codec token (`utils/sync/files.py`): `_pcm16_`/`_pcm8_` → PCM decoder, otherwise opus. a mislabeled or missing token silently decodes as the wrong codec (garbage audio, still HTTP 200)
7. **Firestore collection group queries** need explicit indexes — 500 with no useful error
8. **Mutable WebSocket state races** — snapshot `nonlocal` variables before spawning async work
9. **Silent fire-and-forget drops** — functions gating on connection state must log when dropping work
10. **New fallbacks** — call `utils.observability.fallback.record_fallback` (see `.github/agent-docs/fallback-telemetry.md`); do not invent a new `*_fallback_total` Counter
11. **Audio custody** — never drop uncommitted audio. Queue durable receipts and backpressure producers; see the [runbook](docs/runbooks/audio-durable-outbox.md).
12. **`langdetect` unreliable on short text** — don't use on <20 chars or gate paid API calls on interim streaming text

Speaker assignments: [owner and teaching](docs/listen_pusher_pipeline/speakers.md).
