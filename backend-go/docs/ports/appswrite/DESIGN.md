# Apps write (gp-apps-write)

This dark unit targets db62e623563416e09f8a24ce0e7609cbd394c832. It has no binary registration.
All 15 routes declare apix.EffectMutation, the apps domain, first-party surface, Firebase user or
admin impersonation, the enforced account deletion gate and no rate limit. Python citations below
are relative to the repository root at that commit.

## Route table

| Method | Path | Input and effect | Python |
| --- | --- | --- | --- |
| POST | /v1/apps/enable | app_id query, install once | backend/routers/apps.py:2533-2658 |
| POST | /v1/apps/disable | app_id query, uninstall or 404 | backend/routers/apps.py:2661-2677 |
| POST | /v1/apps/review | app_id query, score and optional review/username JSON | backend/routers/apps.py:1491-1527 |
| PATCH | /v1/apps/{app_id}/review | edit existing score, retain original rated_at | backend/routers/apps.py:1530-1568 |
| PATCH | /v1/apps/{app_id}/review/reply | owner, reviewer_uid and response JSON | backend/routers/apps.py:1571-1607 |
| POST | /v1/apps | multipart app_data and file, return app_id | backend/routers/apps.py:942-1014 |
| PATCH | /v1/apps/{app_id} | owner, multipart app_data and optional file | backend/routers/apps.py:1224-1296 |
| DELETE | /v1/apps/{app_id} | owner, delete parent | backend/routers/apps.py:1359-1370 |
| PATCH | /v1/apps/{app_id}/change-visibility | owner, private bool query | backend/routers/apps.py:1617-1640 |
| POST | /v1/apps/{app_id}/keys | owner, return one-time secret | backend/routers/apps.py:2831-2846 |
| DELETE | /v1/apps/{app_id}/keys/{key_id} | owner, revoke or 404 | backend/routers/apps.py:2862-2878 |
| POST | /v1/personas | multipart persona_data and file | backend/routers/apps.py:1017-1060 |
| PATCH | /v1/personas/{persona_id} | owner, multipart persona_data and optional file | backend/routers/apps.py:1063-1144 |
| POST | /v1/user/persona | find or create a private default clone | backend/routers/apps.py:1163-1221 |
| POST | /v1/apps/{app_id}/refresh-manifest | owner, force manifest fetch via port | backend/routers/apps.py:1299-1356 |

Enable and disable are the install and uninstall operations. Key rotation uses issue and revoke.
The router has no separate regenerate or checkout endpoint. Admin moderation, tester management,
admin persona removal, summary IDs, migration, MCP registration/OAuth, Zapier, thumbnails and
standalone generation endpoints are outside this core signed-in user unit.

## Implicit state

* **Firestore** uses plugins_data/{id} (backend/database/apps.py:40-42,59-65,277-282,378-405).
  Create uses a random ULID and forces uid, approved=false and status=under-review. PATCH
  uses the path ID, ignores uid and approval fields and skips null required fields. Visibility
  changes preserve child documents. Moving a private MCP app into public review resets approval
  (backend/routers/apps.py:192-230). The approved catalog is evicted for approved delete or
  visibility changes and edits to previously approved public records. Popular MCP transitions
  follow backend/routers/apps.py:1136-1143,1289-1295,1635-1639.
* **Access** uses testers/{uid} existence (backend/database/apps.py:502-504), creator deletion
  markers, private visibility and the additional MCP approval check (backend/utils/apps.py:536-559).
  Only public, non-owner, non-tester transitions count. An installed app that became private
  can be removed even when hidden. Its counter stays unchanged. There is no Firestore install
  document or install counter in this router.
* **Reviews** replace plugins_data/{id}/reviews/{uid}, then atomically merge into Redis
  (backend/database/apps.py:464-466, backend/utils/apps.py:648-653). Scores clamp to [0,5].
  The mean includes empty review text and one entry per uid. No reviews yields null and zero.
  Rating is derived on read, with no durable rating_avg/rating_count fields and no list eviction
  on review or install (backend/utils/apps.py:323-331,562-584,604-645). POST preserves replies.
  PATCH also preserves username when absent or null. Only the creator can reply.
  A missing Redis key is unknown, not empty: reads rebuild it from Firestore (an app with no
  reviews is cached as {}), and the merge script never creates it; the writer stores the
  Firestore snapshot with NX and merges again if another writer won.
* **Keys** live in plugins_data/{id}/api_keys/{key_id}. Only the bare 32 hex characters
  enter SHA-256. Firestore gets the hash, label, ID and creation time. Only issuance returns
  the sk_ secret (backend/utils/apps.py:1158-1163, backend/database/apps.py:669-674,708-717).
* **Personas** share plugins_data. Query by uid, category personality-emulation and capabilities
  containing persona, limit one (backend/database/apps.py:590-603). Null username and connected_accounts
  on PATCH mean omitted. Generated usernames use the first available suffix
  (backend/utils/apps.py:1148-1155). A name another account's persona doc holds is taken even
  with no Redis latch; an explicit taken name is 409 and claims nothing.

### Redis key and TTL parity

| Key or channel | Operation | TTL | Python |
| --- | --- | --- | --- |
| users:{uid}:enabled_plugins | SADD / SREM | persistent | backend/database/redis_db.py:373-389 |
| plugins:{id}:installs | INCRBY +1 or -1 only on transition | persistent, existing TTL retained | backend/database/redis_db.py:418-428 |
| plugins:{id}:reviews | GET, Firestore rebuild with SET NX, Lua merge SET JSON by uid (missing key returns 0) | 21600 s | backend/database/redis_db.py:310-347,392-399 |
| users:{uid}:paid_apps:{id} | GET only | billing supplies expiry | backend/database/redis_db.py:349-357 |
| apps:projection:v2:{id} | warm redacted JSON, DEL on app change | 600 s | backend/database/redis_db.py:195-213 |
| cache:public_approved_apps:v3:zlib | DEL approved catalog | 600 s | backend/database/apps_catalog_cache.py:18,53-56, backend/database/apps.py:98-111 |
| cache:{base64(get_public_approved_apps_data:v2)} | DEL legacy catalog | legacy writer, no renewal | backend/database/apps_catalog_cache.py:53-56 |
| cache:{base64(get_popular_apps_data:v2)} | DEL popular list | 1800 s | backend/database/redis_db.py:183-196, backend/utils/apps.py:368-398 |
| cache_invalidation | PUBLISH invalidate event, keys and Unix timestamp | transient | backend/database/redis_pubsub.py:116-126, backend/database/apps.py:98-100,131-138 |
| username:{name}:uid and uid:{uid}:usernames | Lua latch: SET unless another uid holds it, and SADD | 86400 s latch; the set has no TTL | backend/database/redis_db.py:221-240 |

The approved message lists get_public_approved_apps_data:v2 and its :reviews=0 and :reviews=1
memory views. Popular publishes get_popular_apps_data:v2 separately. Python retains local
rating views for 30 seconds (backend/utils/apps.py:432,645). This unit has no local cache.

## D5 boundaries and wiring

* Billing.PaymentLink is the post-write Stripe boundary on app create/update. Positive changed
  monthly_recurring prices qualify (backend/utils/apps.py:750-812). Offline writes no product,
  price or checkout link. Paid enable checks Redis or the injected reviewer exemption
  (backend/utils/apps.py:813-816). The default grants no exemptions. No purchase occurs.
* Media.Profile, Logo and Generate isolate identity lookup, GCS deletion/upload, generated
  compute admission, persona description and prompt generation. Offline uses anonymous profile
  data, offline:// IDs and deterministic text. No real uploads or inference occur.
* Integrations.Setup, Reenable, Manifest and Notify isolate developer URLs, webhook health
  reset, tool discovery and push (backend/routers/apps.py:526-572,1271-1280,1309-1356,
  1517-1525,1599-1605,2554-2647). Offline refuses probes and forced refresh and drops push.
  Future network adapters must implement pinned delivery and use the call operation identity.
  Product analytics are omitted.
* The store lives in `internal/adapters/appswritestore`. A future composition root supplies Ports.Open per
  request, binding Store.Run with appswritestore.Fenced(docstore.Doc, run), where run calls
  db.Fenced(ctx, call, call.Tenant(), fn). Command checks call.Err and returns the Str, Int
  and error of redisx.Do. FindPersona supplies the owner-filtered query above. No composition
  root is added here. The HTTP tests bind the same store using docstoretest's isolated raw
  emulator transactions and redistest, including marker reads. They do not exercise binary
  wiring or the concrete platform Fenced method.

## Crash and race table

| Point | Durable result and retry behavior |
| --- | --- |
| Concurrent enable or disable | One Lua script changes membership and counter. Duplicate enable succeeds. Duplicate disable returns 404. |
| Owner changes during a request | Firestore re-reads the visible app inside each write transaction and refuses a changed snapshot. No external work runs inside a retry. |
| Two reviewers | Lua preserves other uids. Same-uid edits and replies can overwrite each other as in Python. |
| Firestore review committed before Redis failure | The write returns an error. The cached copy can lag until it expires (6 h) or another write lands. |
| App committed before eviction or billing | A stale projection may last to expiry. Payment reconciliation and cross-service retry handling remain D5 work. |
| Username or logo allocated before create fails | Reservation or upload may be orphaned. Concurrent default creation can create multiple clones. |
| Key issue response lost | Plaintext cannot be recovered. Revoke and issue another key. Parent deletion leaves subcollections intact. |

## Known differences before rollout

Authorization always reads fresh Firestore data. Redis projection warming uses SET NX with the Python TTL
and strips credentials (backend/models/app.py:28-62). Catalog invalidation failures propagate.
The Lua install transition closes the Python check/remove race. Disable reads app state before removal.
The shell bounds JSON to 1 MiB and multipart to 21 MiB, with 10 MiB parts
(backend/utils/multipart.py:22). Validation covers the core fields, with narrower type coercion,
simplified 422 details and a reduced default-persona response compared with full Pydantic serialization
(backend/models/app.py:167-211,234-249,331-389). Transport-specific URL rewriting, full nested schema
parity and actual external effects require further work before any mount.
