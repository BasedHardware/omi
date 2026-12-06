# Authenticated standalone-plugin transport

Owner: `utils/plugin_transport.py`. First consumer: the pCloud completion of
#20498; delivery problem and acceptance are tracked in #20213.

## Authority and composition

Authenticated `GET /v1/apps/{app_id}` decorates a deep copy of the app's setup,
home and completion URLs with per-account capabilities. Cached/public marketplace
records never receive them; owner edits strip launch credentials before storage.
The existing Flutter/macOS setup flows already use these fields and append the
same UID hint, so no new client-specific auth channel or mobile-only state store
is introduced. The plugin consumes setup nonces atomically and uses an HttpOnly
session plus CSRF-protected POST forms for mutations. A query UID never authorizes.
A launch grant is one-use and short-lived, so every client fetches fresh details
immediately before each home-page or authentication-step open instead of reusing a catalog or earlier
response: the Flutter app detail page (auto-open, the settings button and
post-install), the macOS and Windows app sheets, the Windows Apps page's first-time
Install, and the web app detail page.
Refresh failure never falls back to an earlier capability. Query-aware UID
helpers preserve signed query bytes, and late reads for a departed account or
page cannot launch the browser. Setup retries use the existing client owners,
not another authorization endpoint or parallel token cache.

Finalized conversation fanout preserves SSRF target pinning, privacy redaction,
the existing durable idempotency key and legacy apps. Only a registered app gets
a signed delivery header and conversation-scoped saved-audio capability. Its
existing webhook URL must match the trusted registration origin; metadata edits
cannot redirect a capability to a different host. Re-enabling an auto-disabled
registered app checks that origin and sends a non-mutating `GET` to the app's
health path. The path is `/health` for pCloud and `/zapier/health` for Zapier.
Unregistered webhooks receive an empty `POST` probe.

The plugin durably admits a job before acknowledging delivery. Its persistent
store owns idempotency, per-file receipts, retry state, consent and connection
generation. It is not a new Omi conversation or audio source of truth. It reads
canonical saved audio through the existing playback path instead of attempting
to join uncorrelated live raw-audio callbacks. Missing audio is explicit.

`HEAD /v1/apps/{app_id}/backup-audio/{conversation_id}` rechecks current account
deletion, enabled-app availability and retained/unlocked/non-discarded conversation
ownership before a pending provider write. It does not inspect or enqueue audio.
`GET` applies the same checks and delegates the saved-audio manifest to
`utils/sync/playback.py`; it never accepts a caller-provided UID or download URL.
These are internal plugin-protocol endpoints, excluded from released-client SDKs.

## Wire protocol

Per-app HS256 JWTs use issuer `omi-plugin-transport/v1`, audience = app ID,
`sub` = authenticated UID, `iat`, `exp`, random `jti` and an exact `scope`:

| Scope | Lifetime | Binding |
| --- | --- | --- |
| `setup` | 10 minutes, consumed once | Registered HTTPS service and account |
| `status` | 10 minutes, repeatable read | Connected-state boolean for that account |
| `delivery` | 10 minutes | Account, request path, method, body SHA-256 (canonical JSON, or raw bytes for audio) |
| `audio` | 7 days maximum | Account and one conversation; fresh access checked on HEAD/GET |
| `zapier-connection` | Until disconnect or replacement | Account and current Zapier connection ID in Redis |

Signed deliveries for a registered app: finalized-conversation webhooks, chat-tool
calls (`utils/retrieval/tools/app_tools.py`), realtime transcript webhooks
(canonical JSON) and realtime audio-bytes webhooks (SHA-256 of the exact body).
A chat tool whose endpoint is off the registered origin is not called.

Setup/status URL parameter: `omi_token`. Delivery header:
`X-Omi-Plugin-Authorization` (raw JWT). Canonical JSON is UTF-8 encoding of
`json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=True,
allow_nan=False)`. The signed payload includes `_omi_backup_audio_token`.
Audio/access reads use `Authorization: Bearer <audio-scoped JWT>`.

At connect time, Zapier exchanges the `setup` grant with the backend via
`POST /v1/apps/{app_id}/zapier-connection`. The backend returns a credential
for the grant subject. Zapier records its `jti` with the user's connection
state and uses the returned token as `authData.token` in the API Bearer header.
The status, setup and delivery credentials retain their original lifetimes.

The Zapier plugin defaults to `OMI_ZAPIER_AUTH_MODE=transition`. This serves
legacy requests and logs one `zapier_unsigned_request_count=1` event per
unsigned fallback. A verified connection credential must match the current
connection ID in either mode. Supplied delivery signatures are always checked.
Release/David provision the matching transport registration on the backend and
`OMI_PLUGIN_SIGNING_KEY` plus `OMI_ZAPIER_APP_ID` on the plugin. Set the mode
to `enforce` after existing Zapier connections have updated their credentials
and backend deliveries are signed. Enforce mode requires credentials and
returns HTTP 503 when the plugin transport is unconfigured.

The pCloud verifier is independently deployed and uses the same explicit wire
contract, tested against the actual backend signer. The models-only plugin SDK
is not expanded into an auth/worker framework. No unsigned fallback is accepted
by this new service. Old unregistered apps retain their existing behavior; this
does not retroactively secure all other plugins.

## Standalone OAuth plugins

`plugins/*/omi_plugin_auth.py` is one module copied unchanged into each standalone
app that holds per-account third-party credentials (Twitter tools, Slack, Google
Calendar, Notion, Dropbox, Linear, Whoop, Hive, ClickUp); each app directory deploys
on its own. `plugins/test_omi_plugin_auth.py` keeps the copies identical and drives
every app's real routes against this signer
(`bash scripts/run-plugin-account-binding-tests.sh`). The plugin is configured with
`OMI_PLUGIN_APP_ID` and `OMI_PLUGIN_SIGNING_KEY`, the same values registered here.

- `/tools/*` and backend webhooks require one delivery token whose subject equals
  the account the route acts on (body `uid` or query `uid`).
- A settings page or OAuth start needs an unused `setup` grant for the account
  (one use per plugin process) or the app's session cookie (HttpOnly, Secure,
  SameSite=Lax, 24 hours). The grant starts that session. Settings writes, API-key
  connect and disconnect (POST) require it. Slack and ClickUp gate their page and
  OAuth start this way and keep their own post-OAuth settings cookie for writes.
- OAuth `state` is random and held in a signed, account-bound cookie for the
  browser that started the flow (and server-side per account where the app already
  stores state). The callback takes the account from that cookie.
- The setup-status route (`setup_completed_url`) answers only a `status` grant for
  the account (`omi_token`, reusable until it expires; the backend's setup checks
  and the Omi app send one) or that account's session.
- Fails closed: 503 when unconfigured, 401 on a missing or mismatched credential.
  There is no unsigned mode.

Rollout order for these apps, so live plugins keep working. Plugins deploy only by
manual workflow dispatch, so each step finishes before the next starts:

1. Generate a distinct random key (≥ 32 bytes) per app. Add each app to the
   backend's `OMI_PLUGIN_TRANSPORT_JSON` (`base_url` = the plugin's HTTPS origin)
   on every service that runs chat tools, realtime/conversation fanout, app setup
   checks or the OAuth token endpoint. Old plugins ignore the extra header and
   `omi_token`.
2. Deploy the backend that signs chat-tool and realtime calls and sends setup and
   status grants; confirm the serving revision.
3. On each plugin service set `OMI_PLUGIN_APP_ID` and `OMI_PLUGIN_SIGNING_KEY`,
   then deploy the plugin.

Users reopen each app's settings from Omi once to get the new session; the
previous Twitter disconnect secret (`TWITTER_TOOLS_SECRET`) is no longer read.

## Configuration and rollout boundary

`OMI_PLUGIN_TRANSPORT_JSON` is a **server-only secret**, mapping registered app IDs
to `base_url` and a distinct random `key` of at least 32 bytes. The optional
`health_path` is appended to `base_url` and defaults to `/health`. Set it to
`/zapier/health` for the Zapier registration. No value is
provisioned here. The pCloud service gets only its own app ID and key. Existing
backend runtime releases do not acquire a new required secret from this PR.
Before enabling a registration, its optional runtime binding must be reviewed
and provisioned across every host that executes finalized conversation fanout.
That deployment/configuration work is intentionally not performed by this
source-only task. The completion PR remains draft until the release checklist
is satisfied; do not merge an unsigned foundation first as a workaround.

Do not log capability-bearing URLs, header values, provider error bodies,
credentials or private payloads. The standalone app/proxy disable query access
logs. Signing-key rotation requires coordinated admission pause and handling of
outstanding jobs; encryption-key rotation is separate and tested in the plugin.

Architecture/implementation checklist and durable-storage topology:
[`plugins/omi-pcloud-app/README.md`](../../plugins/omi-pcloud-app/README.md).

## Verification ownership

The manifest-backed pCloud suite exercises real HTTP routing, cookie/CSRF/expiry,
body/account binding, durable partial success, consent, revocation and key rotation.
Run `bash scripts/run-plugin-zapier-tests.sh` from the repository root to verify
the shared plugins app's health routes, the Zapier setup page and its integration clients.
Backend tests exercise metadata copying, registered-origin restrictions, actual
fanout composition, legacy behavior and current access checks. These are
hermetic; live pCloud grant/callback and volume recovery verification belong to
the deploying operator. No live verification is implied by mocked provider IO.
