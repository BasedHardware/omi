DESIGN: Port the read side of the apps marketplace (catalog lists, grouped catalog, search, app detail, reviews, tester check and the static option lists: 15 of the 61 routes in `backend/routers/apps.py`) to one Go API unit, with visibility decided by one exhaustive rule and an explicit staleness bound on the shared catalog cache.

Python read at `origin/main` `85a89e28c9e26e3a5c234d19191ebcbe0ccba88e`. Every `path:line` below is at that commit. Unit `apps-catalog`, lane `gp-17-appscatalog`. The unit's name is `apps-catalog` (corpus, documents, metrics); its Go packages are `internal/api/appscatalog` and `internal/adapters/appsstore`, and its mount file is `cmd/apid/mount_appscatalog.go`, because a Go package name has no hyphen.

What I could not read: production values of `MARKETPLACE_APP_REVIEWERS`, `OMI_PLUGIN_TRANSPORT_JSON`, `ANDROID_BILLING`, `ANDROID_PLAY_BILLING_MIN_BUILD`, `ANDROID_PLAY_BILLING_COHORT` (no production access in this lane), the size of `plugins_data` (the code comment at `backend/database/apps.py:145-147` says the approved public set is "3k+ documents"), and the number of documents in `account_deletions`.

## Route classification (all 61 decorators in `backend/routers/apps.py`)

Auth classes: **user** = `get_current_user_uid` (`AuthFirebaseUser`, `AuthAdminKeyUID`); **none** = no dependency; **admin** = `secret_key` header checked by `has_valid_admin_key` (`AuthAdminKey`); **plugin** = plugin capability bearer (`AuthSignedToken`).

| Line | Route | Class | Auth | This lane |
| --- | --- | --- | --- | --- |
| 610 | `GET /v1/apps` | read | user | **ported** |
| 622 | `GET /v1/apps/enabled` | read | user | **ported** |
| 628 | `GET /v2/apps` | read | none | **ported** |
| 705 | `GET /v2/apps/capability/{capability_id}/grouped` | read | none | **ported** |
| 781 | `GET /v2/apps/search` | read | user | **ported** |
| 915 | `GET /v1/approved-apps` | read | none | **ported** |
| 928 | `GET /v1/apps/popular` | read | user | **ported** |
| 941 | `POST /v1/apps` | write, payment (Stripe link), object upload | user | write lane |
| 1016 | `POST /v1/personas` | write, LLM, object upload | user | write lane |
| 1062 | `PATCH /v1/personas/{persona_id}` | write, LLM | user | write lane |
| 1146 | `GET /v1/personas` | read (own persona) | user | persona lane: the response is the unreduced `App` with prompts; it belongs with the persona writes |
| 1162 | `POST /v1/user/persona` | write, LLM | user | write lane |
| 1223 | `PATCH /v1/apps/{app_id}` | write, payment, external health checks | user | write lane |
| 1298 | `POST /v1/apps/{app_id}/refresh-manifest` | write, external fetch | user | write lane |
| 1358 | `DELETE /v1/apps/{app_id}` | write | user | write lane |
| 1372 | `GET /v1/apps/{app_id}` | read | user | **ported** |
| 1410, 1411 | `GET`, `HEAD /v1/apps/{app_id}/backup-audio/{conversation_id}` | read of tenant audio | plugin | plugin-transport lane (data domain `sync_audio`) |
| 1426 | `POST /v1/apps/{app_id}/zapier-connection` | webhook-management, credentials | plugin | plugin-transport lane |
| 1468 | `GET /v1/app-categories` | read, static | none | **ported** |
| 1490 | `POST /v1/apps/review` | write | user | write lane |
| 1529 | `PATCH /v1/apps/{app_id}/review` | write | user | write lane |
| 1570 | `PATCH /v1/apps/{app_id}/review/reply` | write, push notification | user | write lane |
| 1609 | `GET /v1/apps/{app_id}/reviews` | read | none | **ported** |
| 1616 | `PATCH /v1/apps/{app_id}/change-visibility` | write | user | write lane |
| 1642 | `GET /v1/app/proactive-notification-scopes` | read, static | none | **ported** |
| 1652 | `GET /v1/app-capabilities` | read, static | none | **ported** |
| 1712 | `GET /v1/app/payment-plans` | read, static, deprecated | none | **ported** |
| 1719 | `GET /v1/app/plans` | read | user | **ported** |
| 1728 | `POST /v1/app/generate-description` | LLM | user | LLM lane |
| 1748 | `POST /v1/app/generate-description-emoji` | LLM | user | LLM lane |
| 1776 | `GET /v1/app/generate-prompts` | LLM (rate limit `apps:generate_prompts`) | user | LLM lane |
| 1833 | `POST /v1/app/generate` | LLM | user | LLM lane |
| 1883 | `POST /v1/app/generate-icon` | LLM (image) | user | LLM lane |
| 1942 | `GET /v1/personas/twitter/profile` | external call, write | user | persona lane |
| 1975 | `GET /v1/personas/twitter/verify-ownership` | external call, write | user | persona lane |
| 2008 | `GET /v1/personas/twitter/initial-message` | LLM (rate limit `apps:twitter_initial_message`) | user | persona lane |
| 2022 | `POST /v1/apps/migrate-owner` | write | user | write lane |
| 2123 | `POST /v1/apps/mcp` | write, external calls, credentials | user | MCP-connection lane |
| 2279 | `GET /v1/apps/mcp/callback` | webhook-management (OAuth callback), write | none (state) | MCP-connection lane |
| 2389 | `POST /v1/apps/{app_id}/mcp/authorize` | write, credentials | user | MCP-connection lane |
| 2432 | `POST /v1/apps/{app_id}/mcp/refresh` | write, external calls | user | MCP-connection lane |
| 2530 | `POST /v1/apps/enable` | write, external setup check | user | write lane |
| 2658 | `POST /v1/apps/disable` | write | user | write lane |
| 2679 | `POST /v1/apps/tester` | write | admin | admin lane |
| 2693 | `POST /v1/apps/tester/access` | write | admin | admin lane |
| 2705 | `DELETE /v1/apps/tester/access` | write | admin | admin lane |
| 2717 | `GET /v1/apps/tester/check` | read | user | **ported** |
| 2724 | `GET /v1/apps/public/unapproved` | read (review queue) | admin | admin lane, with approve and reject |
| 2731 | `PATCH /v1/apps/{app_id}/popular` | write | admin | admin lane |
| 2741 | `POST /v1/apps/{app_id}/approve` | write, push notification | admin | admin lane |
| 2757 | `POST /v1/apps/{app_id}/reject` | write, push notification | admin | admin lane |
| 2774 | `POST /v1/app/thumbnails` | write, object upload | user | write lane |
| 2807 | `DELETE /v1/personas/{persona_id}` | write | admin | admin lane |
| 2818 | `GET /v1/personas/{persona_id}` | read | admin | admin lane |
| 2828 | `POST /v1/apps/{app_id}/keys` | write, credentials | user | write lane (key management) |
| 2846 | `GET /v1/apps/{app_id}/keys` | read, credentials | user | write lane (key management: same owner check and collection as create and delete) |
| 2859 | `DELETE /v1/apps/{app_id}/keys/{key_id}` | write, credentials | user | write lane (key management) |
| 2881 | `GET /v1/summary-app-ids` | read | admin | admin lane |
| 2892 | `POST /v1/summary-app-ids/{app_id}` | write | admin | admin lane |
| 2905 | `DELETE /v1/summary-app-ids/{app_id}` | write | admin | admin lane |

Fifteen routes are ported. None has an entry in `backend/route_policy_manifest.yaml` (all are on `backend/route_policy_legacy_missing_routes.txt`), so each `Policy` is **first stated in Go**: `Auth` as in the table; `Deletion` `GateEnforced` for user routes and `GateNone` for the public ones; `RateLimit` `NoRateLimit()`; `Timeout` `TimeoutDefault`; `MaxBodyBytes` `BodyNone`; `Surface` `SurfaceFirstPartyApp`; `DataDomain` `DomainApps`; `Headers` `X-App-Platform`, `X-App-Build` on the four routes that project payment links.

## Python behaviour being replaced

**The shared catalog.** `get_approved_available_apps` (`backend/utils/apps.py:622-676`) and `get_available_apps` (`:434-536`) read the approved public set through three layers: a process dictionary with a 30 s TTL and single-flight (`backend/database/cache_manager.py`, keys `get_public_approved_apps_data:v2` and `...:reviews={0,1}`), a Redis string `cache:<base64(get_public_approved_apps_data:v2)>` with a 600 s TTL holding the reduced documents (`:449-457`, `:632-642`, `backend/database/redis_db.py:163-180`), and the Firestore query `plugins_data where approved == true and private == false` (`backend/database/apps.py:87-90`). Reduction drops `APP_REDUCE_EXCLUDE_FIELDS` and every credential field (`backend/models/app.py:12-61`, `:310-316`). The popular list is the same shape on `get_popular_apps_data:v2` with an 1800 s Redis TTL over `approved == true and is_popular == true` (`utils/apps.py:380-431`, `database/apps.py:107-110`).

**Counters and reviews** come from Redis on every build: `MGET plugins:{id}:installs` floored at zero (`redis_db.py:430-440`) and `MGET plugins:{id}:reviews`, each a JSON object keyed by reviewer uid (`:400-415`). `rating_avg` is the mean of the clamped scores in object order, `rating_count` their number (`utils/apps.py:322-330`, `:417-423`).

**Creator deletion.** Every list drops apps whose creator's `account_deletions/{uid}` marker blocks access, and hides the app when the marker cannot be read (`utils/apps.py:94-113`); the marker status has a 30 s per-process cache (`backend/database/account_deletion_marker.py:37-71`).

**Per-user slice** (`GET /v1/apps`, `utils/apps.py:434-536`): `testers/{uid}` existence (30 s process cache), then the user's private apps, the user's own unapproved public apps and, for a tester, the unapproved apps named in the tester document that have no MCP integration (30 s process cache keyed `user_apps_slice:{uid}:{tester}`; `database/apps.py:74-77`, `:223-239`). Enabled ids are `SMEMBERS users:{uid}:enabled_plugins` (`redis_db.py:385-389`). Order: private apps not in the public set, the public set, own unapproved, tester apps; first occurrence of an id wins; `disabled` apps are dropped; with `include_reviews` the list is sorted by `weighted_rating` descending (`:333-338`, `:534-535`).

**Grouped catalog** (`routers/apps.py:628-746`): approved, not private, not a persona; grouped by the capability-section rules (`utils/apps.py:1331-1467`), sorted by `compute_app_score` then installs (`:341-360`, `:1276-1286`), paginated per group (`:1289-1316`, `:1470-1501`); or grouped by master category (`:1504-1623`).

**Search** (`routers/apps.py:781-912`, `database/apps.py:118-219`): the candidate set is the cached public set, or `uid == me` (`my_apps`), or `id in enabled` for at most 30 enabled ids, or the public set intersected with the enabled ids plus the user's own apps above 30; category and capability filters; substring match on lowercased name or description; installs, reviews and enabled enrichment; personas hidden unless `installed_apps`; rating filter; five named sorts and two defaults.

**Detail** (`routers/apps.py:1372-1407`, `utils/apps.py:550-600`): one uncached document read, the availability rule, `money_made` and `usage_count` for a public app (Redis `apps:{id}:money_made`, `apps:{id}:usage_count`, 900 s; on a miss three and one aggregation counts over `plugins/{id}/usage_history`, `utils/apps.py:687-711`, `database/apps.py:383-421`), reviews, enabled, installs, `is_user_paid` (`users:{uid}:paid_apps:{id}` or a configured marketplace reviewer, `utils/apps.py:844-847`), the payment link with `?client_reference_id=uid_{uid}` or hidden for a Google Play build (`backend/config/play_billing.py:76-101`), thumbnail URLs (`backend/utils/other/storage.py:2472-2477`), and setup links signed for apps registered in `OMI_PLUGIN_TRANSPORT_JSON` (`backend/utils/plugin_transport.py:226-239`).

**Reviews** (`routers/apps.py:1609-1613`): the Redis object's values that have review text. **Static lists**: `:1468-1487`, `:1642-1722`. **Tester check**: `:2717-2721`.

## Reads

| Store | Path or key | Who reads it in Go |
| --- | --- | --- |
| Firestore | `plugins_data` filtered `approved == true, private == false` (pages of 500, projected to the wire fields) | catalog snapshot, on a Redis miss |
| Firestore | `plugins_data` filtered `approved == true, is_popular == true` | popular snapshot, on a Redis miss |
| Firestore | `plugins_data` filtered `uid == tenant` | `GET /v1/apps`, search `my_apps` and installed above 30 |
| Firestore | `plugins_data` filtered `id in [...]` (at most 30) | search installed; tester apps |
| Firestore | `plugins_data/{app_id}` (`docstore.ReadGlobal`: one document, no transaction) | detail |
| Firestore | `testers/{tenant}` | `GET /v1/apps`, tester check, detail (only when the rule needs it) |
| Firestore | `account_deletions/{creator uid}` | every list and detail, for the creators in the result |
| Firestore | `account_deletions/{tenant}` | the shell's gate, and the `FencedRead` of `testers/{tenant}` |
| Firestore | aggregation counts on `plugins/{app_id}/usage_history` | detail on a counter-cache miss (**not built**: request `docstore-count-global-children`) |
| Redis | `cache:Z2V0X3B1YmxpY19hcHByb3ZlZF9hcHBzX2RhdGE6djI=`, `cache:Z2V0X3BvcHVsYXJfYXBwc19kYXRhOnYy` | snapshots |
| Redis | `plugins:{id}:installs`, `plugins:{id}:reviews` (MGET, 500 keys a call) | with each snapshot load (installs; reviews the first time a request asks for them), and per request for apps outside the snapshot, detail and the reviews route |
| Redis | `users:{uid}:enabled_plugins` (SMEMBERS) | user routes |
| Redis | `users:{uid}:paid_apps:{id}`, `apps:{id}:money_made`, `apps:{id}:usage_count` | detail |

## Writes

| Store | Key | When |
| --- | --- | --- |
| Redis | the two `cache:` keys above, `SET ... EX 600` / `EX 1800`, value in Python's reduced form | after a Firestore load on a miss |
| Redis | `apps:{id}:money_made`, `apps:{id}:usage_count`, `EX 900` | after counting (not built, as above) |

No Firestore write, no bucket, no queue, no external HTTP call. A Redis value here is a cache: nothing in this unit records custody, money or deletion.

## Cost per unit

N is the approved public set, C the distinct creators in a result, U the user's own apps, K the ids in a result.

| Route | Python, process cache hit | Python, cold process, Redis hit | Python, Redis miss | Go, snapshot fresh | Go, Redis hit | Go, Redis miss |
| --- | --- | --- | --- | --- | --- | --- |
| `GET /v2/apps`, grouped, `GET /v1/approved-apps` | 0 Firestore beyond the creator markers (C reads when their 30 s cache is cold); 0 Redis | 1 GET, 1 MGET (2 with reviews) | plus N Firestore reads, 1 SET | 0 Firestore beyond creator markers (same 30 s rule); 0 Redis (1 MGET the first time reviews are asked for in a snapshot's life) | 1 GET, 1 MGET (2 with reviews) | plus N reads, 1 SET |
| `GET /v1/apps/popular` | as above | as above | plus (popular set) reads | as above | as above | as above |
| `GET /v1/apps` | 1 SMEMBERS, 1 or 2 MGET; user slice cached 30 s | plus 1 + max(1, private) + max(1, unapproved) (+ tester query) Firestore reads | plus N | 1 SMEMBERS; 1 marker + 1 tester read (one transaction) + max(1, U) + granted ids; 1 or 2 MGET over the viewer's own and granted apps only | same | plus N |
| `GET /v2/apps/search` (default) | 1 Redis GET of the whole set **per request** (`database/apps.py:93-104` bypasses the process cache), 2 SMEMBERS, 2 MGET | same | plus N | 1 SMEMBERS | plus 1 GET, 2 MGET | plus N |
| `GET /v1/apps/{app_id}` | 1 document read, up to 4 counts on a counter miss, 5 Redis reads, C = 1 marker | same | same | 1 document, 1 creator marker (30 s memory), 1 marker + 1 tester read only when the rule needs the tester fact, up to 6 Redis reads; counts not built | same | same |
| reviews, enabled | 1 Redis read | | | 1 Redis read | | |
| tester check | 1 Firestore read | | | 1 marker + 1 document in one transaction | | |
| static lists, plans | 0 | | | 0 | | |

Counted on the emulator (`internal/adapters/appsstore`, `TestPublicLoadsTheApprovedPublicSetOnceAndWritesPythonsCache`, `TestPublicReadsACachePythonWroteAndDropsItsCredentials`, `TestAnUnreachableCacheRefusesBeforeFirestoreIsRead`, `TestDeletingRemembersAMarkerForItsLifetimeAndTreatsRestoredAsNotDeleting`): a cold load of a two-app public set is 2 document reads, a fresh snapshot 0, a shared-cache hit 0, an unreachable cache 0, three creators' markers 3 cold and 0 warm.

Go is at or below Python on every miss path and at or below it on hits, with one stated difference. `GET /v1/apps` reads the user's own slice on every request (2 + max(1, U) reads) because Go keeps no per-user process cache; Python pays it at most once per 30 s per user per process. In return, search reads the shared snapshot from the process, not Redis, so a keystroke costs no megabyte-sized Redis GET, and a fresh snapshot serves the catalog with no Redis call at all.

**The production number that would prove it:** Firestore document reads per request for these routes (`firestore.googleapis.com/document/read_count` attributed by service, divided by `omi_api_requests_total{unit="apps-catalog"}`), and the Redis hit ratio of the two `cache:` keys. The size of `plugins_data` (approved, public) fixes N.

## Visibility: one rule

`rules.Decide(surface, app, viewer)` returns `Listed`, `Hidden`, and for the detail surface `NotFound` or `Forbidden`, from an exhaustive switch over a closed `Surface`. Python makes these decisions at `utils/apps.py:400-404`, `:485-513`, `:550-558`, `routers/apps.py:649-651`, `:721-723`, `:866-869`, `:922`, `:935`, `:1380-1386` and `database/apps.py:213-218`.

| Surface | Listed when |
| --- | --- |
| `SurfacePublic` (`/v2/apps`, grouped, `/v1/approved-apps`) | approved, not private, not disabled, not a persona, creator not deleting |
| `SurfacePopular` (`/v1/apps/popular`) | approved, popular, not private, not a persona, creator not deleting |
| `SurfaceUser` (`/v1/apps`) | not disabled, creator not deleting, and one of: approved and not private; private or unapproved and owned; unapproved, named in the viewer's tester document and without an MCP integration |
| `SurfaceSearchPublic` | approved, not private, creator not deleting, not a persona |
| `SurfaceSearchMine` (`my_apps`) | owned by the viewer, creator not deleting, not a persona |
| `SurfaceSearchMineInstalled` (`my_apps` and `installed_apps`) | owned by the viewer, creator not deleting (a persona is kept) |
| `SurfaceSearchInstalled` (`installed_apps`, at most 30 enabled) | enabled by the viewer, creator not deleting, and owned, or without an MCP integration, or approved and not private (a persona is kept) |
| `SurfaceSearchInstalledMany` (`installed_apps`, more than 30 enabled) | enabled by the viewer, creator not deleting, and owned, or approved and not private |
| `SurfaceDetail` | creator not deleting and: owner; or MCP integration and approved and not private; or no MCP integration and (not private or the viewer is a tester). Then: unapproved and not owner is `NotFound`; private and not owner is `Forbidden` |

A record that reaches a surface from a cache is decided again by the same rule: a cached entry that has since become private or unapproved in its own fields is not listed.

## Implicit state

- **Process snapshot of the shared catalog** (`appsstore`): two entries (public, popular), each `{loaded at, apps}`, valid 30 s by the injected clock, loaded under a per-entry lock so one request loads and the others wait (single-flight; a waiter leaves when its context ends). No background goroutine, no global: the adapter value owns it. Its age is explicit and reported in the response header `X-Omi-Catalog-Age` (seconds).
- **Redis cache shared with Python.** Same keys, TTLs and reduced form, so both runtimes serve one catalog during a ramp. Python deletes the key and publishes on `cache_invalidation` when a write changes the public set (`utils/apps.py:363-377`, `:611-619`; callers `routers/apps.py:1291-1294`, `:1351`, `:1367`, `:1635-1637`, `:2737`, `:2746`, `:2762`). `redisx` has no pub/sub, so Go does not hear the publish. **Decision: a short TTL with an explicit age, not a subscription and not a version key.** Python delivers about 1 s after an invalidating write (its subscriber polls each second, `backend/database/redis_pubsub.py`) and 30 s when the subscription is down; 10 min 30 s after a write that does not invalidate. Go delivers 30 s in the first case and the same 10 min 30 s in the second. A version key would need Python's writers to change; a subscription needs a second connection type in `redisx` (request `redisx-subscribe`, optional).
- **Staleness bound.** A removed, unapproved or newly private app can be listed for at most 30 s after the Redis key is deleted, and at most 630 s (public) or 1830 s (popular) when the writer did not invalidate. Detail is never cached: it reads the document.
- **Stampede on expiry.** One loader per process per entry; across processes the first to finish sets the Redis key and the rest overwrite it with equal content (bounded by the replica count, as in Python).
- **No per-user process cache.** Python caches `is_tester:{uid}` and `user_apps_slice:{uid}:{tester}` for 30 s per process, so a user's own new private app can be missing from `GET /v1/apps` for 30 s and a revoked tester keeps access for 30 s on other instances. Go reads the tester document per request inside the viewer's deletion fence, and the viewer's own apps per request with a global scan filtered on `uid`.
- **Creator markers.** Remembered per creator uid for 30 s (Python's TTL) in the adapter, by the injected clock. An unreadable marker hides that creator's apps for the request and is not remembered.
- **Order.** Every sort is stable over a defined base order: document id ascending for a Firestore page (Firestore's default for these queries), the stored order for a Redis value, object order for a reviews map. Ties therefore break as in Python.
- **Counters.** A snapshot carries the install counters read when it was loaded and, from the first request that asks for them, the review aggregates: both are at most 30 s old, like the list they belong to, and a fresh snapshot costs no Redis call. Python reads them on every build of its own 30 s process entry, so the bound is the same. Apps outside the snapshot (the viewer's own and granted apps, installed search, detail) and the reviews route read their counters per request. Money and usage are read from their 900 s Redis keys only.
- **Set-valued fields.** `capabilities` and `proactive_notification.scopes` are Python sets, serialised in hash order that changes per process. Go emits them sorted; the oracle needs a normalisation rule (request `parity-normalize-sets`).

## Crash and race table

| Step | Durable at that point | Who finishes | A retry sees | A concurrent account deletion sees |
| --- | --- | --- | --- | --- |
| App updated, unpublished or made private while in the snapshot | Firestore has the new document; Redis key deleted by Python's writer | the next snapshot load | the old listing for at most 30 s (630 s or 1830 s if the writer did not invalidate); detail is current | n/a |
| Go loads from Firestore, Python invalidates, Go then sets the Redis key (lost update) | a pre-invalidation list in Redis with the full TTL | TTL expiry | the old list for at most the TTL; same window as Python's own read-then-set | n/a |
| Process dies between the Firestore load and the Redis set | nothing written | the next request on any replica reloads | a miss and a fresh load | n/a |
| Redis unreachable on the cache read | nothing | the request is refused (500, reason `catalog_cache_unavailable`) **before** any Firestore read (departure A1) | the same refusal until Redis answers | n/a |
| Redis unreachable on counters, reviews or enabled ids | nothing | refused (500, reason `counters_unavailable`) | the same | n/a |
| Usage counters absent from Redis for a public app's detail | nothing | refused (500, reason `usage_uncounted`) until the counting read is built; Python counts and caches for 900 s, so during a shared ramp the keys are usually present | the same until a Python detail request refills the keys | n/a |
| Creator starts account deletion while listed | marker exists | the 30 s marker memory expires | the creator's apps for at most 30 s, as in Python | the creator's apps disappear from every list and detail within 30 s; nothing is written |
| Viewer starts account deletion mid-request | marker exists | the shell's gate refuses the next request | the gate response | the in-flight request either read the fence before the marker (and answers) or is refused; it writes nothing |
| A private app's id guessed by another user | n/a | n/a | `404 App not found` (a tester gets `403` for an approved private app, as in Python) | n/a |
| Two replicas load the same expired snapshot | each sets the same key | both | either value; equal content | n/a |

## Departures from Python

| Id | Python | Go | Why | Asserted by |
| --- | --- | --- | --- | --- |
| A1 no-firestore-without-cache | `get_generic_cache` returns `None` on a Redis error (`redis_db.py:145-169`), so the catalog is read from Firestore (N reads) and the request then fails at the counters (`utils/apps.py:648`) | a Redis error on the cache read refuses the request before Firestore is read | an outage no longer multiplies Firestore reads by the request rate | `apps-catalog-a1-redis-down-v2`, `apps-catalog-a1-redis-down-approved` |
| A2 one-visibility-rule | the popular list is built at `utils/apps.py:380-431` | the popular surface goes through `rules.Decide` like every other surface | one place decides who sees an app | Go test `TestDecidePopularNeverListsAPrivateApp` |
| A5 stored-score | `score` on the v1 lists is the stored field, or the rank computed by `sort_apps_by_installs` (`utils/apps.py:1276-1286`) when a ranked v2 list was built from the same process entry earlier | always the stored field | the value does not depend on which requests a process served before | `apps-catalog-approved-apps-basic` |
| A6 fresh-own-slice | the viewer's own slice and tester flag are remembered 30 s per process (`utils/apps.py:445`, `:476`) | read per request | a new private app, or a withdrawn grant, shows at once on every instance | `apps-catalog-user-list-owner-sees-own-private-and-pending` |
| A7 usage-uncounted | detail counts usage on a cache miss (`utils/apps.py:687-711`) | `500`, reason `usage_uncounted`, until the counting read exists | no aggregation over `plugins/{id}/usage_history` is offered to units yet; a wrong zero would be worse than a refusal | `apps-catalog-detail-usage-not-cached` (expected to differ until built) |
| A3 sorted-sets | set fields serialise in per-process hash order (`models/app.py:180`, `:129`) | sorted | a stable wire and a cacheable response | every list case, with the normalisation rule |
| A4 catalog-age-header | none | `X-Omi-Catalog-Age: <seconds>` on snapshot-backed lists | the staleness bound is observable | `apps-catalog-v2-groups-basic` |
| D3 closed-reasons, D4 policy-or-no-mount, D6, D9, D10 | contracts §11 | as stated there | | shell cases; `TestUnitDeclaresEveryReasonOnce`, `TestEveryRouteHasAFullPolicy` |

D1, D2, D5, D7 and D8 do not apply: the unit writes no tenant data, starts no work, reads no protected field and makes no paid call.

## Subtract list (not ported, with evidence)

- The `cache_invalidation` subscriber thread (`backend/database/redis_pubsub.py`) and the 100 MB general-purpose process cache (`backend/database/cache_manager.py`): replaced by two typed snapshots. Evidence: the only keys the subscriber is registered for are the two catalog keys (`backend/database/cache.py:38-39`).
- The per-user process caches `is_tester:{uid}` and `user_apps_slice:{uid}:{n}` (`utils/apps.py:445`, `:476`): see Implicit state.
- `get_available_app_by_id` and its `apps:projection:v2:{id}` Redis cache (`utils/apps.py:561-573`): used by write routes and other routers, not by any ported route (detail calls `get_available_app_by_id_with_reviews`, which reads the document).
- `enabled_only` and `PUSHER_CREATOR_FILTER_FIRST` in `get_available_apps` (`utils/apps.py:499-504`): the realtime path's variant; the HTTP route never passes `enabled_only`.
- `sort=installs` is documented (`routers/apps.py:788`) but only `installs_desc` is implemented (`:884`); Go ports the code, not the description.

## Decision

Two shapes were considered.

1. **One snapshot service in the family** holding the cache policy, with the adapter as thin Redis and Firestore calls. Rejected: a family may hold no lock, clock-driven state or I/O ordering, and the cache policy would be split across the boundary.
2. **Chosen: the family asks for facts and decides; the adapter owns freshness.** Ports (each method takes `apix.Call`):
   - `Catalog`: `Public(ctx, call, withReviews) (Snapshot, error)`, `Popular(ctx, call) (Snapshot, error)`, `ByID(ctx, call, id) (App, bool, error)`, `ByIDs(ctx, call, ids) ([]App, error)`. A `Snapshot` is the apps, their install counters, their review aggregates when asked for, and its age.
   - `Viewer`: `Enabled(ctx, call) ([]string, error)`, `OwnApps(ctx, call) ([]App, error)`, `Tester(ctx, call) (TesterGrant, error)`, `Paid(ctx, call, appID) (bool, error)`.
   - `Signals`: `Installs(ctx, call, ids)`, `Reviews(ctx, call, ids)`, `Usage(ctx, call, appID)`.
   - `Creators`: `Deleting(ctx, call, uids) (map[string]bool, error)`.
   - `Config` (a value, not a port), built by `appscatalog.ConfigFrom` from the keys the mount file reads: marketplace reviewer uids, thumbnail bucket, Play billing facts.
   Layout: `internal/api/appscatalog/{unit,routes,ports,types,config,reasons,model,views,lists,search,detail,static,decode,wire,wire_app}.go`, `rules/{visibility,sections,rank,search,page,reviews,pytext,pytime,billing,request}.go`, `internal/adapters/appsstore/{store,snapshot,catalog,viewer,signals,creators}.go`, `cmd/apid/mount_appscatalog.go`.

Not built in this draft, each behind a refusal: usage and money counts on a cache miss (departure A7; request `docstore-count-global-children`), signed setup links for apps in `OMI_PLUGIN_TRANSPORT_JSON` (`ConfigFrom` refuses a non-empty value, so the unit does not mount), and Play cohort membership (`ConfigFrom` refuses a minimum build with an account key unless `ANDROID_BILLING=play`: only then could a cohort decide).

ETA: 14 hours for the slice above (rules 3, adapter 4, handlers and wire 4, corpus and documents 3).
