DESIGN: Port the third-party integration surface (connection status, calendar reads, outbound OAuth connect/callback/disconnect, the developer-app API, imports) to one `apix` unit in three slices. Go never holds a provider credential in plaintext at rest and never becomes a second writer of the legacy credential rows until the custody request is answered. Six routes stay in Python.

Rev 2 (closes review `REVISE BEFORE CODE` on `9690df988bf0`): R1, every security departure and invariant cell is now count-only and points at SCA-8351. R2, the Slice-1b refresh precondition is the Firestore `LastUpdateTime` of the leased read (`docstore.UpdateAtVersion`), not a `generation` field that Python writers never bump, so no Python writer changes. R3, row 33 accounts for Plugin Transport v2 (signed setup links, pinned delivery client) and stays on Python until a signer port and its secret access are granted. Also: C10 separates the deletion fence from G1–G3, C1 states Go's atomic consume, and the erasure request records that X post vectors are already purged.

Python read at `origin/main` `a09850cd62db753029556299a53e7c46a9582b2a`. Every `file:line` below is at that commit, relative to `backend/`.

Unit `integrations`, lane `gp-36-integrations`, branch `lane/gp-36-integrations` from `go-port/integration` `08132ca50cd`. Packages: `internal/api/integrations` and `internal/adapters/integrationstore`. This draft is design only: no Go code, no corpus.

SECURITY-FINDING: count=8 (redacted — see private tracker SCA-8351)

## Decisions

1. **Slices go by credential exposure, not by router.** Slice 1a reads no credential. Slice 2a writes connection state but no credential. Slices 1b and 2b read or write credentials, and are blocked on [`requests/token-custody.md`](requests/token-custody.md). Slice 3 needs a durable job runner. The custody question can then never block the token-free routes.
2. **No plaintext credential in Go, at rest or in a port.** `backend/docs/integrations/oauth-control-plane.md` makes Python the credential authority and forbids a rewrite from reading the live plaintext rows. Go reads and writes credential fields only through a `GrantVault` port. That port is implemented once the captain picks custody path A (the control-plane vault) or path B (seal the legacy rows in place with the existing `ENCRYPTION_SECRET` through `platform/crypt`). Either path adds no new secret.
3. **Python keeps every LLM-backed route, the X sync, and the messaging webhook.** Each of these is a pipeline or a long-running process that no API unit owns (see Subtract).
4. **Every credential write is field-scoped and has a precondition.** A refresh, a reauth mark or a callback store is an `Update` on an existing document with a precondition, or a `Create`. It is never a whole-document `set(merge)` of a dict read earlier. Python writers' conformance is reviewed privately (SCA-8351).

## 1. Route inventory (44 routes, 9 routers)

Auth key: `U` = Firebase user (`apix.AuthFirebaseUser`, so README fences G1–G3 apply). `K` = developer-app API key, `Bearer` header plus `uid` query (`integration.py:88-93`). `N` = none (the browser comes back from a provider). `F` = form-posted Firebase ID token plus double-submit cookie (`oauth.py:174-185`).

| # | Method, path | Python | Auth | Slice |
| --- | --- | --- | --- | --- |
| 1 | `GET /v1/integrations/{app_key}` | `routers/integrations.py:297-332` | U | 1a |
| 2 | `GET /v1/calendar/onboarding/status` | `routers/calendar_onboarding.py:62-70` (state `:30-59`) | U | 1a |
| 3 | `GET /v1/x/connection-status` | `routers/x_connector.py:155-157` → `utils/x_connector.py:679-692` | U | 1a |
| 4 | `GET /v1/x/posts` | `routers/x_connector.py:160-174` → `database/x_posts.py:124-146` | U | 1a |
| 5 | `GET /v1/calendar/meetings/{meeting_id}` | `routers/calendar_meetings.py:99-123` | U | 1a |
| 6 | `GET /v1/calendar/meetings` | `routers/calendar_meetings.py:126-149` | U | 1a |
| 7 | `GET /v1/messaging/links` | `routers/messaging.py:42-65` | U | 1a (needs the entitlements port) |
| 8 | `GET /v1/import/jobs` | `routers/imports.py:267-308` | U | 1a |
| 9 | `GET /v1/import/jobs/{job_id}` | `routers/imports.py:311-354` | U | 1a |
| 10 | `GET /v2/integrations/{app_id}/memories` | `routers/integration.py:209-264` | K | 1a (needs the memories read port) |
| 11 | `GET /v2/integrations/{app_id}/conversations` | `routers/integration.py:267-389` | K | 1a (needs the conversations-read view) |
| 12 | `POST /v2/integrations/{app_id}/search/conversations` | `routers/integration.py:392-524` | K | 1a (needs the transcript-search port) |
| 13 | `GET /v2/integrations/{app_id}/tasks` | `routers/integration.py:579-715` | K | 1a (needs the action-items read port) |
| 14 | `GET /v1/calendar/google/calendars` | `routers/google_calendar.py:92-96` (`:61-89`) | U | 1b |
| 15 | `GET /v1/calendar/google/events` | `routers/google_calendar.py:195-271` | U | 1b |
| 16 | `GET /v1/calendar/capture-gaps` | `routers/google_calendar.py:274-355` | U | 1b |
| 17 | `PUT /v1/integrations/{app_key}` | `routers/integrations.py:335-351` | U | 2a |
| 18 | `PUT /v1/integrations/apple-health/sync` | `routers/integrations.py:372-449` | U | 2a |
| 19 | `POST /v1/calendar/onboarding/skip` | `routers/calendar_onboarding.py:73-81` | U | 2a |
| 20 | `POST /v1/calendar/onboarding/reset` | `routers/calendar_onboarding.py:88-96` | U | 2a |
| 21 | `POST /v1/calendar/meetings` | `routers/calendar_meetings.py:52-96` | U | 2a |
| 22 | `POST /v1/messaging/link-proofs` | `routers/messaging.py:27-39` → `database/messaging.py:88-105` | U | 2a (needs the entitlements port) |
| 23 | `DELETE /v1/messaging/links/{link_id}` | `routers/messaging.py:68-76` → `database/messaging.py:265-304` | U | 2a |
| 24 | `PATCH /v1/messaging/links/{link_id}` | `routers/messaging.py:79-89` → `database/messaging.py:253-263` | U | 2a |
| 25 | `GET /v1/integrations/{app_key}/oauth-url` | `routers/integrations.py:463-528` | U | 2b |
| 26 | `GET /v2/integrations/{app_key}/callback` | `routers/integrations.py:656-696` (handler `:549-653`) | N | 2b |
| 27 | `DELETE /v1/integrations/{app_key}` | `routers/integrations.py:354-369` | U | 2b (deletes a credential row) |
| 28 | `PUT /v1/calendar/google/calendars` | `routers/google_calendar.py:99-116` | U | 2b (provider read and refresh before the write) |
| 29 | `GET /v1/x/oauth-url` | `routers/x_connector.py:78-93` → `utils/x_connector.py:137-170` | U | 2b |
| 30 | `GET /v1/x/oauth/callback` | `routers/x_connector.py:119-152` | N | 2b |
| 31 | `POST /v1/x/disconnect` | `routers/x_connector.py:182-185` → `utils/x_connector.py:695-697` | U | 2b |
| 32 | `GET /v1/oauth/authorize` | `routers/oauth.py:55-151` | N | 2b (inbound app OAuth: HTML consent page) |
| 33 | `POST /v1/oauth/token` | `routers/oauth.py:166-288` | F | 2b (outbound `setup_completed_url` GET) |
| 34 | `POST /v2/integrations/{app_id}/notification` | `routers/integration.py:527-576` | K | 3 (push fanout) |
| 35 | `POST /v1/import/transcripts` | `routers/imports.py:121-225` | U | 3 |
| 36 | `POST /v1/import/limitless` | `routers/imports.py:59-118` | U | 3 |
| 37 | `POST /v1/import/jobs/{job_id}/cancel` | `routers/imports.py:357-379` | U | 3 |
| 38 | `DELETE /v1/import/jobs/{job_id}` | `routers/imports.py:387-399` | U | 3 |
| 39 | `POST /v1/connectors/synthesize` | `routers/integrations.py:253-294` | U | Python-kept: LLM (`utils/llm/connector_synthesis`) |
| 40 | `POST /v2/integrations/{app_id}/user/conversations` | `routers/integration.py:75-148` | K | Python-kept: `process_conversation` (LLM), Maps geocode, webhook fanout `utils/app_integrations.py:217` |
| 41 | `POST /v2/integrations/{app_id}/user/memories` | `routers/integration.py:151-206` | K | Python-kept: `extract_memories_from_text` (LLM) for `text` bodies (`utils/conversations/memories.py`) |
| 42 | `POST /v1/x/sync` | `routers/x_connector.py:177-179` → `utils/x_connector.py:482` | U | Python-kept: X fetch, X refresh, LLM memory extraction, vector upsert |
| 43 | `POST /v1/messaging/webhooks/{adapter_id}` | `routers/messaging.py:112-126` | provider signature | Python-kept: in-process gateway registry started at `main.py:280` |
| 44 | `DELETE /v1/import/limitless/conversations` | `routers/imports.py:402-421` | U | Subtract: constant no-op body. Retire through the captain's retired-route manifest |

Totals: Slice 1 = 16 (1a: 13, 1b: 3). Slice 2 = 17 (2a: 8, 2b: 9). Slice 3 = 5. Python-kept = 5. Subtract = 1.

All 44 are on the legacy-missing baseline (`route_policy_legacy_missing_routes.txt`, for example `:27,141,142,247-250,449-452,468,469`). Every rate or size policy below is therefore stated for the first time in Go.

Route-table hazards the mount file must keep:
- `task_integrations` is mounted before `integrations` (`app_roles.py:215-216`). The concrete `GET /v2/integrations/{asana,clickup,google-tasks,todoist}/callback` (legacy list `:243-246`) must win over row 26's wildcard.
- `notifications` owns `POST /v1/integrations/notification` (users unit). Rows 1, 17 and 27 must not match that method and path.
- Row 18's `apple-health/sync` contains a `/`, so it never matches row 17's `{app_key}`.

### Slice order and gates

| Step | Routes | Gate before traffic |
| --- | --- | --- |
| 1a | 1–13 | Rows 7: entitlements port. Rows 10–13: developer-app read ports ([`requests/app-api-reads.md`](requests/app-api-reads.md)). Rows 1–9 depend only on this unit |
| 2a | 17–24 | Rows 22–24: entitlements port and the messaging store's transactions ported as they are |
| custody | — | Captain picks A or B ([`requests/token-custody.md`](requests/token-custody.md)). Under B, Python's readers accept sealed fields **before** Go writes one |
| 1b, 2b | 14–16, 25–33 | Custody answered; egress client ([`requests/oauth-egress.md`](requests/oauth-egress.md)); every SCA-8351 item that names a 2b route is closed in Go's design or ruled accepted. 1b: every refresh or reauth write is `UpdateAtVersion` at the `LastUpdateTime` of the leased read (`internal/platform/docstore/docstore.go:340`, C6); no Python writer change is a prerequisite. Row 33: the plugin-transport signer port and the Go runtime's access to `OMI_PLUGIN_SIGNER_JSON` (C12); until both exist row 33 stays on Python |
| 3 | 34–38 | Job kinds and upload staging ([`requests/import-jobs.md`](requests/import-jobs.md)); notification intent ([`requests/notification-intent.md`](requests/notification-intent.md)) |

### Subtract: Python not ported

| Python | Why | Evidence |
| --- | --- | --- |
| PKCE branch of the generic flow, `routers/integrations.py:518-523` | dead: no provider sets `requires_pkce` (`utils/integrations_registry.py:13-44`), and the callback never reads `oauth_code_verifier:*` (`:685-695`) | `git grep requires_pkce` |
| `OAuthProviderConfig.fetch_additional_data` hook, `routers/integrations.py:544-546,629-633` | always `{}` | single definition |
| `token_request_type` `json`/`params` branches, `routers/integrations.py:593-607` | the only provider uses `form` | registry |
| Process-global `httpx.AsyncClient` and its shutdown hook, `routers/integrations.py:41-60,699-702` | lifecycle code, not behaviour | — |
| Row 44's body | answers `deleted_count: 0` with no I/O | `routers/imports.py:416-421` |
| `x_connector` docstring callback path `/v2/integrations/x/callback` (`routers/x_connector.py:6`) | row 26 would answer `config_error` for `x` (`x` is not in the registry). The X flow consumes state only at row 30 | production `X_OAUTH_REDIRECT_URI` unread |
| `get_import_job_status` 403 on a foreign job (`routers/imports.py:335-336`), same at `:363-364,393-394` | Go answers 404, so a job id's existence is not revealed (departure D-I2) | — |

## 2. Third-party token custody and security invariants

`GrantVault` is the only port that touches credential fields:

```go
type GrantVault interface {
	// Lease runs fn with a usable access token, refreshing at most once. It never returns the token.
	Lease(ctx context.Context, call apix.Call, provider Provider, fn func(ctx context.Context, bearer string) error) error
	// Store creates the row when seen is zero, else replaces it at the LastUpdateTime seen (docstore.UpdateAtVersion).
	Store(ctx context.Context, owner string, provider Provider, g ExchangedGrant, seen time.Time) error
	Disconnect(ctx context.Context, call apix.Call, provider Provider) (existed bool, err error)
}
```

| # | Invariant | Python today | Go |
| --- | --- | --- | --- |
| C1 | `state` is 256-bit random, bound to `{uid, provider}`, TTL 600 s, **single-use by one atomic consume** | generic flow: `secrets.token_urlsafe(32)` and `SETEX` (`integrations.py:491-497`), `GETDEL` (`:129`). X flow: written at `utils/x_connector.py:150-159`, consumed at `:173-191` | each flow consumes its state with one atomic `redisx` `GetDel`, before any provider call. A missing state, a provider mismatch (`:574`) or a missing uid answers `invalid_state` and writes nothing |
| C2 | the grant activates only for the account that started the consent and finished it | reviewed privately (SCA-8351) | departure D-O2; see SCA-8351 |
| C3 | the post-consent redirect target comes from a fixed set | X: reviewed privately (SCA-8351). The generic flow is fixed at `omi://{key}/callback` (`integrations.py:89,105,642`) | departure D-O3; see SCA-8351 |
| C4 | encrypted at rest | plaintext fields `access_token`, `refresh_token` on `users/{uid}/integrations/{google_calendar,x}` (`database/users.py:2998-3015`, `utils/x_connector.py:228-243`), as `oauth-control-plane.md` already records | `GrantVault` only. Path B: `platform/crypt.Codec` (HKDF per uid, AES-GCM, `ENCRYPTION_SECRET`, as `utils/encryption.py:15-70`) into `*_enc` fields, with the plaintext fields deleted in the same write. Go never writes a plaintext token. Its read accepts plaintext only to seal it on that write |
| C5 | no credential crosses a port, a log, a metric label or a response | logs carry only a sanitized provider body (`integrations.py:646-648`, `utils/x_connector.py:211`) | the same sanitization; errors are typed (`apix.Reason`), never the provider body |
| C6 | credential writes are field-scoped with a precondition (Decision 4) | reviewed privately (SCA-8351) | `Lease` reads the row with its server `UpdateTime` (`docstore.Tx.GetVersion`). A refresh is `UpdateAtVersion(access_token_enc, expires_at, updated_at)` at that time, so the precondition is `firestore.LastUpdateTime(leased)` (`internal/platform/docstore/docstore.go:340`). Every Python writer of the row (`database/users.py:2998-3015` `set(merge)`, called from `routers/integrations.py:637` and `utils/retrieval/tools/google_utils.py:67,132`) advances `UpdateTime` on each write, so any interleaved Python refresh, reauth mark or reconnect fails Go's precondition with no Python change; Python never bumps a `generation` field, so none is used. A failed precondition or a missing document drops Go's write and never recreates the row. Reauth is the same `UpdateAtVersion` shape |
| C7 | the legacy `PUT /v1/integrations/{key}` cannot inject a credential | refuses registry OAuth keys before persisting (`integrations.py:343-345`) | departure D-C7; see SCA-8351. Evidence still needed is listed under Production state not read (read budget on the request) |
| C8 | egress only to fixed provider hosts; developer URLs through the SSRF dialer | token, revoke and API hosts are literals (`utils/integrations_registry.py:34-35`, `utils/x_connector.py:72-74`, `utils/retrieval/google_calendar_selection.py:18`). The developer `setup_completed_url` goes through `safe_request_target` with redirects off (`oauth.py:226-233`) | one `providerhttp` client per provider: fixed scheme, host and path, `CheckRedirect` refuse, response bounded. `setup_completed_url` and every developer URL use `safehttp.PublicDial` plus `Breakers` (`internal/platform/safehttp`) with redirects off and, matching `get_pinned_delivery_client`, no keep-alive reuse across pinned hosts (C12). No route takes a URL that Go fetches, except the developer's stored URL |
| C9 | revocation at the provider | none: disconnect deletes or blanks the row (`integrations.py:364`, `x_connector.py:695-697`); account deletion deletes the subtree (`database/user_data_deletion.py:157-160`) | D-R1, off by default (parity). When on: Google `POST https://oauth2.googleapis.com/revoke` and X `POST https://api.x.com/2/oauth2/revoke` run synchronously **before** the row delete, within a 3 s budget. `invalid_token` counts as revoked. On failure the row is still deleted and `omi_integrations_revoke_total{outcome="failed"}` counts it. A per-`{uid,provider}` Redis lock refuses oauth-url while a revoke is in flight, because a late revoke kills a replacement grant (`oauth-control-plane.md`, "Reconnect is permitted only after…") |
| C10 | account deletion | U routes: the deletion fence `_account_deletion_status` (`utils/other/endpoints.py:103-117`, fail-closed 503) via `enforce_account_deletion_http_access` (`:121-134`) inside the Firebase user dependency. This fence is separate from README gates G1–G3 (account cutover, directory-plane resolution, BYOK enrolment), which `apix.AuthFirebaseUser` must also clear. Row 33 calls the HTTP fence itself (`oauth.py:193`). K and N routes: reviewed privately (SCA-8351) | U routes: the shell's deletion fence plus G1–G3 per the README. Other routes: departure D-A1; see SCA-8351. Wipe coverage is below |
| C11 | developer-app API key | `sha256` of the key minus `sk_`, compared by an indexed lookup (`utils/apps.py` `verify_api_key`) | the same hash lookup through the apps-catalog port; no plaintext comparison |
| C12 | inbound app OAuth (rows 32–33) | double-submit cookie `omi_oauth_csrf`, HttpOnly, Secure, SameSite=Strict, 600 s, `hmac.compare_digest` (`oauth.py:52,127-150,174`); Firebase ID token verified (`:180-191`); deletion fence (`:193`). **Plugin Transport v2** on row 33: `plugin_transport(app.id)` reads `OMI_PLUGIN_TRANSPORT_JSON` (`utils/plugin_transport.py:171-200`; a malformed registration answers 503, `oauth.py:202-207`). For a registered app, `setup_completed_url` is rewritten by `transport.setup_url(url, uid, 'status')` (`oauth.py:218-225`; `plugin_transport.py:136-140`), which mints an Ed25519 `EdDSA` JWT (`iss`, `aud`=app id, `sub`=uid, `scope`, `exp`, `jti`, launch binding; `:106-126`) from `OMI_PLUGIN_SIGNER_JSON`, checked against `OMI_PLUGIN_VERIFY_KEYS` (`:38-52`), and is fetched with `get_pinned_delivery_client()` (`oauth.py:227`; `utils/http_client.py:565-582`, keep-alive off because pinned dials present another hostname). The returned `app_home_url` is signed the same way with scope `setup` (`oauth.py:278-286`) | row 32 ported as is. Row 33 ports the cookie, ID-token and fence checks as is; paid-app, private-app and tester checks and `enable_app` go through the apps-catalog port; the signed setup links need a plugin-transport signer port shared with `appscatalog` (which today refuses to mount when `OMI_PLUGIN_TRANSPORT_JSON` is set, `internal/api/appscatalog/config.go:33-47`). **Access caveat:** minting needs the Go runtime's service account to read the `OMI_PLUGIN_SIGNER_JSON` secret, an access change that needs David's approval. Recommendation: row 33 stays on Python until that grant and the signer port exist ([`requests/oauth-egress.md`](requests/oauth-egress.md)) |

### Wipe coverage (`account_deletions/{uid}`; account-lifecycle unit owns the runner)

| Record | Python wipe | Go requirement ([`requests/account-erasure.md`](requests/account-erasure.md)) |
| --- | --- | --- |
| `users/{uid}/integrations/*` (credentials) | subtree purge, `database/user_data_deletion.py:157-160`; no provider revoke | revoke first (C9 path, best effort, 24 h disposition per `oauth-control-plane.md`), then purge |
| `users/{uid}/meetings`, `users/{uid}/x_posts`, `users/{uid}.google_calendar_read_selections` | subtree or user-doc purge | unchanged |
| X post vectors (`database/vector_db.upsert_x_post_vectors_batch`, namespace `ns_x`) | `delete_all_user_vector_copies` purges and verifies `X_POSTS_NAMESPACE` (`database/vector_db.py:1491-1507`) | unchanged |
| `channel_*` messaging rows | `MessagingStore.delete_account` (`services/users/account_deletion.py:498-500`) | unchanged; Go adds no messaging collection |
| `import_jobs/{job_id}` (top-level, field `uid`) | no deletion reference found (`git grep import_jobs`) | purge `where uid ==` |
| `x_connector_users/{uid}` (top-level registry) | no deletion reference found | delete |
| Redis `oauth_state:*`, `x_oauth_state:*` (uid inside, 600 s) and import-quota keys | expire | expire; no new Redis key outlives 600 s except the quota window |
| staged upload files | local `_temp/` (`routers/imports.py:43`) | object-store prefix by uid, purged by the owner (see import-jobs request) |

## 3. Reads, writes, cost, external APIs

### Reads

| What | Route rows |
| --- | --- |
| `account_deletions/{uid}` | every row, inside each fenced read or write |
| `users/{uid}/integrations/{key}`, field mask `connected, granted_scopes, reauth_required, reauth_reason, onboarding_skipped, handle, post_count, memory_count, syncing, last_synced_at, last_sync_source`. Token presence is reduced to a bool inside the adapter (`calendar_onboarding.py:42`) | 1, 2, 3 |
| `users/{uid}` field `google_calendar_read_selections` | 1 (google_calendar), 14–16, 28 |
| `users/{uid}/x_posts` ordered by `created_at` desc, limit ≤500; with `kind`, the equality scan of the whole kind and an in-memory sort (`database/x_posts.py:132-139`) | 4 |
| `users/{uid}/meetings/{id}`; range scan limit `CalendarMeetingsLimit` | 5, 6, 21 |
| `channel_*`, `channel_capacity/{channel}/members/{uid}`, waitlist, kill-switch doc (`utils/messaging/access.py:30-38`) | 7, 22–24 |
| `import_jobs` where `uid ==`, limit clamp 1..1000 (`imports.py:284`); `import_jobs/{id}` | 8, 9, 37, 38 |
| app doc, API-key hash, Redis enabled-apps set (`integration.py:99-106`) | 10–13, 34 |
| memories (limit ≤1000), conversations (≤1000, ≤1000 segments each), Typesense search plus hydration, action items (≤1000) | 10–13 |
| `GrantVault.Lease` (credential) | 14–16, 28 |
| `conversations` by `started_at`, ≤500, pad 24 h (`google_calendar.py:147-152,342-351`) | 16 |
| Redis `oauth_state:{s}` / `x_oauth_state:{s}` `GETDEL` | 26, 30 |

### Writes

| What | When |
| --- | --- |
| `users/{uid}/integrations/{key}` non-credential fields, merge (`database/users.py:2998-3015`: `updated_at`; `created_at` when absent) | 17, 18 (`apple_health`), 19, 20 |
| `users/{uid}/integrations/{key}` credential fields via `GrantVault` | 26, 30 (store); 14–16, 28 (refresh, reauth); 27, 31 (disconnect) |
| `users/{uid}/integrations/x` `{connected:false, access_token:'', refresh_token:''}` (parity) and `x_connector_users/{uid}` delete | 31 |
| `x_connector_users/{uid}` set | 30 |
| `users/{uid}.google_calendar_read_selections.{account_key}` `Update` (never recreates a deleted user, `database/google_calendar_preferences.py:28-30`) | 28 |
| `users/{uid}/meetings` transactional upsert on `(calendar_event_id, calendar_source)` (`database/calendar_meetings.py` `_upsert_meeting_transaction`) | 21 |
| `channel_link_proofs/{key}` create plus the user mirror (`database/messaging.py:101-104`); unlink transaction plus recursive deletes (`:265-304`); settings batch (`:253-263`) | 22, 23, 24 |
| Redis `oauth_state:{s}` `SET EX 600`; `x_oauth_state:{s}` `SET EX 600` | 25, 29 |
| users enabled-apps Redis set and install count (`oauth.py:263-271`) | 33 |
| `import_jobs/{id}` create, cancel, progress, delete; import-quota reserve and release (`database/import_quotas.py`) | 35–38 |
| push notification intent | 34 |

### Cost per request

| Rows | Python today | Go |
| --- | --- | --- |
| 1–3 | 1 read (+1 user-doc read for google_calendar) | marker + same |
| 4 | ≤limit reads; with `kind`, **every** post of that kind | marker + ≤limit. With `kind`, the same scan (parity) until an index exists (named, not added) |
| 7 | N links + per channel (2): plan read, kill-switch doc, seat read, waitlist read | marker + same through ports |
| 10–13 | 1 app read, 1 key query, 1 Redis, up to 1000 docs. **No rate policy on reads** (`integration.py:209-715`); only rows 40–41 are limited (`:96,172`) | same reads. Open question for the captain: declare `integration:reads` per `{app_id}:{uid}` (not shipped as parity) |
| 14–16 | 1 integration read, 1–20 Google catalog pages (`google_calendar_selection.py:20`), 1 events page (≤500), on 401 one refresh POST and 1 write; 16 adds ≤500 conversation reads | marker + same; refresh is 1 `Update` with a precondition |
| 25 / 29 | 1 Redis `SETEX` | same |
| 26 / 30 | 1 Redis consume, 1 token POST (30: + `GET /2/users/me`), 1 exists read + 1 set | consume, POST, 1 transaction (marker + store) |
| 33 | Firebase verify, app read, enabled check, optional developer GET, paid check, enable + count | same |
| 35 | quota Lua (`import_quotas.py:14-30`), job create, upload staging; then in-process parsing | quota, job create, object-store write, 1 job enqueue |
| 36 | job create, staging, in-process parse (`imports.py:59-118`) | job create, object-store write, 1 enqueue; declared policy D-I1 (reason: SCA-8351) |

External APIs: Google `accounts.google.com/o/oauth2/v2/auth` (browser), `oauth2.googleapis.com/token`, `www.googleapis.com/calendar/v3`; X `x.com/i/oauth2/authorize` (browser), `api.x.com/2/oauth2/token`, `api.x.com/2/users/me`; developer `setup_completed_url`; Firebase ID-token verification; push delivery (row 34). Python-kept rows also call LLMs, Google Maps, the X timeline, RapidAPI and developer webhooks.

The production number that would prove it: `omi_api_requests_total{unit="integrations",route="/v2/integrations/{app_key}/callback",reason!="ok"}` against Google's token-endpoint error count for the same window. After cutover they must agree, and `reason="invalid_state"` must not rise.

## Implicit state

| State | Python | Go |
| --- | --- | --- |
| Provider registry | static dict, one provider `google_calendar` with capability aliases; keys normalized `strip().lower().replace('-','_')` (`utils/integrations_registry.py:13-53`) | `rules.Providers`, a Go literal with a table test against the Python dict |
| Consent scopes | capabilities minus `consent_pending_scopes` (gmail) (`integrations_registry.py:30,56-77`); full `calendar` scope plus contacts | the same derivation; a test pins the joined scope string |
| Gmail derived integration | rides the `google_calendar` grant and needs `gmail.readonly` in `granted_scopes` (`integrations.py:224-226,309-314`) | `rules.Derived` |
| OAuth state | Redis JSON `{uid, app_key, created_at}`, 600 s (`integrations.py:39,494-497`); X: `uid\nverifier\nredirect`, 600 s (`x_connector.py:75-76,155-159`) | the same keys and TTL, so a flow started on one runtime finishes on the other during the ramp. Values stay readable by both |
| PKCE (X) | S256 verifier in the state value | same |
| Calendar catalog cache | process `TTLCache`, 30 s, key = digests of uid, token and selections (`utils/retrieval/google_calendar_catalog_cache.py`) | none: a 30 s per-process cache over a 20 s-bounded read is not worth a second cache; the cost row shows the reads |
| Catalog read deadline | `asyncio.timeout(20)` → 504 (`google_calendar.py:66-69`) | request-context deadline 20 s, the same 504 |
| Integration doc timestamps | read, then `set(merge)` (`database/users.py:3011-3015`), not atomic | `created_at` set only through a create precondition |
| Redirect page | Jinja template, meta refresh 1 s plus JS (`templates/oauth_callback.html:6,69-75`); X inline page 150 ms (`x_connector.py:96-116`) | one `html/template` per flow; byte parity is not a goal, the deep link is |
| Enabled apps | Redis set (`redis_db.get_enabled_apps`) | apps-catalog port |
| Rate policies | `integration:conversations`, `integration:memories` (Python-kept rows), `connectors:synthesize`, `google_calendar:selection` (`google_calendar.py:94,102`), `chat:send_message` reused for mint (`messaging.py:29`), `import:upload` fail-closed (`imports.py:135`) | declared policies with the same names and limits; the shared limiter's outage posture is stated per policy |
| Background work | X first sync `start_background_task` (`x_connector.py:148`); limitless `storage_executor.submit` (`imports.py:112`); transcript coordinator (`imports.py:200-210`) | none inside a request: an enqueue to a named job kind, or Python keeps the route |
| Upload staging | `_temp/` on the instance filesystem (`imports.py:43,91,172`) | object-store prefix `imports/{uid}/{job_id}`; the file name is never part of the path |
| Messaging kill switch | Firestore doc named by `OMI_MESSAGING_KILL_SWITCH_DOC` (`utils/messaging/access.py:32`) | read through the entitlements and access port, never cached |
| App OAuth cookie | `omi_oauth_csrf`, 600 s, Strict (`oauth.py:52,143-150`) | same |
| Plugin transport registry and signer | `OMI_PLUGIN_TRANSPORT_JSON` parsed per call (`utils/plugin_transport.py:171-200`); signer `OMI_PLUGIN_SIGNER_JSON` `{kid, seed}` checked against `OMI_PLUGIN_VERIFY_KEYS`, `lru_cache` (`:38-52`) | a shared signer port loaded once at mount, refusing to start on a mismatch; until it exists row 33 is not mounted in Go (C12) |
| Integration key charset | any path segment; Firestore-invalid ids (`.`, `..`, `__x__`) raise 500 | `^[a-z0-9_-]{1,64}$`, else 404 (D-K1) |

## 4. Crash and race table

| Point | Durable | Who finishes | A retry sees | Concurrent deletion sees |
| --- | --- | --- | --- | --- |
| oauth-url: state written, browser never returns | Redis state | TTL, 600 s | a new state | state names the uid; expires |
| callback delivered twice (refresh, replay) | — | the first `GETDEL` | second: `invalid_state`, no exchange | — |
| callback: state consumed, token POST times out | nothing of ours; Google may have issued a grant | nobody: no credential is held, so it cannot be revoked by us (named gap) | user restarts; a new grant | — |
| callback: exchange ok, process dies before store | none | the provider grant is orphaned at Google or X (same gap) | user restarts | — |
| callback: store ok, page render fails | grant row | the client polls row 1 / 3 | connected | the fenced store was refused, or it committed before the marker and the wipe removes it |
| callback for an owner being deleted | — | — | `server_error` page, nothing stored | refused in the store transaction |
| refresh in two requests at once (Go+Go or Go+Python) | grant row | both: Google does not rotate the refresh token on refresh (documented behaviour, not measured), so both access tokens are valid | the first `UpdateAtVersion` wins; the second fails its `LastUpdateTime` precondition and is dropped (that request still uses its own valid access token) | — |
| refresh while the user disconnects | row deleted | disconnect | Go's `UpdateAtVersion` fails (missing document or precondition) → dropped, never recreated | same |
| refresh while the user reconnects | new `UpdateTime` | the callback | Go's `UpdateAtVersion` fails its `LastUpdateTime` precondition → dropped; the new grant survives | — |
| refresh answers `invalid_grant` | grant row | the request | `UpdateAtVersion(connected=false, reauth_required=true, reauth_reason='invalid_grant', access_token deleted)` at the leased `LastUpdateTime`; a newer grant is never marked dead | — |
| refresh while the account is wiped | — | the wipe | `NotFound` or marker refusal | refused |
| X refresh | Python only (row 42) | Python | Go never refreshes X; Go's X store (row 30) is a create or an `UpdateAtVersion` at the `LastUpdateTime` it read; Python writer conformance is SCA-8351 | — |
| disconnect with D-R1 on: revoke ok, crash before the delete | row | the retry: revoke answers `invalid_token` = revoked; delete | 204 | the wipe deletes the row |
| disconnect with D-R1 on: revoke fails | — | the row is deleted anyway; metric counted; the grant stays valid at the provider until the user revokes it | 204 | — |
| reconnect while a revoke is in flight | Redis revoke lock | the revoke | oauth-url answers 409 `revoke_in_progress` | — |
| calendar selection save: Google account changed between read and save | — | — | 409 (`google_calendar.py:105-106`) | `Update` cannot recreate the user |
| meeting upsert twice concurrently | one meeting | the transaction | update of the same doc | refused |
| link proof minted, response lost | proof row, 10 min (`database/messaging.py:35,97`) | expiry | a new proof; the old one is unusable after 10 min | `delete_account` removes proofs |
| unlink concurrent with an inbound webhook consume | identity `generation` | the transaction (`database/messaging.py:269-304`) | `Link not found` | — |
| transcript upload: quota reserved, job create fails | quota slot | release (`imports.py:162-169`) | slot returned | — |
| transcript upload: staged, enqueue fails | job row, object | abandon then release (`imports.py:209-224`) | job `failed` | owner purge |
| import cancel concurrent with a worker progress write | job row | the cancel transaction; the worker's guarded update (`database/import_jobs.py:28-46,48-62`) | `cancelled` | — |
| app OAuth token: enabled, crash before the install count | enabled set | nobody: one install uncounted (Python same) | already enabled, so no recount | — |
| X callback: tokens stored, crash before the first-sync enqueue | grant row, registry | the periodic `x-connector-sync-job` (`.github/workflows/gcp_x_connector_sync_job.yml`) | connected | the job checks `account_deletion_blocks_user_work` (`utils/x_connector.py:33`) |

### Gaps this draft names and does not close

- A grant that the provider issued and we never stored (a timeout or crash after the exchange) cannot be revoked by us. Python has the same gap. Closing it needs the control-plane attempt record, which encrypts attempt material before the exchange.
- Python's credential writers (chat tools, X sync) are outside this unit. Go's preconditions protect Go's writes; Python's conformance to C6 is SCA-8351.
- Rows 10–13 have no read rate policy in either runtime.

## Departures (each needs `expect_go` from the captain)

| Id | Route rows | Change | Reason |
| --- | --- | --- | --- |
| D-O2 | 26, 30 | see SCA-8351 | redacted, SCA-8351 |
| D-O3 | 29, 30 | see SCA-8351 | redacted, SCA-8351 |
| D-C7 | 17 | see SCA-8351 | redacted, SCA-8351 |
| D-A1 | 10–13, 34 | see SCA-8351 | redacted, SCA-8351 |
| D-I1 | 36 | declared upload policy | redacted, SCA-8351 |
| D-I2 | 9, 37, 38 | foreign job answers 404, not 403 | no existence oracle |
| D-R1 | 27, 31 | provider revoke before delete, flag default off | custody; ordering per `oauth-control-plane.md` |
| D-K1 | 1, 17, 25, 27 | key charset validated, 404 | Python answers 500 |

## Production state not read

Values of `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `X_OAUTH_CLIENT_ID`, `X_OAUTH_CLIENT_SECRET`, `X_OAUTH_REDIRECT_URI` (which callback path X uses), `X_OAUTH_SCOPES`, `BASE_API_URL`, `OMI_MESSAGING_KILL_SWITCH_DOC`, and `OMI_PLUGIN_TRANSPORT_JSON` (which apps are registered, so whether row 33 signs in production); whether the Go runtime's service account can read `OMI_PLUGIN_SIGNER_JSON`. How many integration docs carry plaintext tokens, per key. Whether any non-registry key carries a token (C7 evidence). The live rate-limit table values. None of these was read; each is named where a slice gate depends on it.

## 5. Requests

| File | To |
| --- | --- |
| [`requests/registration.md`](requests/registration.md) | captain: `lanes.tsv` row, write scope, row 44 retirement |
| [`requests/token-custody.md`](requests/token-custody.md) | captain (Python change under path B): custody path A or B |
| [`requests/oauth-egress.md`](requests/oauth-egress.md) | captain / platform: fixed-host provider client |
| [`requests/account-erasure.md`](requests/account-erasure.md) | `gp-28-account-lifecycle` |
| [`requests/entitlements-port.md`](requests/entitlements-port.md) | `gp-27-entitlements` |
| [`requests/app-api-reads.md`](requests/app-api-reads.md) | `gp-16-actionitems`, `gp-17-appscatalog`, `gp-21-conversations-read`, `gp-23-memories` |
| [`requests/import-jobs.md`](requests/import-jobs.md) | `gp-18-scheduledjobs`, `gp-31-staged-tasks` |
| [`requests/notification-intent.md`](requests/notification-intent.md) | `gp-29-user-notifications` |
