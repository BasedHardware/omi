# Backend runtime env reference

Moved from `backend/AGENTS.md`, which keeps the rules that always apply.

## Env stages

**Env stages** (`OMI_ENV_STAGE`): `local` (emulator harness, `.env.local-dev`), `offline` (fake providers, `.env.offline`), `dev` (remote dev GCP, `.env.dev`), `prod` (reference only, `.env.prod`). `load_backend_env()` loads the stage file then `backend/.env` overrides. Templates: `backend/.env.*.template`. Harness: `PROVIDER_MODE=offline make dev-up` or `OMI_ENV_STAGE=offline`; both modes use instance-scoped filesystem storage under the owned harness state root, so GCS-backed uploads work without cloud credentials. Dev skips the startup-only Stripe price validation; plan catalog and checkout calls still require mode-matched Stripe credentials.

## Dependency lock

When intentionally changing backend Python dependencies, edit the relevant `requirements*.txt` input file and refresh the lock:

```bash
./scripts/update-python-lock.sh
```

By default, the lock refresh preserves already-locked package versions so unrelated transitive upgrades do not sneak into infrastructure changes. Set `PYLOCK_UPGRADE=1` only when intentionally refreshing dependency versions.

## Key env vars

Key env vars: `OPENAI_API_KEY` (LLM calls), `MODULATE_API_KEY` / `SONIOX_API_KEY` (STT; `HOSTED_PARAKEET_API_URL` only on fleet-off rollback), `GEMINI_API_KEY` / `ANTHROPIC_API_KEY` (desktop chat), `ENCRYPTION_SECRET` (tests), and `REDIS_DB_HOST` (fail-open rate limiting). `SERVICE_ACCOUNT_JSON` / `GOOGLE_APPLICATION_CREDENTIALS` are default Firebase Admin credentials; never commit them. When `SERVICE_ACCOUNT_JSON` is set, Firestore (and GCS) pin that customer-data SA and its `project_id` so GKE Workload Identity / a compute-project `GOOGLE_CLOUD_PROJECT` cannot silently win user-doc reads. Dev desktop-backend keeps ADC on the compute project for GCE/`agentVm`; quota and `llm_usage` use `get_customer_firestore_client()` from the Auth SA file (`FIREBASE_AUTH_CREDENTIALS_PATH`) so Beta sees production `based-hardware` entitlements without writing `agentVm` there.

Redis ACL user (optional): `REDIS_DB_USERNAME` names the user for every client built on `REDIS_DB_*`, and `PROACTIVITY_REDIS_USERNAME` the user for an explicit `PROACTIVITY_REDIS_HOST` (an inherited host reuses the main client). Unset or blank keeps the `default` user. A username and the password binding for that user must ship in the same revision.

## Support chat signing key

`INTERCOM_MESSENGER_SECRET_KEY` signs the token `POST /v1/users/support-chat-token` returns: HS256 `user_id`, `exp` (1 h) and the account's email when verified, for the caller only. Intercom requires it for phone apps from 2027-02-22; without it a person is treated as unidentified.

**Not provisioned yet.** It is deliberately absent from `backend/deploy/runtime_env/`: a Cloud Run revision that names a missing Secret Manager secret does not start. Without the key the route answers 404, the same as a server without the route, and the app logs in unsigned.

To provision, in this order: create one Intercom Messenger secret key enabled for both iOS and Android; store it as a Secret Manager secret of the same name; grant the backend runtime account access; add it under `secrets:` of the `backend` Cloud Run service in that environment's overlay and recompose.

## Chat SSE deadlines and gateway routing

Chat SSE deadlines: `AGENT_STREAM_SETUP_TIMEOUT_SECONDS` / `AGENT_STREAM_FIRST_EVENT_TIMEOUT_SECONDS` default `25`; heartbeat/max/cancel grace default `20`/`150`/`2`. Mobile opts into typed errors via `X-Omi-Chat-Failure-Protocol: 1`; missing/unknown headers keep legacy `done`. App/persona prompts add identity/style while preserving tools, safety, retrieval, memory and file guidance. Provider retries: `AGENT_STREAM_PROVIDER_MAX_ATTEMPTS` (3) with backoff/`MIN_RETRY_HEADROOM_SECONDS`. Managed agentic/desktop chat uses gateway Luna (`omi:auto:chat-agent`) only when **both** `OMI_LLM_GATEWAY_FEATURE_MODE=gateway` and `OMI_LLM_CHAT_AGENT_ROUTE=gateway` (aliases `luna`/`on`); `CHAT_AGENT_ROUTE=direct` is the chat-only kill switch. Authorized desktop public-web turns stay on the gateway `omi:auto:web-search` lane (Perplexity `sonar-pro`) instead of leaving the gateway for Anthropic server-side search; a tainted or unauthorized request stays on the chat-agent lane without search. Gateway silent-interval: `OMI_LLM_GATEWAY_FIRST_BYTE_TIMEOUT_SECONDS` (15) — no per-request `timeout=`. `desktop-backend` is a **separate** Cloud Run release with env declared inline in `.github/workflows/desktop_backend_*.yml`; backend-wide rollouts do not reach it, and an unset feature mode routes managed desktop chat direct to Anthropic. Public shared chat: `PUBLIC_SHARED_CONVERSATION_CHAT_MODE=off|gateway` (default off) + frontend OIDC. Detail: `backend/docs/runbooks/llm-gateway-fallback.md`.

## LLM gateway resilience

LLM gateway resilience: `OMI_LLM_GATEWAY_CONNECT_TIMEOUT_SECONDS` (default `3`), `OMI_LLM_GATEWAY_FIRST_BYTE_TIMEOUT_SECONDS` (default `15`), `OMI_LLM_GATEWAY_CIRCUIT_FAILURE_THRESHOLD` (default `2`), and `OMI_LLM_GATEWAY_CIRCUIT_COOLDOWN_SECONDS` (default `30`) bound the optional gateway hop. Gateway-first callers use the shared process-local circuit and may fall back only before stream output. Never restore a production `OMI_LLM_GATEWAY_URL` static IP: the backend deployment derives it after `verify-llm-gateway-serving.py` validates the ready Kubernetes workload, ingress/ILB attachment, and Cloud Run VPC smoke route.

## Runtime env contract

Runtime env contract: keep `backend/deploy/runtime_env.yaml` aligned with GKE Helm values and Cloud Run runtime env; run `backend/scripts/pre-deploy-check.sh` after backend runtime env or deploy workflow changes. The backend deploy must validate the exact JSON state emitted by `render_backend_runtime_env.py --state-output`, and any Cloud Run export/replace editor must preserve those literal values before apply. The `llm_gateway` manifest section owns the release, ingress, and static-address identity; a reserved address alone is never an endpoint contract. Helm deploys only the hand-maintained `backend/charts/llm-gateway/<env>_omi_llm_gateway_values.yaml`, so every key under the manifest's `llm_gateway.env` must also appear there with the same value or binding; the runtime env validator fails on a missing or different entry. Gateway-mode promotion requires the control-plane gate plus `probe-llm-gateway-from-cloud-run.sh` before Cloud Run revisions are created.

Playback and batch staging have four optional GCS read controls. The service
defaults each to on when its environment value is absent. Set the applicable
variable to `false` to restore that read path. The switches, counter labels and
verification are in the [SCA-4225 Wave 1 runbook](runbooks/private-sync-inventory-manifest-reuse.md#sca-4225-wave-1).
