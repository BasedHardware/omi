DESIGN: Port the seven smallest Python routers (health, static map, metrics, eight retired client contracts, the proactivity stubs, client flags, trends) to one Go API unit, `edge`, that writes no tenant data and is the reference shape later units copy.

Lane `gp-12-edge`, 2026-12-10. Product code read at `origin/main` `e9e08bd04a0830f85bf77a0f7e02686989cde551`. Every `path:line` below is at that commit. Contracts: knowledge base `projects/backend-target-architecture/go-port-swarm/contracts.md` (§ numbers and `D1`–`D10` refer to it).

Revised 2026-12-10 after the code was written against the merged `apix` types and `cmd/apid` builder: the policy notes, the Reads table, departures E8 and E9, the case ids and the requests list changed. `ORACLE.md` holds the cases; `README.md` in each package holds the rules and their tests.

Not read: production configuration, production data and request counts (this lane has no production access). Where a flag or environment value decides behaviour, the note says which value and that it was not read.

## Python behaviour being replaced

Sixteen method-and-path pairs from seven routers. All mount on the `api` role; `other` and `metrics` also mount on `workers` and `realtime` (`backend/app_roles.py:190,199,241,242,282,302,306`). No other router registers any of these paths, so mount order does not change which handler answers.

Authentication for "Firebase user" rows is the dependency `get_current_user_uid` (`backend/utils/other/endpoints.py:312`), which the shell replaces (§3): token or `<ADMIN_KEY><uid>` (`endpoints.py:157`), then the account-deletion gate (`endpoints.py:121`). FastAPI resolves that dependency before it validates the route's own parameters, so a request with a bad token and a bad query answers 401, not 422. The shell authenticates before `decode`, which keeps that order.

| # | Route | Python | Auth | Policy source | Response |
| --- | --- | --- | --- | --- | --- |
| 1 | `GET /v1/health` | `backend/routers/other.py:8-13` | none | **first stated in Go** (legacy list, `route_policy_legacy_missing_routes.txt:138`) | `200 {"status":"ok"}` |
| 2 | `HEAD /v1/health` | same decorator | none | **first stated in Go** (legacy list `:263`) | `200`, no body |
| 3 | `GET /v1/static-map` | `backend/routers/static_map.py:31-77`, `backend/utils/static_map.py` | Firebase user | manifest (`route_policy_manifest.yaml:3612`): rate limit `static_map:get` per uid, fail open | `200 image/png` with `Cache-Control: private, max-age=86400`; 422; `400 {"detail":"Invalid static map pin coordinates"}`; `502 {"detail":"Static map is temporarily unavailable"}` |
| 4 | `GET /metrics` | `backend/routers/metrics.py:12-18` | bearer equal to `METRICS_SECRET` (Go: `AuthSignedToken`, verified by the unit) | **first stated in Go** (legacy list `:63`) | `200` Prometheus text; `401 {"detail":"Unauthorized"}` |
| 5 | `GET /v1/jit/knowledge-ledger/prompt-snapshot` | `backend/routers/retired_app_client_contracts.py:33-38` | Firebase user | manifest `:4921` | `410 {"detail":{"error":"feature_retired"}}`, `Cache-Control: no-store` (`:25-30`) |
| 6 | `GET /v1/jit/knowledge-ledger/mirror-snapshot` | `:41-48` (`cursor`, `page_size` int default 50) | Firebase user | manifest `:4922` | same 410; 422 when `page_size` is not an integer |
| 7 | `GET /v1/jit/rollout-decision` | `:51-56` | Firebase user | manifest `:4923` | same 410 |
| 8 | `GET /v1/jit/trigger-snapshot` | `:59-64` | Firebase user | manifest `:4924` | same 410 |
| 9 | `POST /v1/jit/trigger-feedback` | `:67-77` (body never parsed) | Firebase user | manifest `:4925` | same 410 |
| 10 | `POST /v1/jit/proactivity/reservations` | `:80-90` (body never parsed) | Firebase user | manifest `:4926` | same 410 |
| 11 | `POST /v3/memories/{memory_id}/use` | `:93-104` (body never parsed) | Firebase user | manifest `:1638` | same 410 |
| 12 | `GET /v1/frame-requests/temporary/{request_id}/image` | `:107-114` (`account_generation` optional int) | Firebase user | manifest `:4927` | same 410; 422 when `account_generation` is not an integer |
| 13 | `GET /v1/proactivity/feed` | `backend/routers/proactivity.py:29-43` (`limit` 1..50 default 20, `cursor` ≤1024 chars) | Firebase user | manifest `:4213`: rate limit `proactivity:api` per uid, fail open | `200 {"schema_version":1,"enabled":false,"items":[],"next_cursor":"","has_more":false,"server_time":"…Z"}`; 422 |
| 14 | `POST /v1/proactivity/items/{item_id}/outcomes` | `proactivity.py:46-54`, body `ProactivityOutcomeRequest` (`backend/models/proactivity.py:48-62`, extra fields forbidden) | Firebase user | manifest `:4235`, same rate limit | `200 {"item_id":<path>,"recorded":false,"acted_24h":false,"negative":false}`; 422 |
| 15 | `GET /v1/flags` | `backend/routers/omi_flags.py:28-46`, `backend/utils/omi_flags.py`, `backend/database/omi_flags.py` | Firebase user | manifest `:55`: no rate limit | `200 {"version":int\|null,"flags":[{"key","enabled","variant","payload_json"}]}`; 422 |
| 16 | `GET /v1/trends` | `backend/routers/trends.py:10-12`, `backend/database/trends.py:14-60` | none | **first stated in Go** (legacy list `:194`) | `200` JSON list of categories with topics |

Policy notes the captain should see:

- The manifest lists a rate limit on four retired routes (`memories:modify` on rows 9 and 11, `agent:execute_tool` on row 10, `frame_requests:read` on row 12). The Python handlers declare only `Depends(get_current_user_uid)` (`retired_app_client_contracts.py:36,46,54,62,75,88,102,112`), so no limit runs today. Go states `RateLimit` none for all eight, because the 410 is the contract and a limiter would add a 429 that Python never sends. `apitest.CheckPolicies` will report those four until the manifest is corrected; request `requests/retired-route-manifest-rate-limits.md`.
- The manifest lists `firebase_id_token` alone for the eight retired routes and `firebase_id_token` plus `admin_key_uid_prefix` for static map, proactivity and flags. All eleven use the same dependency, which accepts both forms (`endpoints.py:157`). Go states `AuthFirebaseUser` and `AuthAdminKeyUID` for all eleven: that is what Python serves, and the parity principal is the admin-key form. The same request file names the mismatch.
- The manifest gives `GET /v1/jit/rollout-decision` `data_domain: unknown` (`:4923`). `apix` has no such domain; Go states `DomainUserProfile`.
- Rows 1, 2, 4 and 16 are **policy first stated in Go**: no rate limit, no deletion gate (no tenant), `TimeoutDefault`, `BodyNone`. Health and trends are `AuthNone`. Metrics is `AuthSignedToken`: a handler cannot read a credential header, so the secret compare is the route's `Verify` (`internal/api/edge/hash.go`), constant time, and an unset `METRICS_SECRET` refuses every request as Python does. Surfaces and domains: `SurfaceMonitoring` / `DomainMetrics` for health and metrics, `SurfaceSharedPublic` / `DomainMemories` for trends (topics count memories).
- Python's `/metrics` is on the API listener. `apid` also serves the registry on its operations listener (`/metrics`, no secret, loopback by default); the two do not collide because they are different listeners. Whether the API-listener route should survive is request `requests/apid-metrics-registry.md`.
- Every route but row 14 is `BodyNone`: the shell does not read a body sent to it, which is what the three retired POST routes do in Python (they declare no body parameter).

Which released clients still call the retired routes: `contracts/client-compat/catalog.json` has no captured release (its README says so) and no path of this unit appears in it. At this commit no caller of rows 5–12 exists in `app/lib`, `desktop/macos` or `web`; the only callers are released builds. The proactivity stubs (rows 13, 14) carry `DELETE-AFTER` one release (`proactivity.py:3-8`); `desktop/macos/docs/proactivity-v2-consumers.md` names the consumers. `GET /v1/flags` is called by mobile (`app/lib/backend/http/api/flags.dart:14`, `surface=mobile`) and macOS (`desktop/macos/Desktop/Sources/APIClient+Flags.swift:7`). `GET /v1/static-map` is called by mobile (`app/lib/widgets/omi_map_preview.dart:61`) and web (`web/app/src/components/ui/StaticMapPreview.tsx`). No first-party caller of `GET /v1/trends` exists at this commit.

### Static map in detail

1. FastAPI validates `pins` (required string), `width` and `height` (required integers 64..1280) and `theme` (`light` or `dark`, default `dark`); every failure is reported in one 422 list in that order (`routers/static_map.py:33-38`).
2. `parse_pins` (`utils/static_map.py:134-166`) splits on `|` then `,`, requires two numeric parts in bounds, rounds each to 4 decimals, drops repeats, stops at 50 pins, sorts. Any failure is the one 400 above (`routers/static_map.py:43-45`).
3. `_effective_dimensions` (`:301-310`) scales both axes by `min(1, 640/width, 640/height)` and truncates.
4. Cache key `staticmap:<sha256 of json.dumps({"h","pins","theme","v":4,"w"}, sort_keys=True)>` (`:313-319`); value is the finished PNG, TTL 7 days (`:47`).
5. On a miss, `SET <key>:render-lock 1 EX 30 NX` (`:415-424`). The holder re-reads the cache, renders, writes the cache, deletes the lock. A caller that finds the lock held polls the cache every 0.25 s for 15 s, then renders without the lock. A Redis error on the lock means render at once. Every Redis failure is swallowed (`:322-336`, `:425-427`, `:466-471`).
6. Render (`:339-391`): no `GOOGLE_MAPS_API_KEY`, pins that do not fit at zoom 0 (`frame_pins`, `:185-210`), a transport error, a status other than 200, a content type that is not `image/*`, the header `X-Staticmap-API-Warning`, or a pin-drawing failure each give `None`, which the route turns into the 502. A failure is never cached. At most 8 provider calls run at once per process and the client times out after 10 s (`backend/utils/http_client.py:438-439,585-593`).
7. The provider draws no marker; `draw_pins` (`:250-270`) pastes a pin sprite (`_pin_sprite`, `:228-247`) at each pin and re-encodes the PNG, 8-bit when the result has at most 256 colours.

### Flags in detail

- Store: a dedicated Firestore database named by `OMI_FLAGS_FIRESTORE_PROJECT` and `OMI_FLAGS_FIRESTORE_DATABASE` (`database/omi_flags.py:50-64`); unset project means unconfigured. Documents `omi_flags/{key}`, `omi_flags_meta/state` (`{version}`), Redis key `omi_flags:version` (`:29-33`).
- Snapshot: one per process (`utils/omi_flags.py:118-172`). A request refreshes it when 15 s have passed since the last Redis check or 60 s since the last store poll. The Redis version is a hint; the store is read when the hint differs from the held version or the 60 s poll is due. A cold snapshot reads the version then every rule (`read_all`, `database/omi_flags.py:77-83`); a warm one reads only the version and reloads on change. Any exception keeps the held snapshot (`:163-172`). While a refresh runs, other requests are served the held snapshot; only a cold process makes them wait (`:135`).
- Rule from a document (`utils/omi_flags.py:54-70`): `active` only when the stored value is the boolean true; percentage clamped to 0..100; empty `variant` and `payload` become null; `platforms` must be a list of `ios`/`android`, otherwise the rule is served disabled on its surfaces (`:175-188`).
- Evaluation (`:99-109`): platform limit, then `active` and the deny list, then the allow list, then the rollout bucket `int(sha1("{key}.{uid}")[:15], 16) / 0xFFFFFFFFFFFFFFF` (`:93-96`).
- Response (`:243-261`, `routers/omi_flags.py:35-46`): rules whose `surfaces` contain the requested surface, in key order; `receipt_finished_note` is never listed from the store, and on `mobile` it is appended as a copy of `receipt_long_poll`; `mobile-batch-upload-hold` on iOS is disabled unless header `X-App-Build` is a decimal number at least `MOBILE_BATCH_UPLOAD_HOLD_IOS_MIN_BUILD`. `X-App-Platform` and `X-App-Build` count only when sent exactly once.
- Production values not read: the two store variables, `MOBILE_BATCH_UPLOAD_HOLD_IOS_MIN_BUILD`, and whether the writer publishes the Redis version in production.

### Trends in detail

`get_trends_data` (`database/trends.py:14-60`) streams every `trends` document, keeps the five known categories, and for each streams `trends/{id}/topics`, where `id` is the document's `id` field. Topics are ordered by the length of `memory_ids`, longest first; topics whose `topic` is not in `valid_items` (`backend/models/trend.py`) are dropped; `memory_ids` is replaced by `memories_count`. A category that raises (for example no `id` field) is logged and skipped. `created_at` is serialised by FastAPI as ISO 8601 with `+00:00`.

## Reads

| System | Path or key | Route | Through |
| --- | --- | --- | --- |
| Firestore (flag database) | `omi_flags_meta/state`, collection `omi_flags` | 15 | `docstore.Store.ReadGlobal` (the state document) and `ScanGlobal` (the rules) on a store opened for the flag database. The builder has no such store yet (request `requests/apid-flag-store.md`); until it does the unit mounts only where no flag project is configured |
| Firestore (main database) | collection `trends` | 16 | `docstore.Store.ScanGlobal` |
| Firestore (main database) | collections `trends/{id}/topics` | 16 | no `docstore` read exists for a child of a non-tenant document (request `requests/docstore-global-reads.md`); until it does a response with any category is a 500 |
| Redis | `omi_flags:version` | 15 | `redisx`, bounded at 250 ms |
| Redis | `staticmap:<sha256>` | 3 | `redisx` |
| External | `GET https://maps.googleapis.com/maps/api/staticmap?…&key=…` (paid) | 3 | an `http.Client` the adapter owns (10 s, no redirects, 16 MiB bound), as `internal/adapters/speech` and `integrations` do |
| Process | the Prometheus registry | 4 | a port the mount file fills; the builder has no registry yet (request `requests/apid-metrics-registry.md`) |

No tenant document is read. No bucket, queue or Postgres table is touched.

`ReadGlobal` and `ScanGlobal` refuse `users` and `account_deletions`, so nothing in this adapter can reach an account's documents. The flag reader accepts what `FlagRule.from_doc` accepts for scalars and lists: a list element that is a string, integer, float, boolean or null is converted as Python's `str()` does. See departure E6 for the remainder.

## Writes

| System | Key | Route | Notes |
| --- | --- | --- | --- |
| Redis | `staticmap:<sha256>` = PNG bytes, `EX 604800` | 3 | a cache; either runtime's render is a valid value for the key |
| Redis | `staticmap:<sha256>:render-lock` = `1`, `EX 30 NX`, then `DEL` | 3 | a stampede lock, not custody |

No Firestore write, no tenant data, no object, no job. `POST /v1/proactivity/items/{item_id}/outcomes` and the three retired POST routes accept a body and write nothing, as in Python.

## Cost per unit

| Route | Python today | Go |
| --- | --- | --- |
| 1, 2 | nothing | nothing |
| 3, cache hit | 1 Redis GET | the same |
| 3, cache miss | Redis GET, SET NX, GET, SET, DEL and **one paid Static Maps request**; a waiter adds up to 60 Redis GETs and, after 15 s, one more paid request | the same; the semaphore of 8 and the 10 s provider timeout are kept |
| 3, pins that do not fit | Redis GET, SET NX, GET, DEL, then the 502 | nothing: the fit is checked before the cache is asked, because no render can exist for such pins. Same response |
| 4 | nothing outside the process | the same |
| 5–14 | nothing in the handler | the same |
| 15 | per process, not per request: one Redis GET every 15 s and one Firestore read (`omi_flags_meta/state`) every 60 s; `1 + N` reads (N = number of rules) on a cold process and after each version change | the same cadence and the same reads |
| 16 | per request, uncached: `C` reads for the `trends` documents plus `T` reads for every topic document under the kept categories | the same reads |
| auth for 3, 5–15 | the dependency's reads (deletion marker and the rest of `_resolve_current_user_uid`, `endpoints.py:339`) | the shell's; out of this unit's scope |

## The production number that would prove it

- `omi_api_requests_total{unit="edge",route,status_class,reason}`: per route, the status mix equals the Python service's for the same route; `reason="unknown"` stays 0.
- Static map: the share of `reason="map_cache_hit"` among 200s equals Python's cache hit share, and paid renders per day (count of `reason="map_rendered"`) do not exceed Python's Static Maps request count for the same traffic.
- Flags: `reason="flags_stale"` and `reason="flags_unreadable"` are 0 while the flag store is healthy; a non-zero value is the alert.
- Retired routes: requests per day per route reaching 0 is the evidence that lets rows 5–14 be deleted.

## Implicit state

| State | Where in Python | Go |
| --- | --- | --- |
| The flags snapshot, its two check times and its lock | module global `_cache` (`utils/omi_flags.py:191`), monotonic clock, refreshed on the request path | Explicit: one `edgestore.Flags` value built in `mount_edge.go`, holding `{version, rules, redisCheckedAt, storeCheckedAt, confirmedAt}` under a mutex, with an injected `clock.Clock`. Same cadence (15 s, 60 s), same reads, still refreshed by the request that finds it due, so no goroutine outlives a request. The port returns the snapshot **with its age** (`now − confirmedAt`, the last time the store answered); the rule `rules.ServeSnapshot` refuses a snapshot older than `FlagsMaxAge` = 10 min (departure E1). Owner: the process. Epoch: the store version. |
| What staleness clients observe | Python: up to 15 s behind a write when the Redis hint is published, up to 60 s otherwise, per process, so two requests to different replicas can see version N then N−1. During a store outage a warm process serves its last snapshot with no bound while a process started during the outage serves `version: null, flags: []`; the fleet gives both answers at once. | Go: the same 15 s / 60 s lag. During an outage every process converges on the same answer within `FlagsMaxAge`: `version: null, flags: []`, which the contract defines as "store unreadable; keep your previous source". |
| The flag store client per (project, database) | `lru_cache` (`database/omi_flags.py:59`) | a second `docstore.Store` the builder must carry (request `requests/apid-flag-store.md`); none when unconfigured. Until the builder has it, `mount_edge.go` refuses to mount where a flag project is set rather than serve "no flags" |
| `MOBILE_BATCH_UPLOAD_HOLD_IOS_MIN_BUILD`, `GOOGLE_MAPS_API_KEY`, `METRICS_SECRET`, the two flag-store variables | `os.getenv` on every call (`utils/omi_flags.py:252`, `utils/static_map.py:343`, `routers/metrics.py:14`, `database/omi_flags.py:52-55`) | read once through `b.Env` (D10). A changed value needs a restart; Python needs one too in practice because Cloud Run sets the environment per revision. |
| The static-map render lock | Redis key with a 30 s TTL; holder identity is not recorded, so any process may delete it | unchanged: the lock only reduces duplicate paid calls. Losing it, or deleting another holder's, costs at most one extra render and never a wrong response. |
| The static-map cache | Redis, 7 days, shared across users, keyed by place, size and theme (no uid) | unchanged key and TTL. It holds a map tile with a dot, no account identifier, so account deletion has nothing to find in it. |
| The maps semaphore (8) and HTTP client | process globals per event loop | fields of `edgestore.Maps`, built in the mount file |
| The pin sprite | `lru_cache` per theme | built once per theme in `edgestore.Maps` at construction |
| Field order and missing fields in `trends` documents | tolerated per topic (`trends.py:43-52`), fatal per category when `id` is missing | the same two rules, as pure functions with tests |
| Background threads | none in these routers | none |

## Crash and race table

No route in this unit owns custody, money or deletion; nothing is durable except the two Redis keys. "Concurrent account deletion" for every authenticated row: the shell's gate decides before the handler runs; a deletion that starts after the gate changes nothing, because no handler reads or writes that account's data.

| Step | What is durable | Who finishes | What a retry sees | Concurrent account deletion |
| --- | --- | --- | --- | --- |
| Flags: process starts, flag store unavailable | nothing | the next request 15 s later (Redis hint) or 60 s later (poll) | `200 {"version":null,"flags":[]}`, reason `flags_unreadable`, until a read succeeds | gate only |
| Flags: store unavailable while a snapshot is held | the held snapshot, in memory | the next due refresh | the held snapshot while it is younger than 10 min; after that `version: null, flags: []`, reason `flags_stale` (E1) | gate only |
| Flags: a rule is written between the version read and the rule scan | the store | the next poll sees a version different from the one held and reloads | for at most one poll interval a snapshot labelled N may hold rules from N+1; it converges, as in Python (`database/omi_flags.py:78`) | gate only |
| Flags: two requests find the refresh due at once | nothing | one refreshes; the other is served the held snapshot (waits only when nothing is loaded) | same answer | gate only |
| Flags: Redis down or the hint key absent | nothing | the 60 s store poll | writes are seen within 60 s instead of 15 s | gate only |
| Flags: one stored rule cannot be read as a rule | the store | the writer | invalid `platforms`: that rule is served disabled; a percentage that is not a number: the refresh fails and the held snapshot is kept, as in Python | gate only |
| Static map: provider slow | the lock (30 s) | the holder; its 10 s timeout ends the call | holder: 502 `map_provider_unreachable`; waiters poll up to 15 s then render themselves | gate only |
| Static map: provider answers an error, a non-image or a degraded render | nothing; a failure is never cached | the next request | 502 with reason `map_provider_rejected` or `map_provider_degraded`; the client draws its offline canvas | gate only |
| Static map: process dies after the provider answered, before the cache write | nothing; the lock expires in 30 s | the next request renders again | one more paid call; bounded by the lock TTL and the per-user rate limit | gate only |
| Static map: process dies holding the lock | the lock, for 30 s | waiters after their 15 s budget | a waiter renders unlocked and writes the cache | gate only |
| Static map: Redis down | nothing | — | every request renders (paid) and serves 200; cache writes fail silently, as in Python | gate only |
| Static map: two renders finish for one key | the cache key | either write wins | both values are valid renders of the same input | gate only |
| Trends: a `topics` scan fails for one category | nothing | the caller's retry | Go: 500, reason `trends_unreadable` (E5); Python: 200 without that category | not applicable (no account) |
| Proactivity outcome, retired POSTs: process dies mid-request | nothing | the client's retry | the same response; nothing was or will be recorded | gate only |

## Departures from Python

Shared departures that this unit instantiates: **D1** (a POST for an account being deleted gets the gate response and nothing is written: case `edge-proactivity-outcome-deleting-owner`), **D3** (closed reasons: the 502 and the degraded 200s below each have one), **D4** (rows 1, 2, 4, 16 gain a policy), **D9** (row 14's body is bounded at 64 KiB; no other route reads one), **D10** (configuration read once). **D7**: the paid Static Maps request has no provider-side idempotency key, so "paid once" is the content-addressed cache and the lock, not `call.Operation`; case `edge-static-map-repeat-is-cache-hit` asserts no outbound effect when the render is cached, and `TestStaticMapRendersOnceCachesTheResultAndReleasesTheLock` asserts one for two identical requests.

Unit departures. Each but E1 has a parity case with `"then": null` and `expect_go` left null for the captain; a case marked *pending* is under `pending-cases/` because `parity-case/v1` cannot express it yet (`ORACLE.md`).

| Id | Python | Go | Why it is healthier | Case |
| --- | --- | --- | --- | --- |
| E1 flags-bounded-staleness | A warm process serves its last snapshot for as long as the store is unreadable (`utils/omi_flags.py:163-172`); a cold one serves `version: null` | A snapshot the store has not confirmed for more than 10 min is not served; the response is `version: null, flags: []` | One answer from the whole fleet during an outage, an alertable reason, and a stated bound on how old a kill switch's value can be. The response is the contract's existing "unreadable" form, so no client changes. | none: one request cannot hold a snapshot for ten minutes. Asserted by `TestAnUnreadableStoreKeepsTheHeldSnapshotAndItsAgeGrows` (emulator) and `TestFlagsAnswersNullVersionAndNoFlagsWhenTheSnapshotMayNotBeServed` |
| E2 trends-closed-shape | Whatever fields a `trends` or topic document holds are returned (`response_model=List`, `routers/trends.py:10`) | Category: `id`, `category`, `type`, `created_at`, `topics`; topic: `id`, `topic`, `memories_count`. Other stored fields are not returned. | A public route cannot leak a field someone later adds to the document. These are the only fields any writer in the tree ever set (`database/trends.py:73-85`). | `edge-trends-extra-fields-not-returned` |
| E3 metrics-non-ascii-token | A bearer token with a non-ASCII character makes `hmac.compare_digest` raise, which is a 500 (`routers/metrics.py:16`) | 401, the same as any other wrong token | A wrong credential is never a server error. | `edge-metrics-non-ascii-token` |
| E4 pins-ascii-numbers | `float()` also accepts non-ASCII digits and Unicode whitespace (`utils/static_map.py:149-150`) | ASCII decimal numbers (sign, digits with `_` separators, fraction, exponent) with ASCII whitespace trimmed; anything else is the same 400 | The accepted grammar is written down and tested instead of inherited from an interpreter. | `edge-static-map-pins-non-ascii-digits` |
| E5 trends-no-partial-success | A category whose topic read fails is dropped from a 200 (`database/trends.py:56-58`) | A store failure is a 500 with reason `trends_unreadable`. A category with no `id` field is still skipped: that is data, not a failure. | A reader can tell "no data" from "could not read". | `edge-trends-topics-unreadable` (pending) |
| E6 flags-list-elements | A list element of any type is passed through `str()` (`utils/omi_flags.py:66-68`) | Strings, integers, floats, booleans and null convert as Python does; a map or list inside `allow_uids`, `deny_uids` or `surfaces` fails the refresh and the held snapshot is kept | No rule can match a uid that is the printed form of a container. | `edge-flags-nested-list-element` (pending) |
| E7 static-map-png-bytes | The body is Pillow's PNG encoding | The body is Go's `image/png` encoding of the same pixels | Not a behaviour change: no client depends on the compressed bytes. Declared so the oracle compares decoded pixels (request `requests/harness-binary-bodies.md`) instead of an allowlist. | `edge-static-map-one-pin-dark` (pending) |
| E8 json-error-position | A body that is not JSON is a 422 whose `loc` is `["body", <offset>]` and whose `ctx.error` is the Python parser's message (FastAPI) | The same status, `type` `json_invalid` and `msg`; the offset is Go's decoder's and there is no `ctx` (`apix.BadJSON`) | Not chosen for health: two parsers do not stop at the same byte or word their errors alike. Declared so the oracle compares status, `type` and `loc[0]` instead of an allowlist. | `edge-proactivity-outcome-body-not-json` (pending) |
| E9 static-map-render-is-png | The provider is asked for `format=png`; whatever image Pillow can open is drawn on and served (`utils/static_map.py:252`) | A render that is not a PNG is refused: 502, reason `map_render_invalid`, nothing cached | The response is declared `image/png`; Go serves one or says the render failed. The provider has no reason to answer a PNG request with another format. | `edge-static-map-render-is-not-a-png` (pending) |

## Rules the corpus covers

The ids cases name in `rules`, for `parity/units.json`. Each rule's Go test is in the package
READMEs; the cases are in `ORACLE.md`.

| Id | Rule |
| --- | --- |
| `edge.health` | `GET` and `HEAD /v1/health` answer 200 `{"status":"ok"}` with no credentials |
| `edge.auth.required` | a user route with no or a malformed bearer token is a 401, decided before its parameters are validated |
| `edge.retired.gone` | each retired contract answers the one 410 with `Cache-Control: no-store` and never reads a body |
| `edge.retired.query` | a retired route still refuses a declared integer parameter that is not one |
| `edge.feed.stub`, `edge.feed.query` | the feed is disabled and empty with the server's time; `limit` and `cursor` are validated |
| `edge.outcome.ack`, `edge.outcome.body`, `edge.outcome.path` | an outcome is acknowledged and nothing is recorded; the body is validated as FastAPI validates it; the item id is one path segment |
| `edge.flags.resolve`, `edge.flags.headers` | the surface's flags in key order with the store version; platform and build come from headers sent once |
| `edge.flags.surface` | a missing or unknown surface is a 422 |
| `edge.flags.unconfigured`, `edge.flags.empty`, `edge.flags.unreadable` | no store, an empty store and an unreadable store each have their answer |
| `edge.map.query`, `edge.map.pins`, `edge.map.fit` | parameters are a 422, malformed pins a 400, pins that do not fit a 502 with no provider call |
| `edge.map.render`, `edge.map.cache`, `edge.map.provider` | a miss is one provider call and a drawn PNG; a hit is none; a provider failure is a 502 and is not cached |
| `edge.trends.list`, `edge.trends.skip` | known categories with their topics, most mentioned first; a category with no id is skipped |
| `edge.metrics.auth`, `edge.metrics.exposition` | only the configured secret is accepted; the exposition is Prometheus text |
| `openapi` | marks the two cases written from the OpenAPI operation alone |
| `D1`, `D7`, `E2` to `E9` | the departures below, by id |

## Subtract list (not ported)

| Python | Evidence |
| --- | --- |
| `backend/routers/episodes.py` | Excluded by the brief: the Episodes engine is being deleted (Multica SCA-5535); the file's own docstring says no route reads or writes episode state. |
| `save_trends` (`backend/database/trends.py:63-85`) | Zero callers: `git grep -n save_trends origin/main -- backend ':!backend/tests'` returns only its definition and a comment. The `trends` collection has no writer in the tree. |
| The second `except ValueError` branch and its detail `Invalid static map parameters` (`backend/routers/static_map.py:46-48`) | Unreachable: `parse_pins` raises only `MalformedPinsError`, which the first branch catches. |
| `backend/config/proactivity_v2.py` other than `utc_now`, and `ProactivityFeedItem` / `ProactivityTarget` (`backend/models/proactivity.py:14-32`) | The feed always returns `items: []` (`routers/proactivity.py:43`); the producer registry, budget policy and item model are not reachable from either route. |
| `resolve`, `admits_shared_capture_receipts`, `admits_chunk_diagnostics`, `in_superwall_paywall_layer`, `admits_everyone` (`backend/utils/omi_flags.py:112-230`) and every write path in `backend/database/omi_flags.py:106-231` | Server-side flag reads belong to the units that ask them, and the writer is an operator tool; `GET /v1/flags` uses only `resolve_surface`. |
| `other` and `metrics` on the `workers` and `realtime` roles | Those roles are not `cmd/apid`; the server's own `/healthz` and `/readyz` cover them (§2). |

## Decision

**Shape A (chosen): one flat API family, one adapter.**

```
internal/api/edge/
  unit.go        Unit(p Ports) apix.Unit
  routes.go      the 16 apix.Route values, each with its full Policy
  ports.go       FlagStore, TrendStore, MapCache, MapRenderer, Exposition; Config
  handlers.go    one thin function per route group: decode, rules, ports, encode
  staticmap.go   the cache-and-lock sequence for route 3 (the only multi-step handler)
  wire.go        unexported JSON structs, decode and encode
  reasons.go     the closed Reason set and Reasons()
  hash.go        sha1 rollout bucket, sha256 cache key, the metrics route's verifier
  README.md      each rule with its test
  rules/         pure decisions: pins, frame, flags, trends, query and body validation, time format
internal/adapters/edgestore/
  flags.go       FlagStore over docstore global reads and redisx, holding the snapshot
  trends.go      TrendStore over docstore global reads
  mapcache.go    MapCache over redisx
  maps.go        MapRenderer over its own http.Client; pins.go draws the dots
  metrics.go     Exposition over the registry handed in by the mount file
cmd/apid/mount_edge.go     reads b.Env, builds the adapters, returns edge.Unit(...)
cmd/parityd/unit_edge.go   registers the unit with the harness (not written: cmd/parityd does not exist yet)
```

Types: domain values live in `rules` (`Pin`, `Frame`, `FlagRule`, `FlagSnapshot`, `Resolved`, `TrendCategory`, `TrendTopic`) because the family and the adapter both need them and `rules` imports nothing. Every port method takes `apix.Call` first. The hashes sit in the family root because `rules` may not import `crypto/*`; each rule takes the hash result as a value (`Evaluate(rule, uid, platform, bucket)`), which keeps the decision a table test.

The static-map sequence is in the family, not the adapter, so the order "check the fit, read cache, take lock, re-read, render, write, release" is visible; it is tested with in-test ports, and the adapter's cache and lock are tested on a real Redis; drawing the pins is in the adapter because it is part of the provider seam, as in Python ("swapping the provider means changing this module only", `utils/static_map.py:7-8`).

**Shape B (rejected): one sub-package per router** (`edge/flags`, `edge/staticmap`, `edge/trends`, …), each with its own ports and unit. It isolates the two routes with real logic, but it turns one unit into five packages with five READMEs and five registrations, contradicts "one unit, one directory" (§1), and gives later lanes a reference that is larger than most of the units they will port.

Alternatives considered for the flags snapshot: a background poller (rejected: work that outlives a request, and a goroutine the server must own), and reading the store on every request (rejected: 1 + N Firestore reads per flags call instead of one read per process per minute).

Requests to shared owners, each a file under `requests/`:

| File | To | Until it is answered |
| --- | --- | --- |
| `docstore-global-reads.md` | captain | `GET /v1/trends` is a 500 when a category exists |
| `apid-flag-store.md` | captain | the unit does not mount where a flag project is configured |
| `apid-metrics-registry.md` | captain | `GET /metrics` is a 500 for a caller holding the secret |
| `apix-output-reason.md` | `gp-01-apix` | every 200 is counted `ok`: the degraded-flags and paid-render reasons are computed and dropped |
| `apix-raw-body.md` | `gp-01-apix` | the PNG and the metrics text go through `Output.Stream` |
| `apix-header-values.md` | `gp-01-apix` | a repeated `X-App-Platform` or `X-App-Build` may be read where Python ignores it |
| `harness-binary-bodies.md`, `harness-case-config.md` | `wave0-cloud-harness` | 17 cases wait under `pending-cases/` |
| `retired-route-manifest-rate-limits.md` | captain | `CheckPolicies` will report the retired routes |
| `lint-sha1-rollout-bucket.md` | captain | `make lint` reports G401 and G505 on `internal/api/edge/hash.go`, the PostHog-compatible rollout bucket |

ETA: 9 hours (rules 2, adapters 3, handlers and shell wiring 2, oracle corpus and documents 2), of which the shell wiring and the recorded oracle wait on `go-port/integration`.
