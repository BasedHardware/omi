# Task integrations and task-intelligence receipts

DESIGN: Port 6 non-LLM task-intelligence routes and 2 connection-status reads to Go first. Then port 14 OAuth and provider routes behind one token-custody adapter. In that adapter, every Firestore write is `docstore.Fenced`, a token refresh never brings back a deleted connection, and an external create that a client retries with an `Idempotency-Key` is never sent twice. The two LLM routes and every background export worker stay in Python.

Lane `gp-38-tasks-ecosystem`, unit `task-integrations`. Slice 1 is staged in `internal/api/taskintegrations` with Firestore persistence in `internal/adapters/taskintegrationsstore`. Captain wiring for the draft is tracked in `requests/slice-1-staging.md`.

SECURITY-FINDING: count=4 (redacted — see private tracker SCA-8351)

Slice 2 serves no traffic until every SCA-8351 item has a recorded disposition and the Go contract below has been amended to match it. Slice 1 touches no token, no provider and no OAuth state, so the findings do not gate it.

Abbreviations: `ti` = `backend/routers/task_integrations.py`, `tr` = `backend/routers/task_recommendations.py`, `ops` = `backend/utils/task_integrations_ops.py`, `udb` = `backend/database/users.py`, `rdb` = `backend/database/task_recommendations.py`, `rec` = `backend/utils/task_intelligence/recommendations.py`.

## 1. Route inventory and slices (24 routes)

Routes 1–3 declare `apix.EffectPureRead`. Their handlers receive only the `PureRead` port, backed by tenant-relative reads inside `docstore.ReadTenant`. Routes 4–8 declare `apix.EffectMutation`. The read-only server rejects the mixed unit as a whole and accepts the three GETs together. All eight routes remain unmounted. Slice 1 uses neither Redis nor provider APIs.

Routes 9–22 below are design targets only. Treat OAuth URL creation, callbacks and refresh-capable lookups as mutations even on GET. ClickUp lookups currently make outbound reads without refresh. The Python evaluation GET also writes state and must stay out of the read group. There is no task webhook route in this inventory.

### Slice 1: connection-status reads and non-LLM recommendation reads and receipts (8)

| # | Route | Python | Behaviour Go must equal |
| --- | --- | --- | --- |
| 1 | `GET /v1/task-integrations` | `ti:233-244` | Streams `users/{uid}/task_integrations/*` (`udb:2846-2863`) and reads the root doc for `default_task_integration` (`udb:2941-2958`). Projects each dict-valued doc to `{app_key, connected: bool(connected)}` plus the non-secret ids of the chosen destination, null when none is chosen (`TaskIntegrationStatus`, `extra: forbid`). Go queries Firestore with a projection of exactly those fields across all pages, so the provider token fields never reach the process. |
| 2 | `GET /v1/task-integrations/default` | `ti:247-251` | Root doc `default_task_integration`, `null` when the root doc or field is absent. |
| 3 | `GET /v1/task-intelligence/debug/evaluations/{evaluation_id}` | `tr:264-289` | Product gate, then `X-Omi-Debug` false gives 404, then device binding, embedded projection and decisions under one generation (`rec:973-1000`, `rdb:373-460`), a post-read re-check of the generation (`tr:76-79`), and 404 when absent. |
| 4 | `POST /v1/task-intelligence/interventions` | `tr:174-187` | `Idempotency-Key` (1–512) and `X-Account-Generation` are required. Generation mismatch gives 409 (`tr:82-87`); `expires_at` in the past gives 422 (`rec:1013-1014`). A transaction reads control and the doc, then creates or replays on a matching `_request_hash`, else 409 (`rdb:165-211`). |
| 5 | `POST /v1/task-intelligence/feedback` | `tr:190-203` | Dismiss/later write an attention override in the same transaction (`rec:1040-1046`, `rdb:466-578`). After commit, `already_handled`/`not_mine` on a Candidate rejects it, and `already_handled` on a task creates a completion Candidate with key `already-handled:{feedback_id}` and links it (`rec:1060-1109`, `rdb:600-627`). |
| 6 | `POST /v1/task-intelligence/outcomes` | `tr:206-219` | Finds the chain in interventions, then feedback (`rdb:629-639`), outside a transaction. Validates the subject against candidate, task, workstream and artifact docs (`rdb:642-695`), then a transactional create-or-replay (`rdb:698-746`). |
| 7 | `PUT /v1/task-intelligence/context-snapshot` | `tr:222-240` | Device binding required (`tr:104-124`) and a window check (`rec:1137-1145`). A transaction reads control, the receipt and the stored snapshot, rejects stale or conflicting input, and writes the snapshot and receipt (`rdb:749-814`). After commit it deletes up to 50 expired receipts (`rdb:142-145`, `:815`). |
| 8 | `PUT /v1/task-intelligence/open-loop-snapshot` | `tr:243-261` | As route 7, plus `owner == uid` and an **open** workstream read (`rec:1178-1189`, `rdb:857-924`). |

`_rollout` is constant-true apart from the generation read (`backend/utils/task_intelligence/chat_first_eligibility.py:15-39`, `backend/database/task_intelligence_control.py:27-34`). In Go the product gate is the control-doc read inside the same `ReadTenant`/`Fenced` transaction. Any other gate source is a departure and gets a case.

Slice 1 is split for landing. 1a is routes 1–3 (read only). 1b is routes 4, 6 and 7, which write only this unit's collections. 1c is routes 5 and 8, which wait on the peer ports in §5.

### Slice 2: OAuth connect, callback, disconnect, provider lookups and task export (14)

| # | Route | Python | Behaviour Go must equal |
| --- | --- | --- | --- |
| 9 | `PUT /v1/task-integrations/default` | `ti:254-258` | `set({default_task_integration: app_key}, merge)` on the root doc (`udb:2961-2970`). Accepts any string. Decides the auto-sync target (`backend/utils/task_sync.py:117,240`). |
| 10 | `PUT /v1/task-integrations/{app_key}` | `ti:261-274` | `model_dump(exclude_none)`. A clearable selection field explicitly sent as `null` becomes `DELETE_FIELD` (`ti:159-172,268-270`). Stamps `updated_at`, and `created_at` when the doc is absent (`udb:2886-2903`). `app_key` is free-form; the client uses it for `apple_reminders` (`backend/utils/task_sync.py:129-133`). |
| 11 | `DELETE /v1/task-integrations/{app_key}` | `ti:277-288` | 404 when absent. Otherwise deletes the doc and clears the default if it matched (`udb:2906-2938`). The router's second default check (`ti:285-288`) is always a no-op after `udb` cleared the field. Go drops the read (§Subtract). 204. |
| 12 | `GET /v1/task-integrations/{app_key}/oauth-url` | `ti:302-372` | 500 without `BASE_API_URL`. `SETEX oauth_state:{token_urlsafe(32)}` holds `{"uid","app_key","created_at"}` JSON for 600 s (`ti:316-321`), and this happens before the per-provider client-id check. Provider URL shapes are at `ti:323-367`; unknown `app_key` gives 400 (`ti:369-370`). |
| 13 | `POST /v1/task-integrations/{app_key}/tasks` | `ti:391-437` | 404 when not connected and 401 without a token. Bad `due_date` gives 400. `create_task_internal` (`ops:234-429`) runs; `token_refresh_failed`/`no_access_token` give 401, and every other failure is **200 `{success:false}`**. No idempotency key and no persisted link. |
| 14 | `GET /v1/task-integrations/asana/workspaces` | `ti:445-483` | Read, `ensure_valid_oauth_token`, one GET with refresh-and-retry on 401 (`ops:192-224`). |
| 15 | `GET /v1/task-integrations/asana/projects/{workspace_gid}` | `ti:486-538` | Paged loop, 100 per page, with no page cap. A repeated, empty or non-string offset gives 502 (`ti:517-533`). |
| 16 | `GET /v1/task-integrations/clickup/teams` | `ti:541-577` | One GET, raw token in `Authorization`. |
| 17 | `GET /v1/task-integrations/clickup/spaces/{team_id}` | `ti:580-618` | As 16. The path segment is interpolated (`ti:601`). |
| 18 | `GET /v1/task-integrations/clickup/lists/{space_id}` | `ti:621-659` | As 16 (`ti:642`). |
| 19 | `GET /v2/integrations/todoist/callback` | `ti:783-810` | Unauthenticated. Config check, then `handle_oauth_callback` (`ti:680-780`). |
| 20 | `GET /v2/integrations/asana/callback` | `ti:813-863` | Also stores `user_gid` from `users/me` (`ti:835-849`). |
| 21 | `GET /v2/integrations/google-tasks/callback` | `ti:866-920` | Also stores the first list as `default_list_id`/`_title` (`ti:888-906`). |
| 22 | `GET /v2/integrations/clickup/callback` | `ti:923-950` | Token request as query params (`ti:940-948`). |

Shared callback contract (`ti:680-780`):
- A missing code or state gives the `missing_code` page.
- `GETDEL` state (`ti:107`); a missing state or `app_key` mismatch gives `invalid_state`.
- Token exchange, then `refresh_token`/`expires_at` only for `google_tasks`/`asana` (`ti:745-751`).
- The extra-data fetch is best effort.
- `set_task_integration` merge.
- Every outcome after state validation renders the **success** template carrying an `omi://{app_key}/callback?...` deep link. Error deep links are `no_access_token`, `storage_failed`, `token_exchange_failed` and `server_error`. `requires_setup=true` is added for asana and clickup.

### Python-kept and subtracted (2 routes plus workers)

| Item | Python | Why it stays in Python or is dropped |
| --- | --- | --- |
| `GET /v1/what-matters-now` | `tr:127-148` | It calls `recommendations.evaluate`, which runs the LLM judgment inline (`rec:843`) under `require_generated_compute`. It also writes a dev smoke fixture (`tr:134`). |
| `POST /v1/what-matters-now/evaluate` | `tr:151-171` | Same LLM path. |
| Auto-sync on action-item create | `backend/utils/task_sync.py:78-212` | The background export. Its consumer side is gp-16's `task_sync` effect (§5). It stays Python until Slice 2's `ExternalTaskCreator` exists. |
| Candidate integration outbox, drain, sweeper | `backend/utils/task_intelligence/candidate_service.py:217-372`, `candidate_integration_sweeper.py`, `backend/database/candidate_integration_outbox.py` | Background drain workers. gp-31 keeps `POST /v1/candidates/integrations/drain` in Python. |
| `shutdown_http_client` | `ti:953-956` | Not a route. Go's client lifetime belongs to `cmd`. |
| Legacy `str(dict)` state parse | `ti:116-120` | Keys written before the JSON migration expired 600 s after they were written. Go parses JSON only, and a non-JSON value is `invalid_state`. |
| Router's post-delete default re-read | `ti:285-288` | Dead after `udb:2935-2936`. |

Totals: Slice 1 = 8 (2 `ti` + 6 `tr`), Slice 2 = 14 (`ti`), Python-kept = 2 (`tr`). Total 24.

Route policy: the 8 `tr` routes have reviewed manifest entries (`backend/route_policy_manifest.yaml`, `firebase_id_token`, `byok: not_applicable`). All 16 `ti` routes are on `route_policy_legacy_missing_routes.txt`, so their policy is **first stated in Go**: `AuthFirebaseUser` for 1–2 and 9–18, `AuthNone` (public, HTML) for 19–22, data domain `task_integrations`.

Route precedence: the four static callback paths share a prefix with `GET /v2/integrations/{app_key}/callback` (`backend/routers/integrations.py:657`). Python resolves the overlap by mount order (`backend/app_roles.py:215-216`). The Go mux prefers static segments, which gives the same answer. The gateway must route all five paths to one runtime per cutover step (request `integration.md`).

## 2. External token custody, OAuth state, idempotent export, wipe coverage

### Custody

- **Where.** `users/{uid}/task_integrations/{app_key}` holds `access_token`, `refresh_token`, `expires_at` (ISO **string**), `connected`, the selection fields, `created_at` and `updated_at`. `default_task_integration` sits on `users/{uid}`. Go reads and writes these exact shapes, because Python is a live reader and writer of the same docs throughout the mixed-version period.
- **Encryption.** Python stores the token fields as written, with no field-level encryption (`udb:2886-2903` and `ops:110-119` call no crypt helper). Go writes the same bytes. Encrypting at rest would need a key ref (the existing `crypt.Codec` secret is a candidate), a dual-read in Python first and a backfill. Those are migration and access decisions, not this lane's call (request `token-at-rest.md`). No new secret is introduced. The OAuth client ids and secrets are the existing env refs `{TODOIST,ASANA,GOOGLE_TASKS,CLICKUP}_CLIENT_{ID,SECRET}` and `BASE_API_URL`, as `cmd/apid/mount_authsession.go:22` already reads them.
- **Logging.** No log line, error string, metric label or trace attribute carries a token, a refresh token, an auth code, a client secret, or a provider URL whose query holds one. The adapter keeps provider error bodies out of logs. Status codes and a closed reason set are logged instead. A test asserts this with a canary-valued fake provider.
- **Refresh.** Only `google_tasks` and `asana` refresh (`ops:164-166`). The trigger is 5 min before `expires_at`, an unparseable `expires_at`, or a 401 on a request (`ops:175-188`, `:209-218`). `invalid_grant`/`invalid_refresh_token` on a 400 sets `connected: false` (`ops:126-148`). Go changes three things, and each has a case:
  1. The refresh result is written with `Update` plus an exists precondition inside `Fenced`. It never uses `Set(merge)`, so a refresh racing a disconnect or an account wipe cannot bring the doc back.
  2. The write happens only if the stored `refresh_token` still equals the one Go sent. If it does not, Go adopts the stored token and retries once. A concurrent refresh by the other runtime is therefore never overwritten with an older token.
  3. On `invalid_grant`, Go re-reads the doc and sets `connected: false` only if the stored `refresh_token` is still the one that failed. A rotation by Python therefore does not disconnect a healthy integration.

### OAuth state

Go keeps the Redis key, TTL and JSON value exactly (`oauth_state:{token}`, 600 s, `{"uid","app_key","created_at"}`). That lets a flow started on one runtime finish on the other. Consumption is `redisx.GetDel` (`internal/platform/redisx/cmd_keys.go:50`), the same single-winner rule as `ti:103-107`. The state token is 32 bytes from `crypto/rand`, encoded base64url without padding, which matches `secrets.token_urlsafe(32)`. Every Firestore write a callback makes, including the unauthenticated ones, runs under the same `Fence` port and `docstore.Fenced` marker check as an authenticated route, keyed by the state's `uid`.

### Idempotent external task creation

Python has three create paths and dedupes two of them:

| Path | Dedupe in Python | Go |
| --- | --- | --- |
| Route 13 (client-driven) | none; a client retry after a 5xx or timeout (`app/lib/backend/http/shared.dart:644-645,692`, default 1 retry including server errors) can create a second provider task | Slice 2 adds an **optional** `Idempotency-Key` receipt (below). Without the header, Go equals Python. |
| Auto-sync on action-item create | re-reads `exported` before the POST and writes the marker after (`task_sync.py:157-205`) | Python-kept. gp-16 consumes the Slice 2 port (§5). |
| Candidate outbox | lease claim, `in_doubt` never resent (`candidate_service.py:217-339`, `candidate_integration_outbox.py:156-320`) | Python-kept. |

Route 13 receipt, used only when `Idempotency-Key` is present:
1. Inside `Fenced`, read `users/{uid}/task_integration_exports/{sha256(app_key + "\x1f" + key)[:32]}`.
   - If it is absent, write `{state: sending, request_hash, app_key, created_at}`.
   - If it is present with a different `request_hash`, return 409.
   - If it is `accepted`, replay the stored `{success, external_task_id}`.
   - If it is `sending` or `in_doubt`, return 409 `export_in_doubt` and never resend.
   - If it is `not_sent` or `definite_error`, go back to `sending`.
2. Make the provider POST, with outcome classes exactly as `task_sync.py:34-46`: `accepted`, `definite_error` (4xx), `in_doubt` (5xx, timeout, reset after send), and `not_sent`.
3. Inside `Fenced`, `Update` the receipt to the outcome, storing `external_task_id` on accept.

The collection is new. Deletion already covers it because `backend/database/user_data_deletion.py:149-160` enumerates `users/{uid}` subcollections at run time. The client must send the header for this to help (request `app-idempotency-key.md`). Provider-native idempotency headers are not relied on.

### Account deletion and the G1–G3 fences

| Surface | Wiped by | Go |
| --- | --- | --- |
| `users/{uid}/task_integrations/*`, the 9 recommendation collections (`rdb:35-46`), `task_intelligence_control/state`, the new `task_integration_exports/*` | `user_data_deletion.py:149-160` (live subcollection enumeration) | Every write is `docstore.Fenced` (`internal/platform/docstore/docstore.go:233-243`). `Blocks` refuses every marker status except `cancelled`/`billing_failed` (`internal/platform/docstore/fence.go:20-34`), so a write that lands after the wipe finishes is refused, not just one during it. Reads are `ReadTenant`. |
| `users/{uid}.default_task_integration` | root delete (`user_data_deletion.py:176-188`) | Route 9 writes through `Fenced`. |
| Redis `oauth_state:*` | not wiped; expires in ≤600 s | A callback whose `uid` is fenced renders `server_error`, writes nothing, and does not exchange the code. Go checks the fence **before** the token exchange, so no provider grant is minted for a deleted account. |
| Provider-side grants | never revoked (no revoke call in `ops` or `ti`) | Parity. Revocation on disconnect or deletion is a product decision (request `token-at-rest.md`). |

G1 (cutover), G2 (directory plane) and G3 (BYOK) are the shell's `Fence` port (`backend-go/docs/ports/README.md`, "Before any user route serves"). They apply to routes 1–18 through `AuthFirebaseUser`. Routes 19–22 have no bearer, so the handler invokes G1 and G2 explicitly against the state `uid` before step 3 of the callback. G3 does not apply because no LLM key is involved. Neither slice serves until the integration branch ports G1–G3 or proves them off in production.

## 3. Reads, writes, cost, external calls, implicit state

Firestore counts exclude the shell's fence and marker reads (1 marker read per `Fenced`/`ReadTenant`) and retries.

| # | Firestore reads | Firestore writes | Redis | Provider calls | Notes |
| --- | --- | --- | --- | --- | --- |
| 1 | All integration docs, including disconnected ones, + 1 root | 0 | 0 | 0 | The query masks every provider document to `connected` and the destination ids. The root read supplies the default. |
| 2 | 1 | 0 | 0 | 0 | |
| 3 | 2 control reads + 1 decision document | 0 | 0 | 0 | |
| 4 | 2 (control, doc) | 0–1 | 0 | 0 | |
| 5 | 2–4 (control, intervention, doc, override) | 1–2 | 0 | 0 | Plus the gp-31 Candidate port: 1 read + 0–1 write, or 1 create + 1 link. |
| 6 | 2 chain queries (limit 1) + ≤4 subject docs + 2 (control, doc) | 0–1 | 0 | 0 | Direct subject matches need no peer read. The chain and any links are checked in the receipt transaction. |
| 7 | 3 (control, receipt, snapshot) + cleanup query ≤50 | 0–2 + ≤50 deletes | 0 | 0 | |
| 8 | 7's reads + 1 workstream | as 7 | 0 | 0 | The staging adapter validates the owned document with gp-26’s Workstream model. |
| 9 | 0 | 1 | 0 | 0 | |
| 10 | 1 (exists) | 1 | 0 | 0 | |
| 11 | 2 (doc, root) | 1–2 | 0 | 0 | Python reads 3. Go drops the dead re-read. |
| 12 | 0 | 0 | 1 SETEX | 0 | |
| 13 | 1 doc + 0–1 tz (`ops:227-231`) + receipt 1 | 0–2 (refresh, 401-disconnect) + receipt 2 | 0 | 1–3 (refresh, POST, resend) | 10 s timeout per provider call (`ops:37`). |
| 14, 16–18 | 1 | 0–1 (refresh/disconnect) | 0 | 1–3 | |
| 15 | 1 | 0–1 | 0 | ≤ pages + 2 | Python has no page cap. Go caps at 100 pages (10,000 projects) and returns 502 past the cap. This is a departure that needs a captain ruling. |
| 19–22 | 1 (exists) | 1 | 1 GETDEL | 1 token + 0–1 extra-data | |

Implicit state (what an absent or odd value means):

| State | Meaning, held by Go exactly |
| --- | --- |
| `connected` absent | `GET` list says `false` (`ti:238`). Route 13 treats it as not connected (404, `ti:399`). `create_task_internal` treats absent as "not refused" (`ops:257-261`). |
| `expires_at` absent on google/asana | Route 13 always refreshes `google_tasks` (`ops:249-256`). Asana, and every lookup route, refreshes only if a `refresh_token` exists (`ops:168-171`). |
| `expires_at` unparseable | Refresh. With no refresh token: `connected: false` (`ops:181-188`). |
| Non-dict integration doc | Skipped by the list (`ti:240`). |
| `default_task_integration` = `''` or absent | No default. Auto-sync does nothing (`task_sync.py:117-119`). |
| `default_task_integration` names an app with no doc | `GET` returns it anyway. Auto-sync reports `integration_not_found`. |
| Control doc absent | Generation 0 (`rdb:89-99`). |
| `_request_hash` | `sha256(json.dumps(model_dump(mode='json'), sort_keys=True, separators=(',',':'), default=str))` (`rdb:137-139`). Go must reproduce it byte for byte, including `ensure_ascii` `\uXXXX` escapes and Python float `repr`, because a retry may land on the other runtime. Golden vectors are generated from Python and checked in with the adapter tests. |
| `_stable_id` | `prefix + "_" + sha256("\x1f".join(str(p)))[:32]` (`rdb:132-134`). `str(True)` is `True`, and `str(int)` has no padding. |
| `Idempotency-Key` absent on 4–6 | 422 (the header is required, `tr:34`). Also 422 on 7–8. The Python store's fallback applies only to direct calls that bypass the REST header requirement. |

The callback page is `backend/templates/oauth_callback.html` (Jinja autoescape). Go renders the same template text with a markupsafe-equivalent escaper in all three `redirect_url` positions, which keeps byte parity. Inside `<script>`, that escaping turns `&` into `&amp;` in the JS-navigated deep link (`oauth_callback.html:74`, `ti:769`). Go reproduces it, and the question goes to the Python owner (request `integration.md`).

## Crash and race table

| Event | Python today | Go requirement |
| --- | --- | --- |
| Crash or timeout **after the provider accepts a create, before any local record** (route 13) | No local record exists. A client retry creates a duplicate. | With a key, the receipt stays `sending`, the retry gets 409 `export_in_doubt`, and nothing is resent. Without a key, behaviour is the same as Python and the case is recorded as such. |
| Provider 5xx or reset after the POST was sent | `in_doubt` (`ops:424-429`); the route returns 200 `{success:false}` | Same response. The receipt becomes `in_doubt` and is never resent automatically. |
| Asana/Google 401 → refresh → resend fails | Raises, so the caller sees "possibly accepted" (`ops:200-218`, `raise_resend_errors`) | Same. A resend failure is `in_doubt`, never `not_sent`. |
| Auto-sync: create accepted, `exported` marker write fails | `in_doubt` plus the provider id (`task_sync.py:191-205`) | Python-kept. The gp-16 effect must keep this rule (§5). |
| Crash after the token exchange, before the Firestore write | Code consumed and the grant is orphaned at the provider. The user reconnects. | Same. The fence check runs before the exchange, so deletion never mints a grant. |
| Two callbacks with the same state | `GETDEL`, one winner (`ti:103-107`) | Same primitive. |
| Two callbacks with different states for the same uid and app | Last `set(merge)` wins | Same. Each write is `Fenced` with `Set(merge)`. Callbacks and route 10 are the only paths that may create the doc. |
| Refresh racing `DELETE` (disconnect) | — | The refresh uses `Update` with an exists precondition. A refresh that finds the doc gone discards its tokens. |
| Python and Go refresh the same integration concurrently | — | CAS on the stored `refresh_token` (§2). The loser adopts the winner's tokens. |
| `invalid_grant` because the other runtime already rotated | — | Re-read before disconnecting (§2). |
| Account deletion during or after a callback | — | Fence before the exchange, and `Fenced` on the write. Either one refuses. |
| Account deletion during a route 13 export | — | The receipt write is `Fenced`. If the step-1 write is refused, no POST is sent. If only the step-3 write is refused, the provider task exists and the receipt is gone with the account, which is acceptable because the account is being erased. |
| Generation bump during 3–8 | 409 (mutations) or 404 (reads), `tr:76-101` | The control doc is read inside the same transaction. A transaction retry re-reads it. |
| Feedback committed, crash before the Candidate side effect | The retry returns the stored record (`newly_recorded=False`) and **re-runs** the side effect, which is idempotent through `already-handled:{feedback_id}` (`rec:1060-1109`) | Same order. The side effect runs on replay too. |
| Snapshot committed, crash before the receipt cleanup | Expired receipts linger until the next ingest | Same. Cleanup is best-effort after commit. |
| Mixed version: Go-issued state, Python callback (or the reverse) | — | Same key, TTL and JSON, so it works both ways. |

## 5. Consumer-side boundaries (no peer `internal/api` imports)

| Peer | What this unit needs or offers | Port, wired in `cmd/apid` |
| --- | --- | --- |
| gp-16 action-items | Offers `ExternalTaskCreator.Create(ctx, live, uid, item) (Outcome, externalID)`, built on the Slice 2 adapter, with the `exported` re-read and `in_doubt` rule of `task_sync.py:157-205`. | `requests/action-items-task-sync.md` |
| gp-31 staged-tasks | Needs a Candidate writer (`resolve_candidate_without_mutation`, `create_candidate` with a key) for route 5, and a Candidate point read for route 6. | `requests/staged-tasks-candidate-port.md` |
| gp-26 workstreams | Needs an open-workstream read (route 8) and an `artifact_refs` point read (route 6). | `requests/workstreams-read-port.md` |
| Device binding (pilot / user-notifications) | Needs `X-App-Platform`/`X-Device-Id-Hash` resolution equal to `resolve_client_device_from_request`, including the legacy bare-hash acceptance (`tr:104-124`). | `requests/integration.md` |

Reads of `action_items` docs for route 6 go through the gp-16 read port and never through a raw path in this adapter.

## Estimate

Slice 1: 10 h (1a 3 h, 1b 4 h, 1c 3 h once the peer ports exist). Slice 2: 18 h (custody adapter and refresh CAS 6 h, callbacks and template 4 h, route 13 with receipt 4 h, lookups 2 h, provider-fake parity corpus 2 h), starting after SCA-8351 dispositions.
