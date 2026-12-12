# gp-mcp-oauth

Dark unit on db62e6235634. The router sources below match origin/main at
5d2aaea05af5. Paths in the source column are relative to backend/routers.
The matching sibling is integrations.py. There is no second oauth*.py
router. Key management and webhook settings have separate owners.

## Route table

Each verb is a separate registration. R means EffectPureRead and W means
EffectMutation. Effects describe the handler, excluding shell admission.
The 56 method/path pairs below have no cmd registration.

| Method and effect | Path | D5 boundary | Python source |
|---|---|---|---|
| GET R, POST W | /v1/mcp/keys | user | api_key_management.py:27-75 |
| GET R | /v1/mcp/keys/scopes | user | api_key_management.py:40-49 |
| DELETE W | /v1/mcp/keys/{key_id} | user | api_key_management.py:78-92 |
| GET R | /v1/mcp/oauth/grants | user | mcp.py:235-240 |
| DELETE W | /v1/mcp/oauth/grants/{grant_id} | user | mcp.py:243-255 |
| GET R, POST W | /v1/mcp/memories | MCP | mcp.py:258-285,418-503 |
| PATCH W, DELETE W | /v1/mcp/memories/{memory_id} | MCP | mcp.py:293-333 |
| GET R | /v1/mcp/memories/search | MCP | mcp.py:399-415 |
| GET R | /v1/mcp/conversations | MCP | mcp.py:576-618 |
| GET R | /v1/mcp/conversations/deleted | MCP | mcp.py:777-801 |
| GET R | /v1/mcp/conversations/search | MCP | mcp.py:804-850 |
| GET R | /v1/mcp/conversations/{conversation_id} | MCP | mcp.py:853-875 |
| GET R, HEAD R, DELETE R, POST W | /v1/mcp | transport | mcp_sse.py:107-155 |
| GET R, HEAD R, DELETE R, POST W | /v1/mcp/ | transport | mcp_sse.py:108-155 |
| GET R, HEAD R, DELETE R, POST W | /v1/mcp/sse | transport | mcp_sse.py:109-155 |
| GET R | /v1/mcp/sse/info | public | mcp_sse.py:250-277 |
| GET R, HEAD R | /.well-known/oauth-protected-resource | public | mcp_sse.py:158-175 |
| GET R, HEAD R | /.well-known/oauth-protected-resource/v1/mcp | public | mcp_sse.py:159-175 |
| GET R, HEAD R | /.well-known/oauth-protected-resource/v1/mcp/sse | public | mcp_sse.py:160-175 |
| GET R, HEAD R | /.well-known/oauth-authorization-server | public | mcp_sse.py:178-185 |
| GET R | /.well-known/openai-apps-challenge | public | mcp_sse.py:188-190 |
| GET R, POST W | /authorize | registered redirect, Firebase consent | mcp_sse.py:193-241 |
| POST W | /token | client and PKCE or refresh | mcp_sse.py:244-247 |
| GET R, PUT W, DELETE W | /v1/integrations/{app_key} | user | integrations.py:297-369 |
| GET W | /v1/integrations/{app_key}/oauth-url | user | integrations.py:463-528 |
| GET W | /v2/integrations/{app_key}/callback | one-use state | integrations.py:546-696 |
| GET R | /v2/integrations/{app_id}/memories | app | integration.py:209-265 |
| GET R | /v2/integrations/{app_id}/conversations | app | integration.py:267-390 |
| POST W | /v2/integrations/{app_id}/user/memories | app | integration.py:151-206 |
| POST W | /v2/integrations/{app_id}/user/conversations | app | integration.py:75-148 |
| GET R, POST W | /v1/users/developer/webhook/{wtype} | user | users.py:568-595 |
| POST W | /v1/users/developer/webhook/{wtype}/enable | user | users.py:604-608 |
| POST W | /v1/users/developer/webhook/{wtype}/disable | user | users.py:598-601 |
| GET W | /v1/users/developer/webhooks/status | user | users.py:633-657 |
| GET R | /v1/oauth/authorize | app lookup | oauth.py:55-151 |
| POST W | /v1/oauth/token | CSRF and Firebase | oauth.py:166-284 |

## D5 auth and OAuth token boundaries

* User routes accept the shell Firebase user and admin UID mechanisms.
  Authenticated tenant routes require GateEnforced. Never accept an owner
  from a JSON body. App routes use the developer-key shell slot with a
  dedicated integration verifier. It must check the app key, enabled_plugins,
  app capabilities and requested tenant and issue the app:uid rate key
  (integration.py:87-111,228-249). An ordinary developer key is insufficient.
* MCP uses AuthMCPKey and AuthMCPOAuth. GET on transport is a public 405,
  DELETE an authenticated stateless 204. The trailing slash uses Go's
  exact /{$} match to avoid catching descendants. The verifier supplies the key or grant ID as RateKey. Both REST and RPC check the
  durable memory_control/app_key_memory_grants entry in addition to scope.
  Key issuance hashes only the 32 hex characters after omi_mcp_ and returns
  the raw value once. Listing projects metadata. Omitted scopes include
  write access, explicit scopes stay narrow, people.cleanup is opt-in
  (backend/utils/mcp_api_keys.py:6-22, backend/config/mcp_scopes.py:10-32,
  backend/database/mcp_api_key.py:208-266,313-341).
* /token is separate from /v1/oauth/token. The former accepts registered
  clients using none or client_secret_post and binds a code to its redirect,
  audience and S256 verifier. An omitted resource retains the saved audience.
  Responses use no-store and no-cache. Access and refresh document IDs hash
  the complete opaque token (backend/utils/mcp_server/oauth.py:406-501,
  backend/database/mcp_oauth.py:396-415,862-987). Identity verification
  compares the grant owner, client, expiry, scope subset and resource
  (backend/database/mcp_oauth.py:1030-1080).
* Public consent and app OAuth have no shell tenant. The signed verifier
  on the app exchange compares the form against the HttpOnly Secure Strict
  omi_oauth_csrf cookie. This proves request binding only. Accounts must
  verify Firebase and enforce the account gate before enablement. The
  600-second cookie is distinct from the caller's opaque echoed state.
  Provider callbacks derive identity solely from consumed Redis state.
  OAuthProviderClient owns provider HTTP and secret configuration.
  OutboundWebhookSender owns target checks and pinned setup requests.
  Tests use local implementations with no provider or webhook delivery.

## Implicit state

* Integration documents merge under users/{uid}/integrations/{app_key},
  retaining created_at and absent refresh tokens. Calendar read selections
  live on the owner root. Gmail derives from google_calendar, with consent
  withheld by backend/utils/integrations_registry.py:13-53. See
  backend/database/users.py:3064-3122 and google_calendar_preferences.py:10-22.
* Redis oauth_state:{state} and optional oauth_code_verifier:{state} last
  600 seconds (integrations.py:39,112-141,489-525). The current Google
  registry uses no verifier. Developer settings use users:{uid}:developer:
  followed by webhook:{type} or webhook_status:{type}. Reading status fills
  absent flags. Audio settings split before the comma (backend/models/users.py:11-33,
  backend/database/redis_db.py:673-696, backend/utils/webhooks.py:674-683).
* Firestore roots are mcp_api_keys, mcp_oauth_grants,
  mcp_oauth_authorization_codes, mcp_oauth_access_tokens and
  mcp_oauth_refresh_tokens. Code, access and refresh lifetimes default to
  600 seconds, 3600 seconds and 365 days. A retry within 120 seconds can
  reissue twice without extending the window (backend/database/mcp_oauth.py:54-62,
  772-819,1151-1253). Redis API key markers are permanent. OAuth markers
  last an access lifetime (backend/database/api_key_cache.py:39-43,63-72,
  backend/database/mcp_token_cache.py:195-216).
* API and store are isolated by tools/archcheck/roles.go:54-102,288-307.
  The composition root must bind Storage to request-scoped Redis commands
  and owner-fenced transactions. List must page all matches and verify
  snapshot IDs. Supply the document ID as __id on grant_id scans. The test binding uses docstoretest's emulator client in
  real transactions with an owner marker read. No production client or
  server is installed here.

## Crash and race table

| Interruption or race | Durable outcome |
|---|---|
| Key create or consent before commit | Key and memory grant, or consent grant and code, commit together. A lost response requires fresh issuance. |
| Callback after GETDEL | Only one caller wins. A failed exchange requires a new authorization URL. |
| Concurrent code redemption | Transaction retries recheck consumed_at and expiry. Only one token pair commits. |
| Grant or key revoke | Redis marker precedes deletion or revocation. A failed marker prevents a success response. A committed marker can block use even if Firestore fails. |
| Refresh outside grace | Mark replay and invalidate the grant. Token validation always checks grant status. |
| Webhook configuration between URL and flag writes | Separate Redis operations can leave the old flag. Reapply the setting. |
| External calls | Provider failure returns an HTML error page. The app setup check must complete before enablement. |

## Parity traps and remaining adapter work

Discovery at the unqualified root describes the legacy /sse audience.
An MCP POST may mutate data even if its JSON-RPC method is a read.
Tool failures use structuredContent and isError, while envelope failures
use JSON-RPC error. See backend/utils/mcp_server/transport.py:395-418,
657-716,875-995,1021-1059 and payloads.py:29-55. Tool schemas capture
the twelve memory and conversation entries from registry.py:335-942.

This is an HTTP and credential core. Product supplies canonical encrypted
memory promotion, search, pagination, locked previews, conversation
processing and projections (backend/utils/mcp_server/handlers/memories.py:506-530,
679-746 and integration.py:114-148). Tests exercise dispatch with a product
fixture, including an emulator conversation detail read. They do not prove
the canonical processing pipeline. Python has no MCP conversation-create
method. Integration ingestion is the conversation write surface.

Remaining differences include simplified HTML instead of Firebase browser
templates, preconfigured clients and exact redirects instead of dynamic
client metadata and loopback matching, no positive bearer cache or repair
telemetry, and a subset of FastAPI validation and protocol edge cases.
The unit does not mount unrelated task, notification, Apple Health,
synthesis, profile or other MCP product routes. Keep it dark until the
production adapters, deletion admission, rate policies and parity vectors
are reviewed.
