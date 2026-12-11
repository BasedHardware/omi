DESIGN: Classify the 45 routes of `backend/routers/apps.py` that Slice 1 does not port. Nine go to Slice 2a, a Direct Go port of owner-fenced writes: reviews, enable and disable, visibility, delete, thumbnails and the own-persona read. Twenty-five go to Slice 2b, which waits for an Opus gate: money, credentials, plugin transport, identity migration and admin moderation. Eleven stay in Python permanently because they call an LLM or feed an LLM flow. Slice 2a is designed here to build depth. Slice 2b is designed to the depth of its invariants and its crash and race table, and nothing in it is built before the gate.

Design only: this commit holds no Go or Python code. Python read at `origin/main` `eac3c43b5b1de4b8f2b3f047804f960d047016b7`, and every `path:line` below is at that commit. Slice 1 ([DESIGN.md](DESIGN.md)) cites `85a89e28c9e`. Between the two commits `backend/routers/apps.py` gained one import line (`:59`) and two lines in `add_mcp_server` (`:2239-2240`). A Slice 1 line number therefore reads +1 here from `:59`, and +3 from `:2239`. Unit `apps-catalog`, lane `gp-17-appscatalog`, the same Go packages as Slice 1 (`internal/api/appscatalog`, `internal/adapters/appsstore`).

SECURITY-FINDING: count=13 (redacted — see private tracker SCA-8351)

What I could not read: production values of `BUCKET_PLUGINS_LOGOS`, `BUCKET_APP_THUMBNAILS`, `OMI_PLUGIN_TRANSPORT_JSON`, `MARKETPLACE_APP_REVIEWERS` and `APP_ICON_GENERATION_ENABLED`. I also could not read the rate of each route, the number of `plugins_data/*/reviews` documents, or the Stripe account's product, price and payment-link counts. This lane has no production access.

## Counting

`backend/routers/apps.py` has 61 route decorators on 60 handlers. `GET` and `HEAD /v1/apps/{app_id}/backup-audio/{conversation_id}` share one handler (`:1411-1417`). Slice 1 ports 15 handlers (15 decorators). That leaves **45 routes (46 decorators)**: 9 in 2a, 25 in 2b (26 decorators) and 11 that stay in Python. No route in `apps.py` touches favorites, so the brief's "favorites" has nothing to port in this file.

Auth classes, as in Slice 1:

- **user**: `get_current_user_uid` (`AuthFirebaseUser`, `AuthAdminKeyUID`).
- **admin**: a `secret_key` header checked by `has_valid_admin_key` (`AuthAdminKey`).
- **plugin**: the plugin capability bearer (`AuthSignedToken`).
- **state**: a single-use server-issued OAuth state and no user credential.
- **user+RL**: the user class behind `with_rate_limit`.

Cost columns: **F r/w** is Firestore document reads and writes, **R** is Redis commands, and **X** is an external effect (push, GCS, Stripe, outbound HTTP or LLM). C is a cache hit and M a cache miss.

## Route inventory: all 45

### Slice 2a: Direct (9 routes)

| # | Method, path | Python | Auth | Effect | Python cost per call | Go cost per call |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `POST /v1/apps/review` | `:1491-1527` | user | upsert own review; push to owner when text | F 0r(C)/1r(M) + 1r tester when private and not owner; 1w. R 1 GET projection (+1 SETEX on M), 1 GET reviews, 1 EVAL. X 1 push | F 3r (tenant marker, app, and the creator's marker read inside the transaction) + 1r tester when the rule needs it; 1w, all in one fenced transaction. R 1 `PING` (preflight, before the transaction), 1 EVAL. X 1 push |
| 2 | `PATCH /v1/apps/{app_id}/review` | `:1530-1568` | user | edit own existing review; push when text | same as 1 | F as 1. R 1 `GET plugins:{app_id}:reviews` (preflight, before the transaction; an absent entry is `404` before any write), 1 EVAL, which also refuses when no entry exists. X 1 push |
| 3 | `PATCH /v1/apps/{app_id}/review/reply` | `:1571-1607` | user | owner sets `response` on one review; push to reviewer | F 0/1r app; 1w. R 1-2 GET, 1 EVAL. X 1 push | F 3r, 1w (fenced). R 1 `GET plugins:{app_id}:reviews` (preflight, before the transaction, and the entry for the Firestore copy), 1 EVAL. X 1 push |
| 4 | `PATCH /v1/apps/{app_id}/change-visibility` | `:1617-1640` | user | owner flips `private`; an MCP app going public returns to review | F 0/1r; 1w. R 1 GET, 1-3 DEL, 1-2 PUBLISH | F 2r, 1w (fenced). R 1 DEL projection; when approved 1 DEL + 1 PUBLISH catalog; when popular and MCP 1 DEL + 1 PUBLISH popular |
| 5 | `DELETE /v1/apps/{app_id}` | `:1359-1370` | user | owner deletes the app document | F 0/1r; 1 delete. R 1 GET, 1-2 DEL, 0-1 PUBLISH | F 2r, 1 delete (fenced). R 1 DEL projection; when approved 1 DEL + 1 PUBLISH |
| 6 | `POST /v1/apps/enable` | `:2533-2658` | user | SADD enabled set; INCR install counter on first enable by a counted user; outbound setup probe | F 0/1r app + 0-2r tester. R 1 GET projection, 0-1 GET entitlement, 1 SADD, 0-1 INCR. X 0-1 HTTP GET (pinned), 1 product event | F 2r + 1r tester when needed (one fenced read). R 0-1 GET entitlement, 1 SADD, 0-1 INCR. X 0-1 HTTP GET (`safehttp`), 1 product event |
| 7 | `POST /v1/apps/disable` | `:2661-2676` | user | SREM enabled set; DECR on removal by a counted user | R 3-4. F 0/1r app + 0-1r tester. X 1 product event | R 1 SREM (reply gives the removal count); only when it is 1: F 1r app + 0-1r tester, R 0-1 DECR. X 1 product event |
| 8 | `GET /v1/personas` | `:1147-1160` | user | read own persona (full `App`, including prompts) | F 1 query (limit 1) | F 1 marker + 1 query (limit 1), fenced read |
| 9 | `POST /v1/app/thumbnails` | `:2777-2807` | user | upload one public image (≤ 10 MiB part, `utils/multipart.py:22`) | X 1 GCS write + temp file | X 1 GCS write from memory, `Content-Type: image/jpeg` fixed, no temp file |

### Slice 2b: Opus-gated (25 routes, 26 decorators)

| # | Method, path | Python | Auth | Gate class | Effect |
| --- | --- | --- | --- | --- | --- |
| 10 | `POST /v1/apps` | `:942-1014` | user | money | logo upload, Firestore create, Stripe product, price and payment link (`utils/apps.py:781-841`), chat-tools manifest fetch (`:526-572`) |
| 11 | `PATCH /v1/apps/{app_id}` | `:1224-1296` | user | money | logo replace, owner update, Stripe price and link rotation, manifest fetch, re-enable health checks (`utils/apps.py:186-277`), webhook-health clear |
| 12 | `POST /v1/apps/{app_id}/refresh-manifest` | `:1299-1356` | user | external URL | fetches a developer manifest and rewrites `chat_tools` endpoints that the chat runtime later calls |
| 13 | `POST /v1/apps/migrate-owner` | `:2023-2068` | user | identity | verifies a second Firebase ID token, reassigns app ownership, starts memory migration and persona regeneration (`:2063-2066`, `:2071-2095`) |
| 14 | `POST /v1/apps/mcp` | `:2124-2279` | user | credentials | OAuth discovery and dynamic client registration, single-use state, PKCE, Firestore create holding client credentials |
| 15 | `GET /v1/apps/mcp/callback` | `:2282-2389` | state | credentials | GETDEL state, token exchange, tool discovery, transactional commit (`database/apps.py:299-340`), auto-enable, HTML response |
| 16 | `POST /v1/apps/{app_id}/mcp/authorize` | `:2392-2432` | user | credentials | new state and PKCE verifier (field-path update, `database/apps.py:258-270`) |
| 17 | `POST /v1/apps/{app_id}/mcp/refresh` | `:2435-2493` | user | credentials | tool rediscovery, token refresh, review re-entry (`:233-242`) |
| 18 | `GET`, `HEAD /v1/apps/{app_id}/backup-audio/{conversation_id}` | `:1411-1417` | plugin | plugin transport | conversation audio manifest for a signed plugin bearer (`utils/plugin_backup_audio.py:16-32`) |
| 19 | `POST /v1/apps/{app_id}/zapier-connection` | `:1427-1466` | plugin | plugin transport | exchanges a one-use launch grant (SET NX nonce) for a connection token |
| 20 | `POST /v1/apps/{app_id}/keys` | `:2831-2846` | user | credentials | mints an app API key; the raw secret is returned once and the sha256 is stored |
| 21 | `GET /v1/apps/{app_id}/keys` | `:2849-2859` | user | credentials | lists key metadata, never the hash |
| 22 | `DELETE /v1/apps/{app_id}/keys/{key_id}` | `:2862-2876` | user | credentials | revokes one key; 404 when nothing was removed |
| 23 | `POST /v1/apps/tester` | `:2682-2693` | admin | moderation | replaces `testers/{uid}` |
| 24 | `POST /v1/apps/tester/access` | `:2696-2705` | admin | moderation | ArrayUnion one app into `testers/{uid}.apps` |
| 25 | `DELETE /v1/apps/tester/access` | `:2708-2717` | admin | moderation | ArrayRemove one app |
| 26 | `GET /v1/apps/public/unapproved` | `:2727-2731` | admin | moderation | review queue, credentials redacted |
| 27 | `PATCH /v1/apps/{app_id}/popular` | `:2734-2741` | admin | moderation | set `is_popular`, invalidate popular |
| 28 | `POST /v1/apps/{app_id}/approve` | `:2744-2757` | admin | moderation | `approved=true, status=approved`, invalidate, push |
| 29 | `POST /v1/apps/{app_id}/reject` | `:2760-2774` | admin | moderation | `approved=false, status=rejected`, invalidate, push |
| 30 | `DELETE /v1/personas/{persona_id}` | `:2810-2818` | admin | moderation | delete persona document |
| 31 | `GET /v1/personas/{persona_id}` | `:2821-2828` | admin | moderation | personas by username, redacted |
| 32 | `GET /v1/summary-app-ids` | `:2884-2892` | admin | moderation | SMEMBERS `conversation_summary_app_ids` |
| 33 | `POST /v1/summary-app-ids/{app_id}` | `:2895-2905` | admin | moderation | SADD to the set that every user's conversation processing reads |
| 34 | `DELETE /v1/summary-app-ids/{app_id}` | `:2908-2918` | admin | moderation | SREM; 404 when absent |

### Stays in Python permanently (11 routes)

Each of these calls an LLM in the request, or belongs to a flow whose other steps do. Each also passes `require_generated_compute` and the chat quota. The generated-compute and quota gates, the per-feature usage tracking (`track_usage`) and the model clients are Python-only, and no Go lane ports them.

| # | Method, path | Python | Auth | LLM call |
| --- | --- | --- | --- | --- |
| 35 | `POST /v1/app/generate-description` | `:1729-1746` | user | `generate_description` `:1743` |
| 36 | `POST /v1/app/generate-description-emoji` | `:1749-1769` | user | `generate_description_and_emoji` `:1768` |
| 37 | `GET /v1/app/generate-prompts` | `:1777-1831` | user+RL (`apps:generate_prompts`) | `get_llm('app_integration').ainvoke` `:1812` |
| 38 | `POST /v1/app/generate` | `:1834-1881` | user | `generate_app_from_prompt` `:1864` |
| 39 | `POST /v1/app/generate-icon` | `:1884-1935` | user | `generate_app_icon` `:1922` (image gateway; off unless `APP_ICON_GENERATION_ENABLED`, `:1910-1914`) |
| 40 | `POST /v1/personas` | `:1017-1060` | user | `generate_persona_prompt` `:1043` (`utils/apps.py:934`), `generate_persona_desc` `:1044` (`utils/apps.py:1027`) |
| 41 | `PATCH /v1/personas/{persona_id}` | `:1063-1144` | user | conditional on the body: `generate_persona_desc` `:1119`, `generate_persona_prompt` `:1127`. A route cannot be split by body at the gateway, so the whole route stays |
| 42 | `POST /v1/user/persona` | `:1163-1221` | user | `generate_persona_prompt` `:1208` on create |
| 43 | `GET /v1/personas/twitter/initial-message` | `:2009-2020` | user+RL (`apps:twitter_initial_message`) | `generate_persona_intro_message` `:2018` |
| 44 | `GET /v1/personas/twitter/verify-ownership` | `:1976-2006` | user | through `upsert_persona_from_twitter_profile`: `generate_twitter_persona_prompt` (`utils/social.py:203-205`) |
| 45 | `GET /v1/personas/twitter/profile` | `:1943-1973` | user | no LLM itself. It shares the paid social-API client and the persona lookups with routes 43 and 44, and porting one step of a three-step flow buys nothing |

Route 13 is in 2b, not here: its LLM step (`update_omi_persona_connected_accounts`, `:2071-2095`) runs in the background after the response. It can be handed to Python through a queue (request `slice2-python-handoff`). Until that queue exists, route 13 stays on Python.

## Python behaviour being replaced (2a)

**App lookup for every write.** `get_available_app_by_id` (`utils/apps.py:561-573`) reads the Redis projection `apps:projection:v2:{id}` (600 s, `database/redis_db.py:200-213`) or, on a miss, the document, and then applies `_app_is_available` (`utils/apps.py:550-558`). The rule is creator not deleting, then owner, then MCP (approved and not private), then not private or the viewer is a tester. It returns the redacted dict. Writes that change the app delete the projection afterwards.

**Reviews.** There are two stores. `plugins_data/{app_id}/reviews/{uid}` is written with `set` (`database/apps.py:429-431`). The Redis read model is `plugins:{app_id}:reviews`, a JSON object keyed by reviewer uid, merged atomically by a Lua script with no TTL and no rebuild from Firestore (`database/redis_db.py:316-337`). `set_app_review` clamps `score` to [0, 5] before both writes (`utils/apps.py:679-684`, `:322-330`). No route serves from the Firestore copy; slice 1's reviews route and detail read Redis. `rating_avg` and `rating_count` are computed on read from the map; no aggregate is stored. A new review keeps the old `response` and `responded_at` (`routers/apps.py:1504-1514`). An edit keeps `rated_at`, the old `username` when none is sent, and the response (`:1542-1555`). A reply rewrites the whole entry with `response` and `responded_at` (`:1590-1596`). Pushes: `send_new_app_review_notification` to the owner when the review has text (`:1518-1525`, `:1559-1566`), and `send_app_review_reply_notification` to the reviewer (`:1599-1605`).

**Visibility** (`:1617-1640`). Owner only. An MCP app going from private to public writes `private=false, approved=false, status=under-review` in one update (`:1625-1628`). Otherwise `update({'private': p})` (`database/apps.py:364-371`). The route then invalidates the catalog when the app was approved, the popular list when it is popular and has MCP, and the projection.

**Delete** (`:1359-1370`). Owner only. It deletes the document (`database/apps.py:359-361`) and invalidates the catalog when the app was approved, and the projection.

**Enable** (`:2533-2658`). It refuses:

- a missing or unavailable app (404);
- `disabled` (400, with a message chosen by owner or non-owner, `:2515-2530`);
- private, not the owner and not a tester (403);
- paid and not entitled (403). Entitled means `users:{uid}:paid_apps:{app_id}` exists or the viewer is a marketplace reviewer (`utils/apps.py:844-847`).

For an app that works externally and has `setup_completed_url`, it builds the URL: signed by the plugin transport when the app is registered in `OMI_PLUGIN_TRANSPORT_JSON` (`utils/plugin_transport.py:136-140`), else `?uid=`. It probes the URL through the public-address guard with pinned addresses and no redirects (`:2561-2647`) and requires a 200 with a JSON object whose `is_setup_completed` is truthy (`:2501-2512`).

It then does `SADD users:{uid}:enabled_plugins` (`database/redis_db.py:373-375`). When the add was new, the app is not private, the viewer is not the owner and not a tester, it does `INCR plugins:{id}:installs`. Finally it records the product event `app_enabled` with `op=enable`.

**Disable** (`:2661-2676`). It removes the app from the enabled set, reads the app, and when the app is public, not owned and the viewer is not a tester, DECRs. Then the product event. An app that is not enabled is 404. An app made private after install can still be disabled (`:2663-2664`).

**Own persona** (`:1147-1160`): `plugins_data where uid == me and capabilities array_contains persona limit 1` (`database/apps.py:542-552`, via `utils/apps.py:920-924`). A malformed document is 404 (`:196-202`).

**Thumbnail** (`:2777-2807`). A new ULID id, then the bytes written to `_temp/thumbnails/{id}.jpg` and uploaded to `BUCKET_APP_THUMBNAILS/{id}.jpg` with `public, no-cache` (`utils/other/storage.py:2463-2469`). The response is the public URL and the id. An app references thumbnails by id through `PATCH /v1/apps` (`models/app.py:384`).

## Slice 2a design

### Visibility rule for acting on an app

Slice 1's `rules.Decide` gains one surface, **`SurfaceActOn`**. It is the first step of `SurfaceDetail` without the `NotFound`/`Forbidden` split: Listed exactly when `_app_is_available` holds (`utils/apps.py:550-558`). Every 2a route decides admissibility with it and then applies its own route check (owner-only, not-owner, private/tester, paid). Admissibility stays in one place: a change to the rule changes one switch arm and its corpus cases, and no handler.

### Ownership and the deletion fence

Every 2a user write runs under the shell's deletion gate (`GateEnforced`) and in one `docstore.Fenced` transaction for the tenant. The transaction:

1. reads the tenant's marker (the fence);
2. reads `plugins_data/{app_id}` from Firestore;
3. reads the creator's marker in the same transaction (request `slice2-fenced-plugins-writes`), unless the creator is the tenant;
4. reads `testers/{tenant}` when the rule needs it;
5. decides with `SurfaceActOn` and the route check;
6. writes.

Account-deletion purge writes the creator's marker before it deletes the creator's apps (`database/user_data_deletion.py:134-145`). A write that reads the creator's marker inside the transaction therefore either commits before the marker exists or reads it and is refused (`404 App not found`). The fence decides admission only. Erasure coverage for every key 2a writes is a gate item in SCA-8351.

The projection `apps:projection:v2:{id}` is **deleted** after every committed write that changes the app (visibility, delete), as Python does. Go never writes it: Slice 1 detail reads the document, and Python's readers refill it from the document.

### Reviews (routes 1-3)

- **Firestore** (record): inside the fenced transaction, `Set` of `plugins_data/{app_id}/reviews/{reviewer}` with the entry Python would write, score clamped.
- **Redis** (read model): after commit, one `EVAL` of a field-scoped merge script on `plugins:{app_id}:reviews`:
  - review (1): set `score, review, username, rated_at, uid` and keep the stored `response, responded_at`. The response no longer needs a separate GET (Python reads it first, `:1504`).
  - edit (2): refuse with `0` when the entry is absent (404 `Review not found`). Otherwise set `score, review, username (when sent), updated_at, uid` and keep `rated_at, response, responded_at`.
  - reply (3): refuse with `0` when the entry is absent (404). Otherwise set only `response, responded_at`.
- **Departure R1 (field-scoped merge).** Python builds the whole entry from a GET and writes it whole, so a reply and a concurrent edit by the reviewer can each drop the other's fields from the read model. Go merges only the fields the route owns, so both survive. The Firestore copy keeps Python's whole-entry `set`: no route serves from it.
- **Departure R2 (Redis down).** The Lua merge is strict in Python too (`set_app_review_cache` has no fail-open). Go refuses with `503 review_store_unavailable` **before** the fenced transaction when its Redis preflight fails. The preflight is `PING` for route 1 and `GET plugins:{app_id}:reviews` for routes 2 and 3, whose reply also answers `404 review_not_found` before any write. When the EVAL fails after the commit, the answer is `503`, and a retry rewrites both stores with the same content (idempotent per reviewer).
- **Push.** One `Notify` call through the shared port (request `slice2-notify-port`) after both writes, with Python's titles and bodies (`utils/notifications.py:632-654`). A failed push does not fail the route, as in Python, where the senders log and return.
- `rating_avg` and the weighted rank are computed on read (Slice 1). No counter is written, so concurrent reviews cannot make an average drift.

### Visibility and delete (routes 4-5)

- Fenced transaction: owner check, then `Update` (4) or `Delete` (5). The MCP review re-entry for 4 is one `Update` of `{private:false, approved:false, status:"under-review"}` (`_MCP_PUBLICATION_REVIEW`, `:192`).
- After commit:
  - `DEL apps:projection:v2:{id}`;
  - when the app was approved: `DEL cache:<b64(get_public_approved_apps_data:v2)>` and `PUBLISH cache_invalidation` with Python's payload (`utils/apps.py:611-619`; `database/redis_pubsub.py`), so Python instances drop their 30 s copy within about 1 s;
  - for 4, when the app is popular and has MCP: the same for the popular key (`utils/apps.py:363-377`);
  - Go's own 30 s snapshot (Slice 1) is dropped in the replica that wrote. The other Go replicas keep Slice 1's 30 s bound.
- Delete is one `Delete` of `plugins_data/{app_id}` in the fenced transaction, followed by the invalidations above.

### Enable and disable (routes 6-7)

- **Enable.**
  - A fenced read (tenant marker, app, creator marker, tester when the rule needs it).
  - The checks in Python's order, so the first failing reason matches, and the entitlement `GET`.
  - When the app works externally with `setup_completed_url`, the probe through `internal/platform/safehttp`: public addresses only, the pinned address with the original Host and SNI, no redirects, every resolved address tried. Python's three answers are kept: `422` invalid endpoint, `503` unavailable or non-200, `400` incomplete with the setup-UI message.
  - **Plugin-transport signing is not built in 2a.** As in Slice 1, `ConfigFrom` refuses a non-empty `OMI_PLUGIN_TRANSPORT_JSON`, so the unit does not mount where Python would sign the URL.
  - Then `SADD` and, only when the reply is `1` and the counted condition holds (not private, not owner, not tester), `INCR`.
- **Disable.** `SREM` first. The reply decides: `0` is 404 `App not found`, as Python answers when the app is not enabled. On `1`: read the app document (global read, no transaction) and the tester fact, then `DECR` when the counted condition holds. When the app is gone or malformed, no DECR, as in Python (`:2667-2672`).
- **Product event.** `app_enabled` with `op` through the shared telemetry sink (request `slice2-product-events`). A failed event is logged and does not fail the route, as in Python.
- **The install counter is a display value.** Slice 1 floors it at zero on read (`database/redis_db.py:431-441`). Go moves it only on the membership change reported by the same Redis reply.

### Own persona and thumbnails (routes 8-9)

- 8: a `FencedRead` with the tenant marker and the query `uid == tenant`, `capabilities array_contains persona`, limit 1. A malformed document is 404, as is a document whose `uid` differs. The response is the unreduced `App` (the owner's own prompts), with the same serialisation rules as Slice 1 detail (sorted sets, rule `set-order`).
- 9: the body is limited to the 10 MiB part. A new ULID; one public object write through the shared upload port (request `slice2-object-upload`) to `{BUCKET_APP_THUMBNAILS}/{id}.jpg` with `Content-Type: image/jpeg` (a fixed value; the client's part header is never used) and `Cache-Control: public, no-cache`, from memory, no temp file. The response is `{thumbnail_url, thumbnail_id}` with Python's URL form (`utils/other/storage.py:2472-2477`, the same helper as Slice 1 detail). `ConfigFrom` refuses an empty bucket for this route.

### Staging gate

- Erasure coverage for every key 2a writes is a gate item in SCA-8351. Routes 1-3 and 5-7 do not stage or cut over before that item is closed.
- Slice 2a staging also waits on the gate items in SCA-8351 that touch routes 1-9.

### Policies (first stated in Go)

None of the nine is in `backend/route_policy_manifest.yaml`. Each `Policy`:

- `Auth`: `AuthFirebaseUser` and `AuthAdminKeyUID`.
- `Deletion`: `GateEnforced`.
- `RateLimit`: `NoRateLimit()`, as Python.
- `Timeout`: `TimeoutDefault`, except route 6: its probe needs the outbound budget, so `TimeoutExternal` (request `slice2-route-policy`).
- `MaxBodyBytes`: JSON body for 1-3; none for 4-8; 10 MiB multipart for 9.
- `Surface`: `SurfaceFirstPartyApp`.
- `DataDomain`: `DomainApps`.

Each route declares its reasons once: `app_not_found`, `not_owner`, `own_app_review`, `review_not_found`, `review_store_unavailable`, `app_disabled`, `payment_required`, `setup_*`, `counters_unavailable`, `upload_unavailable`.

## Slice 2b: invariants the Opus gate must accept

Nothing here is built before the gate. The gate reviews these invariants together with the gate items in SCA-8351. Slice 2a staging also waits on the gate items in SCA-8351 that touch routes 1-9.

### Money (routes 10-11)

- **M1. One writer of the entitlement.** `users:{uid}:paid_apps:{app_id}` (TTL from the subscription period plus a one-day grace, `utils/apps.py:856-864`) is written only by the Stripe webhook in `backend/routers/payment.py` (`:1955`, `:2465`). No apps route writes or extends it. Go's apps unit reads it (2a enable, Slice 1 detail) and never writes it.
- **M2. Stripe object creation is idempotent.** Product, price and payment link carry a Stripe `Idempotency-Key` derived from `(app_id, price_cents, plan, app document update_time)`. A retry of the same request, or two replicas handling the same update, makes at most one set of objects.
- **M3. Link ids are committed with CAS.** `payment_product_id`, `payment_price_id`, `payment_link_id` and `payment_link` are written by `UpdateAtVersion` on the version read before the Stripe calls. On a conflict Go re-reads the document and deactivates the Stripe objects its attempt created. The document holds only the ids of the committed attempt.
- **M4. The destination account is decided once.** The connected account (`transfer_data.destination`) is the creator's Stripe Connect account read at link creation (`utils/apps.py:816-828`). A link is created only with a non-empty destination; otherwise the route answers `409 payout_account_required` before any Stripe call.
- **M5. Price is validated before any write.** The price must be finite and positive, with at most two decimals, and `payment_plan == monthly_recurring`. Otherwise Go answers `422` before any Firestore or Stripe write. Every committed paid app carries a link.
- **M6. The payment link projection.** `?client_reference_id=uid_{uid}`, and hidden for Play builds (Slice 1). The webhook strips `uid_` (`payment.py:1922-1925`). The prefix is a contract between the two and changes in neither alone.

### Credentials (routes 14-17, 20-22)

- **K1. API keys.** The raw secret leaves the process once, in the create response. Only `sha256(hex)` is stored (`utils/apps.py:1189-1201`), and list never returns the hash (`database/apps.py:661-670`). Owner checks read the document inside the fenced transaction. Revocation is a `Delete` that reports whether a document was removed (`database/apps.py:673-683`).
- **K2. OAuth state.** It is single-use: `SETEX` at creation (`utils/mcp_client.py:881-895`) and `GETDEL` at consumption (`:897-910`). The callback trusts only `(app_id, uid)` from the state and re-checks `uid == owner` on the document (`routers/apps.py:2296-2300`).
- **K3. PKCE and token commit.** The callback commits in one transaction that compares and sets the stored `code_verifier`; a superseded callback is `409` and enables nothing. Authorize rotates only the verifier, by field path. Callback and refresh each write tokens in a transaction that re-reads the token map and writes only the fields that call obtained.
- **K4. Credentials never reach a response or a log.** `redact_app_credentials` (`models/app.py:44-62`) applies to every read that returns an app document, including the admin queue and persona lookups. No token, secret, OAuth state or PKCE value is logged (shell rule D6). The shell's access log records `GET /v1/apps/mcp/callback` by path only, with its query string (`code`, `state`) redacted.
- **K5. Every outbound call to a developer- or provider-controlled URL goes through `safehttp`** with pinned addresses, as `utils/mcp_client.py` does (`:50-72`, `:86-101`).

### Plugin transport (routes 18-19)

- **P1.** The signer and keyring come from `OMI_PLUGIN_TRANSPORT_JSON` (`utils/plugin_transport.py:39-55`, `:171-221`). Go verifies tokens only; it mints a token only where Python does (`setup_url`, `opaque_connection_token`).
- **P2. A launch grant is single-use.** `SET NX` on `nonce_key(claims)` with TTL equal to the token's remaining life (`routers/apps.py:1457-1465`). A Redis error is `503`, never accept.
- **P3. The token's subject is fenced.** `enforce_account_deletion_http_access(sub)` before any read (`:1445`; `utils/plugin_backup_audio.py:30`), and the app must still be available to and enabled by the subject (`:31-32`).

### Identity (route 13)

- **I1.** The source ID token is verified with revocation, its `uid` equals `old_id`, its provider is `anonymous`, and the user record is enabled and has no providers. Every failure is the same `403` (`:2035-2059`).
- **I2.** Each app moves in its own transaction, which writes `uid = new_id` only when the stored `uid == old_id`; its projection is deleted after that commit. A rerun moves only the apps still owned by `old_id`.
- **I3.** Memory migration and persona regeneration are handed to Python (request `slice2-python-handoff`) by an idempotency key `(old_id, new_id)`, after all ownership commits.

### Moderation (routes 23-34)

- **A1.** `AuthAdminKey` only. Every admin write logs `(route, target, admin principal)` as an audit line.
- **A2.** Approve and reject update `approved` and `status` together (`database/apps.py:373-376`), then invalidate the catalog and the projection, then push Python's text. A missing app is `404` before any write.
- **A3.** `popular` is an `Update` of an existing document. An unknown id is `404` and writes nothing.
- **A4.** Tester writes are full replacement (23), ArrayUnion (24) and ArrayRemove (25) on `testers/{uid}`, as Python. They need `testers` in the global transaction list (request `slice2-fenced-plugins-writes`).
- **A5.** `conversation_summary_app_ids` is read by every user's conversation processing. Go writes it only from routes 33 and 34, with `SADD`/`SREM` reply counts deciding the message and the 404.

## Implicit state

| State | Where | Writers | 2a in Go |
| --- | --- | --- | --- |
| App document | `plugins_data/{id}` | create, update, visibility, delete, MCP, admin, migrate, deletion purge | written only in a fenced transaction, owner read from the document |
| App projection cache | Redis `apps:projection:v2:{id}`, 600 s (`redis_db.py:197-213`) | refilled by Python readers; deleted by Python writers | deleted after each write; never written or read |
| Catalog snapshots | Redis `cache:<b64(...)>` 600 s and 1800 s, Python process copies 30 s, Go snapshots 30 s | deleted plus published by writers | deleted plus published after a write that changes the public or popular set |
| Reviews | Firestore `plugins_data/{id}/reviews/{uid}` (record); Redis `plugins:{id}:reviews` (read model, no TTL, no rebuild) | review routes; nothing else | Firestore in the fence, then a field-scoped Lua merge |
| Install counter | Redis `plugins:{id}:installs`, INCR/DECR, floored at 0 on read (`redis_db.py:431-441`) | enable and disable only | moved on the SADD/SREM reply |
| Enabled set | Redis `users:{uid}:enabled_plugins` | enable, disable, MCP callback (auto-enable, `routers/apps.py:2367`) | SADD and SREM |
| Paid entitlement | Redis `users:{uid}:paid_apps:{app}`, TTL | Stripe webhook only (`payment.py:1955`, `:2465`) | read only |
| Usernames | Redis `username:{name}:uid`, `uid:{uid}:usernames` | persona routes (Python-permanent) | untouched |
| MCP OAuth state | Redis `mcp_oauth_state:{token}`, SETEX and GETDEL | MCP routes (2b) | untouched |
| Plugin nonce | Redis `nonce_key(claims)`, SET NX EX | Zapier exchange (2b) | untouched |
| Manifest cache | Redis generic `manifest:{url}` (`utils/apps.py:1678-1684`) | create, update, refresh-manifest (2b) | untouched |
| Summary app set | Redis `conversation_summary_app_ids` | admin (2b) | untouched |
| Testers | Firestore `testers/{uid}` | admin (2b) | read only |
| App API keys | Firestore `plugins_data/{id}/api_keys/{key}` | keys routes (2b) | untouched |
| Stripe objects | Stripe product, price and payment link per app; ids on the app document | create and update (2b) | untouched |
| Logos, thumbnails | GCS `{BUCKET_PLUGINS_LOGOS}/{app_id}.png`, `{BUCKET_APP_THUMBNAILS}/{id}.jpg`, public | create, update, personas, thumbnails | thumbnails only, through the upload port, `Content-Type: image/jpeg` |
| Process temp files | `_temp/apps/{id}.png`, `_temp/thumbnails/{id}.jpg` | Python upload routes | none: Go uploads from memory |
| Product events | the telemetry sink | enable and disable | through the shared sink |

**Deletion and erasure.** Account deletion writes the creator's marker before it purges the creator's apps (`database/user_data_deletion.py:134-145`), and holds the marker throughout; the 2a fence reads it. The keys 2a writes are in the table above: the review document and its read-model entry, the enabled set, the install counter and the thumbnail object. Erasure coverage for every key 2a writes is a gate item in SCA-8351. Routes 1-3 and 5-7 depend on that gate item before staging or cutover. This slice does not change Python's erasure.

## Crash and race table (2a)

| Step or interleaving | Durable at that point | Who finishes | A retry sees | A concurrent account deletion sees |
| --- | --- | --- | --- | --- |
| Review: crash after the Firestore commit, before the Redis merge | review document; read model unchanged | nobody (no rebuild exists, as in Python) | the retry rewrites both stores with the same content | the reviewer's marker refuses the retry; erasure coverage for every key 2a writes is a gate item in SCA-8351. |
| Review: Redis down at the start | nothing | refused `503` before Firestore | the same until Redis answers | n/a |
| Two reviews by the same user at once | both commit; the last EVAL wins in Redis; Firestore keeps the last commit | both | either entry; Redis and Firestore can differ by order; only Redis is served | n/a |
| Review by A while the owner replies to A | each EVAL sets only its own fields (R1) | both | both the edit and the reply | n/a |
| Review while the creator starts account deletion | the creator's marker is written before the purge | the fenced transaction | `404` once the marker is read; or it committed before the marker | Erasure coverage for every key 2a writes is a gate item in SCA-8351. |
| Review while the reviewer starts account deletion | marker | the shell gate or the fence | the gate response | the transaction reads the marker and commits nothing |
| Visibility flip concurrent with an admin approve | Firestore serialises both transactions; the fields differ except for the MCP re-entry, whose transaction re-reads and decides on current fields | both | current fields | n/a |
| Visibility or delete: crash after commit, before the cache invalidation | new document; old catalog in Redis | catalog TTL (600 s or 1800 s); Python process copies 30 s; Go snapshots 30 s | the retry invalidates (delete is `404` on retry; the invalidation is lost, bounded by TTL as Python) | n/a |
| Delete concurrent with a review of the same app | the transaction that reads second sees the other's write | Firestore aborts the loser | a review after delete is `404`; a delete after review removes the app document | n/a |
| Enable twice at once by one user | one SADD returns 1 | the one with reply 1 | INCR once | n/a |
| Enable: crash between SADD and INCR | membership without count | nobody | counter low by one; a retry's SADD returns 0 (no second INCR) | n/a |
| Disable twice at once by one user | one SREM returns 1 | the one with reply 1 | DECR at most once | n/a |
| Disable: crash between SREM and DECR | removal without count | nobody | counter high by one; the retry is `404` | n/a |
| Enable: setup probe times out | nothing | refused `503` | the probe again | n/a |
| Enable while the creator starts deletion | marker | the fence | `404` | the app is not added |
| Thumbnail: crash after the upload, before the response | one unreferenced public object | nobody | a new id and a new object | the object is user-uploaded image content with no uid in its name; no document refers to it. Erasure coverage for every key 2a writes is a gate item in SCA-8351. |
| Any 2a write after the tenant's marker exists | none | the gate | the gate response | nothing is written |

## Crash and race table (2b, for the gate)

| Step | Durable at that point | Required Go behaviour |
| --- | --- | --- |
| Create: logo uploaded, a later step fails | orphan public logo object | validate before upload; the document names the object only in the commit that creates the app |
| Create: Firestore committed, Stripe product created, price call fails | app document without link fields; orphan product | M2 keys make the retry reuse the product; the document stays unpaid-visible until M3 commits; a reconciler lists products without a committed link |
| Update: price changed, new link created, CAS conflict | two links for one app | M3: the attempt that loses the CAS deactivates the link it created; the document holds only the committed link |
| Callback and authorize interleave | verifier rotated during the exchange | K3: the commit compares the verifier; a stale callback is `409` and enables nothing |
| Callback and refresh interleave | both hold tokens | K3: each transaction re-reads the token map and writes only its own fields; both sets of fields are kept |
| Zapier grant replayed in parallel | one SET NX wins | P2: the loser is `401 already used` |
| Migrate-owner crash mid-loop | some apps moved | I2: the CAS resumes from the unmoved apps; I3 runs after the last commit |
| Approve concurrent with an owner update | Firestore serialises | A2: the transaction writes only `approved` and `status` |

## Departures from Python (2a)

| Id | Python | Go | Why | Asserted by |
| --- | --- | --- | --- | --- |
| R1 field-scoped-review-merge | GET then a whole-entry EVAL per route (`:1504-1515`, `:1542-1556`, `:1590-1596`) | the EVAL sets only the route's fields | a reply and a reviewer edit no longer drop each other | Go test `TestReplyAndEditKeepEachOthersFields` (a concurrent pair cannot be recorded as one parity case) |
| R2 review-refuses-before-record | a Redis error after the Firestore set leaves the two stores apart (`utils/apps.py:679-684`) | a Redis preflight refuses before Firestore; a post-commit failure is `503` and an idempotent retry | the read model and the record diverge only on a crash, never on a known-down Redis | `apps-catalog-review-redis-down` |
| T1 thumbnail-no-temp | `_temp/thumbnails/{id}.jpg` on local disk (`:2792-2807`) | upload from memory | no disk state per request | `apps-catalog-thumbnail-upload` (URL shape only) |

D3, D4, D6, D9 and D10 apply as in Slice 1. 2a writes tenant data (a reviewer's review, the enabled set) and makes no paid call. Which of D1, D2, D5 and D7 the shell asserts for such writes is asked in `slice2-route-policy`.

## Parity corpus (2a)

There are 28 cases, each recorded against Python with the Slice 1 harness, the additions in [parity-harness-inputs.md](requests/parity-harness-inputs.md) and those in [slice2-parity-harness.md](requests/slice2-parity-harness.md):

- **Reviews (12).** New, edit and reply each in four states: own app, private app, missing review, review with text (push observed through the harness's notify sink).
- **Visibility (4).** Public to private (approved), private to public (MCP re-entry), a non-owner, a missing app.
- **Delete (3).** Owner, non-owner, approved (catalog key deleted).
- **Enable (5).** Free, paid and unentitled, paid and entitled, private by a non-tester, setup probe 200 with `{"is_setup_completed": true}` against the harness's probe stub.
- **Disable (2).** Enabled and counted, not enabled.
- **Own persona (1)** and **thumbnail (1)**, the thumbnail with the object store in fake mode.

Final Redis state is compared, including `plugins:{id}:installs`, `plugins:{id}:reviews` and the enabled set.

## Decision

1. **Port all write routes in one Go slice.** Rejected: money, credentials and moderation would ride with plain CRUD, and the routes that need the strongest review would get the least.
2. **Chosen: 2a Direct, 2b gated, LLM routes stay.** 2a extends Slice 1's ports:
   - `Catalog` gains `Act(ctx, call, appID, needTester) (App, ActFacts, error)`, the fenced read for the six checks;
   - a new `Writes` port: `Review`, `Reply`, `SetPrivate`, `Delete`, each one fenced transaction plus its Redis step;
   - `Installs`: `Enable`, `Disable`, each returning the transition;
   - `Effects`: `Notify`, `ProductEvent`, `PutThumbnail`, `ProbeSetup`.

   Layout: `internal/api/appscatalog/{writes,reviews,enable,thumbnails}.go`, `rules/{actOn,review}.go`, `internal/adapters/appsstore/{writes,installs,reviews_lua}.go`. The effects come from the shared ports named in `requests/`.

ETA for 2a: 16 hours (rules 2, fenced writes and Lua 5, enable and probe 3, handlers and wire 3, corpus 3). Slice 2b is not estimated until the gate rules on M1-M6, K1-K5, P1-P3, I1-I3 and A1-A5 and on the gate items in SCA-8351.

## Requests filed with this design

- [slice2-fenced-plugins-writes.md](requests/slice2-fenced-plugins-writes.md): `docstore` (fenced writes under `plugins_data`, an in-transaction foreign marker read, `plugins_data` and `testers` in the global list).
- [slice2-redisx-commands.md](requests/slice2-redisx-commands.md): `redisx` (`SAdd`, `SRem`, `Decr`, `EvalScript`, `Publish`).
- [slice2-notify-port.md](requests/slice2-notify-port.md): push notifications.
- [slice2-object-upload.md](requests/slice2-object-upload.md): public object upload.
- [slice2-product-events.md](requests/slice2-product-events.md): the product-event sink.
- [slice2-route-policy.md](requests/slice2-route-policy.md): policies, `TimeoutExternal`, auth classes for 2b.
- [slice2-python-handoff.md](requests/slice2-python-handoff.md): queued Python steps for route 13 (2b).
- [slice2-parity-harness.md](requests/slice2-parity-harness.md): fake sinks, a probe stub and a multipart body for the 2a corpus.
