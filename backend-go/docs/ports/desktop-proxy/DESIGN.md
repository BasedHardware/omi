DESIGN: The 16 desktop backend-for-frontend routes move into one apid family, `internal/api/desktop`. Every company-paid model call leaves that family only through `gatewayd`'s service contract, and every quota question and token charge for one turn commits in a single fenced transaction inside the request that caused it.

Lane `gp-43-desktop-proxy`, unit `desktop-proxy`. Wave 4. Python read at `origin/main` `eac3c43b5b1de4b8f2b3f047804f960d047016b7` on 2026-12-11. Go read at `origin/go-port/integration` `86d97bfbbd99c5d43514f67e66ce273cb5971fe8`. Unless a citation names a directory it is relative to `backend/` at that Python commit.

Status: **design only.** This lane adds no Go, no cases and no mount. It made no production reads, so every production value below is marked unread.

Revision 2 (2026-12-11), after the Opus design review:

- Public wording is narrowed to contract statements (status, body, durability); review detail lives in SCA-8351.
- Metering invariant 1 uses a server-derived metering idempotency key.
- #14 billing rule: Go applies quota and rate limits whenever Omi pays for the upstream call, including the thinking-escalation lane.
- Go returns a sanitized generic body for upstream transport errors (D-7).
- The P-1 custody exception is stated in the custody table.
- Route #11's input bounds and its gateway lane are listed; the owners of the other routers in `desktop_backend.py` are named.

SECURITY-FINDING: count=9 (redacted — see private tracker SCA-8351)

## Scope and where Python serves it

There are seven routers. Python mounts each one in two deployables:

- **`desktop-backend` Cloud Run** (`desktop_backend.py:155-170`) is its own release train (`.github/workflows/desktop_backend_auto_dev.yml`). It runs `BYOKMiddleware` and `DesktopProxyDeadlineMiddleware`, which sets a 90 s route-entry budget (`utils/llm/desktop_proxy_lifetime.py:14,315-334`). `desktop_prompts` is **not** mounted there. `desktop_backend.py` also mounts routers this unit does not port (`:156-169`): `auth` (gp-15 `authsession`); `omi_flags`, `retired_app_client_contracts` and `metrics` (gp-12 `edge`); `desktop_screen_crisp` (gp-42); `desktop_tts_updates` (gp-45); and `desktop_deprecated` and `retired_desktop_proactivity`, which belong to their own units or stay frozen on Python until a unit claims them.
- **`main:app`** mounts all seven through `app_roles.py`: `desktop_prompts` at `:236`, the other six at `:297-303`. `desktop_realtime` is mounted for the `api` and `realtime` roles. Route order matters in this app because the earlier `other` router (`:242`) also serves health. Which `/health` answers on `main:app` is outside this unit's parity scope (see Open questions).

Reviewed route-policy manifest entries in `route_policy_manifest.yaml` must be added for 13 of the routes before Go serves them (their current entries are `:671-692`). The exceptions are `/v2/desktop/prompts` (`:991`), `/v1/screen-task/gate` (`:4150`) and `/v1/screen-task/admission` (`:4166`), which are reviewed. This document states the Go `Policy` of the other 13 routes for the first time.

## Route inventory (16)

Auth abbreviations:

- **uid**: `get_current_user_uid` (`utils/other/endpoints.py:312-409`). It runs verify-token (Firebase ID token or the `ADMIN_KEY` uid-prefix form, `:157-215`), then the deletion fence (`:121`), then G1 cutover (`:246`), then G2 plane resolution (`:57`), then device and platform telemetry writes, then G3 BYOK validation (`:398`), then locked-content recovery and rollout cohorts. In Go this is `AuthFirebaseUser` plus `AuthAdminKeyUID` with `GateEnforced`.
- **none**: no credentials. In Go this is `AuthNone` with `GateNone`.

| # | Method and path | Python | Auth | Money, quota and entitlement gates | Stream | Slice |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `GET /` | `routers/desktop_core.py:76` | none | — | no | 1 |
| 2 | `GET /health` | `desktop_core.py:77` | none | — | no | 1 |
| 3 | `GET /ready` | `desktop_core.py:82` | none | Redis `PING` when `REDIS_DB_HOST` is set | no | 1 |
| 4 | `GET /v1/config/api-keys` | `desktop_core.py:95` | uid | — (returns client-facing keys from the environment; see Secret custody) | no | 1 |
| 5 | `GET /.well-known/apple-developer-domain-association.txt` | `desktop_core.py:107` | none | — (`text/plain`, empty body) | no | 1 |
| 6 | `GET /v2/desktop/prompts` | `routers/desktop_prompts.py:80` | uid (manifest: `firebase_id_token`, `admin_key_uid_prefix`) | — (one query of at most 50 documents, which may be served from the serving-config cache) | no | 1 |
| 7 | `GET /v1/screen-task/admission` | `routers/desktop_task_gate.py:99` | uid | ops stop `SCREEN_TASK_STOP` and the macOS build floor; no provider work | no | 1 |
| 8 | `POST /v2/agent/provision` | `routers/desktop_agent_vm.py:36` | **none, deliberately** | tombstone `410`, which must never be `401` | no | 1 |
| 9 | `POST /v2/agent/vm/stop-self` | `desktop_agent_vm.py:41` | none, deliberately | tombstone `410` | no | 1 |
| 10 | `GET /v2/agent/status` | `desktop_agent_vm.py:46` | none, deliberately | `200` with the literal body `null` | no | 1 |
| 11 | `POST /v1/screen-task/gate` | `desktop_task_gate.py:38` | uid | ops stop, build floor, Redis budgets `screen_task:gate` and `screen_task:gate_daily` (fail closed, `:54-66`), then `authorize_managed_compute(uid,'screen_frame_judge','omi')` (`:67-74`), then **one company-paid LLM call** (`decide_screen_task`, `:81`) | no | 2 |
| 12 | `POST /v1/proxy/gemini/{path:path}` | `routers/desktop_proxy.py:1456` | uid | screen-task proxy admission (`:1460`), managed plan gate (`:1406-1453`), reservation refusal (`:1173-1181`), Redis burst limit 30/60 s and daily limit 1500/86 400 s (`:546-575`, BYOK exempt). Company-paid traffic goes through the gateway (`:1182-1191`). BYOK goes direct to AI Studio | when the action is `streamGenerateContent` | 2 |
| 13 | `POST /v1/proxy/gemini-stream/{path:path}` | `desktop_proxy.py:1465` | uid | the plan gate and the shared `_proxy` path (`:1465-1468`) | SSE | 2 |
| 14 | `POST /v2/chat/completions` | `routers/desktop_chat.py:1969` | uid. Body at most 16 MiB (`_BoundedChatRoute`, `:213-244`). Contract header `X-Omi-Chat-Contract-Version` must be `1` or absent, otherwise `426` | chat quota (`enforce_desktop_chat_quota`, `:1855`), Redis `desktop_chat` limit of 120/60 s (`:1659-1674`), web-search setting read (`:1677`), quota question writer (`:1552`), usage record (`:1212`). Managed lanes go through the gateway; BYOK and kill-switch traffic goes to direct Anthropic | when `stream` is true | 2 |
| 15 | `POST /v2/realtime/session` | `routers/desktop_realtime.py:148` | uid | chat quota with `byok_exempt=False` (`:152`), then generated-compute admission `desktop_chat_realtime` with `allow_byok=False` (`:153-154`), then **mints a company provider credential** from OpenAI client secrets or Gemini auth tokens (`:155-199`) | no | 2 |
| 16 | `POST /v2/realtime/usage` | `desktop_realtime.py:280` | uid | chat quota with `byok_exempt=False` (`:282`), then a token charge from the usage report, priced on the server's rate card (`:263-277`) and written through the quota-question writer (`:206-260`) | no (`204`) | 2 |

**Slice 1** has ten routes, all pure reads, config or admission checks. None of them spends company money or writes customer data. Of these, #4, #6 and #7 have a tenant principal. They still wait on **G1–G3** (`docs/ports/README.md`) before taking traffic. #1–#3, #5 and #8–#10 have no tenant and can serve once the apix shell serves.

**Slice 2** has six routes, the money routes. #11 is a gate *check* in name, but it buys one LLM call per frame, so it belongs here. Slice 2 takes no traffic until all four of the following hold:

1. **gp-11 `gatewayd` serves** the surfaces in `requests/gateway-desktop-surfaces.md`.
2. G1–G3 are ported or shown off.
3. The entitlements and quota ports in `requests/entitlements-quota-port.md` are on the integration branch.
4. An **Opus design review** of this document has passed, with the private findings in SCA-8351 dispositioned.

### Wire contracts that clients pin

- **Agent VM tombstones** (`desktop_agent_vm.py:10-25`). Body `{"detail":"The cloud Agent VM has been retired and can no longer be provisioned."}`. These routes never authenticate, because released desktop clients sign the user out on a `401` (`signOutOn401`). `status` returns a literal `null` body, never `{"status":"provisioning"}`, because released clients poll that shape for about 6 minutes.
- **Health** (`desktop_core.py:18-42`). The body is `status`, `service="omi-desktop-backend"`, `version="0.1.0"`, `chat_contract_version="1"` and `runtime_implementation="python"`. Five optional release fields come from `OMI_DESKTOP_*`. `backend_release_sha` falls back to `OMI_BACKEND_RELEASE_SHA` and is otherwise `null`. Go must decide `runtime_implementation` (D-5).
- **Ready** (`desktop_core.py:45-92`). The body is `200 {"status":"ready",…}`, or `503` with a `failure_class` from the closed set `not_configured | command_data | transport | auth_config`.
- **Proxy errors** (`desktop_proxy.py:607-657`). The body is `{"error":code,"message","request_id","retryable"}` with the headers `X-Request-Id`, `X-Omi-Request-Id`, `X-Omi-Provider` and, on errors, `X-Omi-Error-Class`, `X-Omi-Failure-Phase`, `X-Omi-Retryable`, `X-Omi-Upstream-Status` and `Retry-After`. A client disconnect is answered **`499`** (`:1305-1314`). A mid-stream failure is a final SSE `data:` event `{"error","phase","request_id","retryable":false}` (`:746-748`). Rate limits are `429` with `Retry-After` and `X-Omi-Retryable` (`:135-148`).
- **Chat errors**. A gateway failure mid-stream is the SSE frame `{"error":{"message":"Upstream provider error","type":"server_error","code":502}}` followed by `[DONE]` (`desktop_chat.py:1593-1650`). A non-stream failure is `502 {"detail":"Upstream provider error"}`.
- **Realtime errors** (`desktop_realtime.py:56-102`). The body is `{"error","reason","backend_route","retryable"[,"provider","code","upstream_status_code"]}`. `reason` takes one of these values: `provider_not_configured`, `provider_mint_transport_error`, `provider_quota_exceeded`, `provider_auth_failed`, `provider_mint_unavailable`, `provider_mint_rejected` or `bad_provider`.
- **Screen-task errors**. Every refusal is `{"detail":{"error":…}}` with `X-Omi-Retryable: false`. The status codes are `409` for stop or build floor, `429`/`503` for budgets and `402`/`503` for the plan gate (`desktop_task_gate.py:44-74`).

## Hosting boundary: apid versus gatewayd

| Concern | `apid` (`internal/api/desktop`) | `gatewayd` (`internal/api/gateway`, gp-11) |
| --- | --- | --- |
| Who calls | the desktop app, with a Firebase user token | internal services, with a service token and an asserted uid |
| Authentication, G1–G3 and deletion gate | yes: apix `AuthFirebaseUser`/`AuthAdminKeyUID`, `GateEnforced` | no: it trusts the asserted uid and fences its own writes |
| Plan, quota and entitlement decisions | yes: through the ports in `requests/entitlements-quota-port.md` | no |
| Rate limits per user | yes: `apix.RateLimit` (`SubjectUID`) and the unit's own limiter port | no |
| Gemini wire ⇄ OpenAI-compatible translation | yes: pure `rules` (port of `utils/llm/desktop_gemini_gateway.py:94-470`) | no; it sees OpenAI-compatible bodies only |
| Company provider keys (OpenAI, Anthropic, Vertex, AI Studio) | **no**, except the realtime mint in Slice 2a (see below) | yes, and only here |
| Paid-attempt ledger (`llm_gateway_attempts`, user-day rollup) | no | yes |
| Per-user usage and quota ledger (`users/{uid}/llm_usage`, `chat_quota_events`) | yes | no (except notes v2, which belongs to gp-11) |
| BYOK provider egress (the user's own key) | **Slice 2b**: through `gatewayd` with forwarded BYOK headers (chosen, D-6) | forwards BYOK keys and never falls back to company keys (`docs/ports/gateway/DESIGN.md` "Credentials") |

Why this split was chosen:

- `gatewayd` must never accept an end-user token. If both auth classes shared one listener, the trust boundary would rest on per-route configuration.
- Quota and plan decisions must run behind the same fences (G1–G3, the deletion gate) as every other tenant route.
- Company keys stay in one process with one egress allowlist.

**Rejected alternative: host the desktop routes inside `gatewayd`.** This would remove one network hop, about 1–3 ms in-cluster, but `gatewayd` would then need Firebase auth, the account fences, BYOK enrolment validation and the entitlement ports. Python already pays this hop (`utils/llm/desktop_gemini_gateway.py:472-488`), so keeping it costs no regression.

**Deployment shape.** Python runs a separate `desktop-backend` service. Go mounts the family in `apid` behind a role set: `api` mounts all 16 routes and `realtime` mounts #15 and #16, which mirrors `app_roles.py:303`. Whether a dedicated `desktop` deployment of `apid` replaces the Cloud Run service is a release-owner decision, listed in Open questions. No Dockerfile, chart or workflow is added by this lane.

## Money, metering and quota

### Who pays, per route

| Route | Company pays | User pays (BYOK) | Payer decided by |
| --- | --- | --- | --- |
| #11 screen-task gate | one LLM decision per frame | never | always `omi` (`desktop_task_gate.py:67`) |
| #12, #13 Gemini proxy | text and embeddings through gateway lanes | Gemini models with an enrolled and validated Gemini key, except the explicit Luna alias, which is always Omi-paid (`desktop_proxy.py:1140`, `desktop_gemini_gateway.py:790-804`) | the validated request BYOK context |
| #14 chat | managed gateway lanes, direct Anthropic when the gateway mode is off, and the thinking-escalation lane (`omi-luna-think`, `desktop_chat.py:285,307-312`), which is Omi-paid whether or not the user has an enrolled Anthropic key (`:1815-1818`) | direct Anthropic with an enrolled Anthropic key, only for a call that key pays for (`desktop_chat.py:1810-1820`) | the gateway mode switch, the alias and the validated BYOK context |
| #15, #16 realtime | always: the minted credential is Omi's | never (`byok_exempt=False`) | fixed |

**Billing rule.** Go applies quota and rate-limit enforcement to every call Omi pays for. The BYOK exemption applies only when the user's own key pays for that upstream call; the presence of an enrolled key does not exempt an Omi-paid call.

### Metering invariants Go must hold

1. **One quota question per accepted turn, recorded exactly once.** It is recorded only after the upstream accepted the turn: after the first gateway byte, or after the Anthropic stream opened (`desktop_chat.py:1599`, `:1883`). No question is recorded for a refused or failed call. The writer is `database/llm_usage.py:335-388`, an event document plus a usage increment in one transaction. Go ports the writer as one adapter keyed by a **server-derived metering idempotency key**. Coordinating that key across both runtimes during a ramp is tracked in SCA-8351.
2. **The turn's token usage and its quota question commit in one transaction.** Python writes them separately on the chat route (`:1599` then `:1624`). It joins them only on the realtime route (`desktop_realtime.py:221-245`, `usage_update_for`). Go joins them everywhere (D-2).
3. **Company cost is recorded once, by the side that paid.** For gateway lanes, `gatewayd` writes the priced attempt. The desktop unit writes token counts to `llm_usage` with `cost_status` `missing` or `partial`, plus web-search request cost (`desktop_chat.py:1212-1265`). It never writes a second priced copy. For direct Anthropic, the unit writes token counts and its own web-search cost. For BYOK, the unit writes the `byok_provider_cost` exclusion only (`:1213-1225`).
4. **Rate limits use Python's Redis key shape** `rl:{policy}:{uid}` so counters are shared during a ramp. The burst and daily proxy limits and the chat limit are `SubjectCustom`, enforced in the unit, because their outage behaviour (`503`) and BYOK exemption are per request. The BYOK exemption follows the billing rule above: on #14 it applies only to a call the user's own key pays for, so the thinking-escalation lane and every other Omi-paid lane are quota-checked and rate-limited. The screen-task budgets are `SubjectCustom` with `OutageRefuse`.
5. **Realtime usage reports** are priced on the model the server issued for the session (`desktop_realtime.py:263-277`), with the server's rate card. Go keeps this rule.
6. **Output ceilings** are kept: Omi-paid Gemini proxy output `maxOutputTokens ≤ 2048`, BYOK `≤ 8192` (`desktop_proxy.py:97-101,173-176`). The default thinking budget is 1024 when absent, and `candidate_count` must be ≤ 1 (`desktop_gemini_gateway.py:1042-1107`). Chat `max_tokens ≤ 16384` (`desktop_chat.py:289`). Route #11's body keeps Python's bounds: `ocr_text ≤ 12000`, `user_context ≤ 1024`, `app_name ≤ 128`, `related_tasks` at most 4 items of ≤ 576 each, and unknown fields refused (`extra='forbid'`, `desktop_task_gate.py:24-29`). The gateway's coarse thinking-to-effort mapping (`llm_gateway/gateway/executor.py:1120-1138`) belongs to gp-10/gp-11, and this unit relies on it.

### Entitlement gates (ports, not reimplementations)

| Python | Used by | Go port (owner) |
| --- | --- | --- |
| `enforce_desktop_chat_quota(uid, platform, byok_exempt)` → `enforce_chat_quota` (`utils/subscription.py:909-990`) | #14, #15, #16 | `Quota.EnforceChat(ctx, call, platform, opts)` (gp-27 entitlements; request filed) |
| `authorize_managed_compute(uid, feature, funding_owner)` (`utils/managed_compute.py:242`) | #11, #12, #13 | `ManagedCompute.Authorize(ctx, call, feature, owner) (Decision, error)` (gp-27) |
| `require_generated_compute(uid, feature, allow_byok)` (`utils/generated_compute.py:113`) | #15 | the same port, `RequireGenerated` |
| `screen_vector_entitlements.resolve_for_uid` (`utils/screen_vector_entitlements.py`) | #12, #13 embed actions | `ManagedCompute.CloudScreenVectors` (gp-27) |
| `record_chat_quota_question(..., usage_update_for=)` (`database/llm_usage.py:335`) | #14, #16 | `adapters/desktopusage` in this unit, over `docstore.Fenced` |

The unit owns none of the plan arithmetic. An unavailable port answers exactly as Python does: `503` `authorization_unavailable` or `plan authorization is temporarily unavailable`, never an allow.

## Secret and token custody

| Secret | Python holder | Go holder | Rule |
| --- | --- | --- | --- |
| Company LLM keys (Anthropic, OpenAI, Vertex ADC, AI Studio) | the desktop-backend process environment | `gatewayd` only | `internal/api/desktop` has no config field for them, so a start-up check refuses one. The single, narrow exception is the P-1 fallback in the next row: only if gp-11 declines P-1, the two realtime mint keys (and no other company key) get `apid` config fields, used only by #15, and the start-up check admits exactly those two names |
| Realtime mint keys `OPENAI_API_KEY`, `GEMINI_API_KEY` (`desktop_realtime.py:156,178`) | desktop-backend | **Slice 2a: `gatewayd`** behind a new service route that mints a client secret (proposal P-1 in `requests/gateway-desktop-surfaces.md`). If gp-11 declines, and only then, they go to two `apid` config fields with no `String()`, read once at start-up (the exception named in the row above) | minted tokens are returned once and never logged. Python stores `sha256(token)` as the session document id (`desktop_realtime.py:126-138`); Go stores the same digest and never the token |
| BYOK user keys (`x-byok-*` headers, `utils/byok.py:99-105`) | a request contextvar, validated against enrolled fingerprints (`:239-296`) | a typed credential read (apix request #2 in `requests/apix-desktop-shell.md`), passed only to the gateway call | never persisted, logged or echoed. A key that did not validate is absent, never "present but unvalidated" |
| `FIREBASE_API_KEY`, `GOOGLE_CALENDAR_API_KEY` (`desktop_core.py:95-104`) | the environment, returned to the client | the same: two config fields | these keys exist to be shipped to the client; Go returns the same two configured values. Their configuration belongs to the key owner (see SCA-8351) |
| `ADMIN_KEY` (uid-prefix auth) | `verify_token` | apix `AuthAdminKeyUID` (exists) | not this unit's to change |
| `BYOK_FINGERPRINT_PEPPER` | `utils/byok.py:34` | G3 owner | not this unit's |

## Egress and SSRF

- **The path parameter is not a URL.** `{path:path}` is parsed into `(model, action)` against closed sets (`desktop_proxy.py:160-170`): the allowed models, and the actions `generateContent | streamGenerateContent | embedContent | batchEmbedContents`. Anything else is `403`. Go builds the upstream URL from the parsed pair and constants. Request bytes are never concatenated into a host or path.
- **Query credentials are refused.** `key`, `access_token` and `oauth_token` in any case answer `400` (`desktop_proxy.py:398-402`). Go keeps this rule, and forwards no other client query parameter except the allowlisted `alt=sse`. The allowlist is to be confirmed by a recorded case.
- **Pinned hosts.** The unit's only egress is `gatewayd` (in-cluster service URL from config) and, in Slice 2a, nothing else. If the realtime mint stays in `apid`, egress also includes `api.openai.com` and `generativelanguage.googleapis.com`. Go uses one `http.Client` per host whose `DialContext` refuses any host not on the list. It follows no redirects (`CheckRedirect` returns `http.ErrUseLastResponse`) and copies no client header upstream except the translated body and the declared attribution headers. `safehttp.PublicDial` is **not** used: these are fixed vendor and service hosts, not user-configured URLs.
- **Response passthrough.** Provider bodies are re-encoded from the parsed translation, never streamed raw from an arbitrary upstream. Upstream error text reaches the client only as the closed `code` plus a bounded message, which is the gateway's G4 rule applied here. For upstream transport errors Go returns a sanitized generic body: the closed `code` with a fixed message (D-7).

## Implicit state

| Python state | Where | Go |
| --- | --- | --- |
| BYOK keys, validation flag and uid in contextvars, set by middleware | `utils/byok.py:108-111,183-236` | the BYOK set is a value on the request, built once by the shell's G3 fence and passed explicitly; there are no globals |
| BYOK enrolment TTL cache (30 s, 1024 entries, per process) | `utils/byok.py:72-96` | G3 owner; this unit reads only the validated result |
| Gateway circuit breaker, process-wide | `desktop_chat.py:53` (`gateway_circuit`) | one breaker value constructed in `cmd/apid`, injected; its state is per process like Python's and is named in the crash table |
| Gateway HTTP client and semaphore, Gemini client and semaphore (module globals, lazily built) | `utils/http_client.py`, `desktop_proxy.py:1225-1226` | built once in `cmd/apid`, a bounded counted limiter in the service value, closed on shutdown |
| Reservation-state snapshot `ContextVar`, refreshed on demand | `desktop_proxy.py:68,243-259` | a `Reservations` port read once per request; Python's refresh cadence is kept |
| Learned model reachability `_model_unavailable_at` | `desktop_proxy.py:196-241` | **not ported**: only the direct company-paid path uses it, and that path is unreachable (Subtract) |
| Vertex access-token supplier | `desktop_proxy.py:122` | not ported (Subtract) |
| Fire-and-forget usage tasks `_schedule_usage_record` | `desktop_chat.py:1273-1276` | none: every usage write is in the request (D-1) |
| Shielded usage task that survives cancellation | `desktop_chat.py:1278-1284` | the settle runs on a context detached from client cancellation and bounded by its own deadline, like gateway `Reply.Settle` |
| The serving-config cache for prompts (lever `serving_config_cache`) | `database/serving_query_reads.py:19-30` | a read-through cache value with the same key, or a direct query when the lever is off; the lever is read through the flag-store port |
| Environment read **per request**: `SCREEN_TASK_STOP`, `SCREEN_TASK_MIN_MACOS_BUILD`, `CLOUD_SCREEN_VECTORS_EMBED_REFUSAL_ENABLED`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `REDIS_DB_HOST`, the release fields, `FIREBASE_API_KEY`, `GOOGLE_CALENDAR_API_KEY` | throughout | the two ops switches (`SCREEN_TASK_STOP` and the build floor) must flip **without a restart**, because Python reads them per request and operators rely on that. They go behind a `Switches` port backed by the flag store, with the environment value as the boot default. Every other variable is read once into typed config, and `apid -print-env` lists it |
| `datetime.now`, `uuid4`, `time.monotonic` | `desktop_realtime.py:134,181`, `desktop_chat.py:1796` | `clock.Clock`, an `Entropy` port |
| Request id: client `X-Omi-Request-Id` or a fresh UUID4 | `desktop_chat.py:1796` | the shell's request id (`Call.RequestID()`, gateway shell request #6) |
| A 90 s route budget that the middleware stamps on telemetry | `desktop_proxy_lifetime.py:315-334` | an apix `TimeoutClass` `desktop_proxy` = 90 s, plus a 75 s logical provider deadline inside it (`desktop_proxy.py:114`) |
| Metric label sets and journey attempts | `utils/observability/journeys.py`, `utils/metrics.py` | closed label types |

## Cost per unit

These are Python figures read from code, not measured. "A" is the shared uid auth chain, owned by the fence lanes and identical for every tenant route. "tx" means one transaction.

| Route | Python per request (after A) | Go per request (after A) |
| --- | --- | --- |
| #1, #2, #5, #8–#10 | 0 I/O | 0 I/O |
| #3 | 1 Redis `PING` | the same |
| #4 | 0 | 0 |
| #6 | ≤ 50 document reads, or 0 on a cache hit | the same, through the same cache key |
| #7 | 0 | 0 |
| #11 | 2 Redis `INCR`, 1+ reads of the user's subscription, 1 LLM call | the same; the LLM call goes through `gatewayd` (1 gateway ledger tx) |
| #12, #13, Omi-paid | plan read(s), 2 Redis `INCR`, a reservation snapshot (cached), 1 gateway hop (gateway ledger: 1 tx), and 1 provider call per gateway plan step | the same |
| #12, #13, BYOK | the plan gate is skipped or BYOK-approved, no `INCR`, 1 provider call | the same, and the provider call is routed through `gatewayd` with a forwarded key (Slice 2b) |
| #14, managed lane | the quota snapshot (subscription, shared budget, monthly usage: 3+ reads), 1 Redis `INCR`, a settings read when web search is asked, 1 gateway hop, a question tx (plan read, event read, event create, usage merge), then a separate usage write (plan read, merge) | the same reads, then **one** tx: plan read, event read, event create, usage merge with token fields. That is one read and one write fewer than Python |
| #15 | quota (3+ reads), generated-compute reads when configured, 1 mint HTTPS call, 1 set (swallowed on failure) | the same; the mint runs in `gatewayd` in Slice 2a |
| #16 | quota (3+ reads), then a tx (plan read, event read, event create, usage merge) or an untracked `record_llm_usage_bucket` | one tx on every path |

Paid calls per request are never more than Python's.

**Production number that would prove the routes match.** Per day, compare the following:

- `chat_quota_events` creates by `source` (`desktop_chat_completions`, `desktop_realtime_turn`) against `llm_gateway_attempts` with `x-omi-llm-feature` in {`chat_agent`, `chat_structured`, `web_search`} and outcome success. Go must not widen the gap.
- `omi_desktop_usage_writes_total{outcome}` (new) against the Python baseline of swallowed background-task exceptions, which is unmeasured today and becomes visible.

## Crash and race table

"Durable" means what is in Firestore or Redis at that instant.

| # | Where it dies or interleaves | Durable | What a retry sees | Account deletion concurrently |
| --- | --- | --- | --- | --- |
| 1 | **Agent VM provision** called twice, concurrently or after a crash | nothing; the route is a stateless tombstone | the same `410` | `410`; the routes are unauthenticated, so the deletion fence is out of scope by design |
| 2 | Agent VM status during a deploy | nothing | `200 null` | as row 1 |
| 3 | #12/#13: the burst `INCR` commits, then the daily `INCR` fails (Redis down) | the burst count is spent | `503 Gemini rate limiter is unavailable`; the burst slot is not refunded (parity, `desktop_proxy.py:568-569`) | the fence ran in A; `gatewayd` refuses ledger writes for a deleted account (gateway crash table row 12) |
| 4 | #12/#13: both `INCR` commit, then the plan gate denies | — | the gate runs **before** metering in Python (`:1458-1462` then `_proxy`), so nothing is spent; Go keeps the order | — |
| 5 | #12/#13: the gateway accepted, then the client disconnected before any output | the gateway ledger attempt is `cancelled` with indeterminate usage | the client sees a `499` (non-stream) or a closed stream; a retry is a new paid call (unkeyed contract) | as row 3 |
| 6 | #13 / #14 stream: the client disconnects **mid-stream** | the gateway ledger holds the attempt as `cancelled` with usage `indeterminate`. The quota question is recorded at the first byte; in Go the turn's question and usage commit server-side in one tx on the detached settle context (D-1, D-2), independent of the client connection | — | the gateway's fence is as row 3; the quota-question write runs fenced in Go |
| 7 | #14: the gateway returns ≥400 before any byte | no question and no usage | an SSE error frame, then `[DONE]` | — |
| 8 | #14 non-stream: the gateway succeeds, then the question write fails | the gateway attempt is recorded in its ledger | `502 {"detail":"Upstream provider error"}`; a retry is a new turn, metered as one | the fence refuses the question write and the client gets `403`; the paid attempt is in the gateway ledger |
| 9 | #14: the question tx commits, then the usage write fails (Python, separate writes) | question yes, tokens no | — | Go: impossible, because both are one tx (D-2) |
| 10 | **Concurrent turns** of one user pass the quota check together | both questions recorded | both turns are served and both are recorded (parity) | — |
| 11 | **Retried question write**: one turn's question write is retried after an ambiguous commit | the event doc exists | the transaction re-reads the event and records nothing (`llm_usage.py:301-333`); Go ports the transaction with the server-derived idempotency key (invariant 1) | — |
| 12 | #15: the provider minted a credential, then the session-record write fails | none (the failure is swallowed, `desktop_realtime.py:141-145`) | the response is `200` with the session; the failure is counted `realtime_session_record_failed` (parity) | the fence ran in A |
| 13 | #15: the provider mint times out (15 s) or errors | — | `502` `provider_mint_transport_error`, `retryable:true`; a retry is a fresh mint | — |
| 14 | #16: a usage report is retried after an ambiguous commit | the event doc exists | records nothing the second time (idempotent writer) | the writer is fenced: `403` and nothing written |
| 15 | **Account deletion mid-session** (realtime): a marker appears while the client holds a minted session | — | later `/v2/realtime/usage` calls answer `403` from the fence in A and write nothing (parity) | this row |
| 16 | **Account deletion mid-stream** (#13/#14) | — | the gateway refuses its ledger write; the unit's question/usage tx is refused by `docstore.Fenced`. Go counts `delivery="account_deleted"` | this row |
| 17 | #11: the budgets pass, then the LLM call fails | the budget slots are spent | `fail_open` outcome (Python `decide_screen_task` semantics); no refund (parity) | as row 3 |
| 18 | Shutdown during any Slice-2 call | — | the apix drain lets in-flight calls finish inside the shutdown deadline, including the settle tx; after that, rows 5 and 8 | — |
| 19 | Ops switch `SCREEN_TASK_STOP` flips during a request | — | the request that already passed admission completes; the next one sees the new value (the `Switches` port is read per request) | — |

## Departures from Python

| Id | Python | Go | Why | Case |
| --- | --- | --- | --- | --- |
| D-1 | Chat usage writes run as background tasks or shielded tasks that can outlive the request, and their failures are swallowed (`desktop_chat.py:1268-1284`) | Every write runs in the request, after the response is flushed, on a bounded context detached from cancellation; failures are counted | no silent drop class | `desktop-chat-usage-written-in-request` |
| D-2 | The quota question and token usage are two writes on #14 (`:1599`, `:1624`) | One fenced tx | "question counted" and "tokens counted" cannot disagree; one read and one write fewer | `desktop-chat-question-and-usage-one-tx` |
| D-3 | Direct company-paid Vertex/AI Studio routing, overflow ladders and learned reachability (`desktop_proxy.py:196-541`, `:421-470`) | Not ported (Subtract) | unreachable on `origin/main` | — |
| D-4 | Realtime logs the uid in failure lines (`desktop_realtime.py:145,302`) | Logs carry the request id and a pseudonymous owner id only | the logging rule | `desktop-realtime-logs-no-uid` |
| D-5 | `runtime_implementation:"python"` | `"go"`. Clients do not branch on it; deploy verification reads it to tell the runtimes apart | truthful provenance | `desktop-health-runtime-go` |
| D-6 | The BYOK Gemini direct call to AI Studio goes from the BFF (`desktop_proxy.py:415-420`) | Through `gatewayd` with forwarded BYOK headers (Slice 2b) | one egress process for every model call; the gateway's BYOK no-fallback rule applies | `desktop-proxy-byok-via-gateway` |
| D-7 | The message of a proxy transport-error reply (`desktop_proxy.py:607-657`) | A sanitized generic body: the closed `code` with a fixed message | see SCA-8351 | `desktop-proxy-transport-error-generic` |
| R-1 … R-9 | redacted | redacted | see private tracker SCA-8351 | authored privately |

Not departures (parity is required): every status code, header and SSE frame listed under "Wire contracts", and every body except the transport-error message in D-7, the Redis key shapes, the `chat_quota_events` and `llm_usage` document shapes, and the realtime session document shape.

## Subtract

| Python | Evidence | Go |
| --- | --- | --- |
| The company-paid direct-provider branch of `_upstream` (Vertex URL, ADC token, AI Studio server key), the overflow ladder, recovery and learned reachability | `_upstream` raises `routing_gateway_required` for every non-BYOK and every Luna request before that branch (`desktop_proxy.py:415-420`); `_recovery_plan` returns `[]` for BYOK (`:520-521`) | not ported. A replay case proves `routing_gateway_required` is unobservable from outside |
| `_vertex_embedding_request` / `_vertex_embedding_response` | reached only on `route.provider == 'vertex_ai'`, which is unreachable as above | not ported |
| `llm_stub_enabled()` short-circuits (`desktop_proxy.py:1146-1167`, `desktop_chat.py:1803-1811`) | hermetic test profile | a test-only fake gateway in `apitest`, never constructed by `cmd/apid` |
| The leftover Gemini AI Studio live-token mint comment (`desktop_realtime.py:25-27`) | live: the `gemini` provider is still accepted | **kept** (listed so it is a decision) |
| The Agent VM tombstones | retired product, routes kept for released clients | **kept**, permanent, with no state |

## Decision

### Shape A (chosen): one apid family, pure rules, three adapters

```
internal/api/desktop/          unit.go (16 routes, policies), core.go, prompts.go, agentvm.go,
                               screentask.go, proxy.go, chat.go, realtime.go, ports.go, reasons.go
internal/api/desktop/rules/    path parsing (model, action), Gemini⇄OpenAI translation, body
                               sanitising and output caps, prompt audience and rollout bucket,
                               error-envelope builders, SSE framing, realtime pricing input
internal/adapters/desktopgateway/   service-token client for gatewayd (chat, stream, embeddings,
                                    realtime mint), pinned host, no redirects
internal/adapters/desktopusage/     quota-question and usage tx over docstore.Fenced
internal/adapters/desktopprompts/   desktop_prompts query and cache
```

Ports, each with at most six methods: `Gateway` (`Chat`, `ChatStream`, `Embed`, `MintRealtime`), `Usage` (`RecordTurn`, `RecordExclusion`), `Quota` and `ManagedCompute` (gp-27), `Limiter` (Redis `rl:` counters), `Switches` (ops stop, build floor, embed refusal), `Reservations` (`ShouldRefuse`) and `Prompts` (`Active`).

### Shape B (rejected): extend gatewayd with user routes

This is the alternative described under "Hosting boundary". It was rejected because it puts two trust models on one listener.

### Shape C (rejected): a separate `desktopd` binary

This would be a closer match to Python's separate Cloud Run service, but it adds a third binary with the same fences and ports as `apid` and no consumer of its own. A dedicated `apid` deployment with a role set gives the same release isolation.

## Slice plan

| Slice | Content | Gate to take traffic |
| --- | --- | --- |
| 1a | #1, #2, #3, #5, #8, #9, #10 (no tenant) | the apix shell serves; recorded cases |
| 1b | #4, #6, #7 | 1a plus G1–G3 |
| 2a | #11, #12, #13 (Omi-paid), #14 (managed lanes) | 1b, gp-11 `gatewayd` serving with streaming (its Slice 3) and the desktop surfaces request, gp-27 ports, Opus review, SCA-8351 dispositioned |
| 2b | #12, #13 BYOK via the gateway; #14 BYOK Anthropic and the kill-switch path via gateway `/v1/messages` (gp-11 Slice 4) | 2a plus gp-11 Slice 4 |
| 2c | #15, #16 | 2a plus the realtime mint decision (P-1) |

ETA: 3 h for Slice 1 with cases; 14 h for Slices 2a–2c with rules, adapters and cases. The estimate excludes the gp-11 and gp-27 work it depends on.

## Open questions (production state unread)

1. Which handler answers `/health` and `/ready` on `main:app` (`app_roles.py:242` vs `:297`), and whether `apid` must answer both bodies.
2. Who owns the configuration of the two client-facing keys returned by #4 (tracked in SCA-8351).
3. The production values of `SCREEN_TASK_STOP`, `SCREEN_TASK_MIN_MACOS_BUILD`, `CLOUD_SCREEN_VECTORS_EMBED_REFUSAL_ENABLED`, the gateway-mode switch behind `should_route_chat_agent_through_gateway()`, and the `screen_task:*` limits in `utils/rate_limit_config.py`.
4. Whether the release owner wants a dedicated `desktop` deployment of `apid`.

## Requests filed

- `requests/gateway-desktop-surfaces.md` (gp-11)
- `requests/apix-desktop-shell.md` (gp-01)
- `requests/entitlements-quota-port.md` (gp-27)
