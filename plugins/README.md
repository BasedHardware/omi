# Omi Plugins

This directory contains three distinct things:

## 1. `omi-plugin-sdk/` — shared SDK (models only)

`omi-plugin-sdk` is a small Python package that owns the Omi webhook
payload models (`omi_plugin_sdk.models`: `Conversation`, `TranscriptSegment`,
`ActionItem`, ...).

SDK installation differs by consumer:

- **Legacy monolith** (`plugins/main.py`, `plugins/Dockerfile`): installs the
  SDK through `plugins/requirements.txt`, which pins `./omi-plugin-sdk`.
- **Independently deployed `omi-*-app/` services**: each has its own
  `requirements.txt` and installs the SDK by relative path (`../omi-plugin-sdk`)
  from within its own directory — not via `plugins/requirements.txt`.

## 2. `omi-*-app/` — independently deployed plugin services (23)

Each `omi-<name>-app/` directory (notion, slack, dropbox, clickup, ...)
is a self-contained FastAPI service with its own `main.py`, dependency file,
and deploy descriptor (Dockerfile / Procfile / railway.toml). They are
deployed independently of each other and of the monolith. The GitHub, Google
Calendar, Hive, Linear, Whoop and X chat tools (twitter-chat-tools) apps were
retired on 2026-12-27 along with their Railway deployments.

## 3. Legacy monolith — `main.py` + `Dockerfile`

`plugins/main.py` is the old all-in-one plugin API (`uvicorn main:app`, built
by `plugins/Dockerfile`, deployed manually via
`.github/workflows/gcp_plugins.yml` — workflow_dispatch only). It is kept
only because that Cloud Run deploy target still exists. Its live routers: `basic/` (conversation_created),
`oauth/`, `zapier/`, `subscription/`, `notifications/`, and
`_multion/` (the last legacy integration, dormant). The Mentor and ChatGPT
routers were retired on 2026-12-01.
`templates/` holds the setup-flow HTML it serves; `.env.template` lists its
environment variables.

- History and keep/retire decision: see `LEGACY_MONOLITH.md`.
- Migration audit (historical): see `PLUGIN_REFACTOR_AUDIT.md`.

## Other directories

- `models.py` — root compatibility shim over `omi_plugin_sdk.models`.
- `scripts/check_plugin_imports.py` — imports every `omi-*-app/main.py` and
  builds their OpenAPI schemas (contract check for isolated-root builds).
- `scripts/check_plugin_boundaries.py` — keeps the SDK models-only and freezes
  the monolith's routes (`plugin-boundaries` check).
- `instructions/` — per-app instruction/asset content served to the mobile
  app.
- `hume-ai/`, `uber_call/` — standalone services hosted outside
  the monorepo's deploy workflows.
- `zapier/omi-zap/` — the Zapier integration package (not part of the monolith).
  Its jest suite runs via `run-tests.sh`, registered as `omi-zap-tests` in
  `.github/checks-manifest.yaml`.
- `import/` — plugin import tooling.
