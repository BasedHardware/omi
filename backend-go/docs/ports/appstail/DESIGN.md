# Apps tail

Dark unit at e3483f333da3. The audit compares decorators (including both audio methods) with internal/api/appscatalog/routes.go and 460bb681b24c:backend-go/internal/api/appswrite/unit.go. The 61 unique pairs partition into 15 catalog, 15 write, 25 tail and six deferred generation endpoints. No binary wiring.

| Python decorator | Method | Path | Owner |
|---|---|---|---|
| backend/routers/apps.py:611 | GET | `/v1/apps` | appscatalog |
| backend/routers/apps.py:623 | GET | `/v1/apps/enabled` | appscatalog |
| backend/routers/apps.py:629 | GET | `/v2/apps` | appscatalog |
| backend/routers/apps.py:706 | GET | `/v2/apps/capability/{capability_id}/grouped` | appscatalog |
| backend/routers/apps.py:782 | GET | `/v2/apps/search` | appscatalog |
| backend/routers/apps.py:916 | GET | `/v1/approved-apps` | appscatalog |
| backend/routers/apps.py:929 | GET | `/v1/apps/popular` | appscatalog |
| backend/routers/apps.py:942 | POST | `/v1/apps` | appswrite |
| backend/routers/apps.py:1017 | POST | `/v1/personas` | appswrite |
| backend/routers/apps.py:1063 | PATCH | `/v1/personas/{persona_id}` | appswrite |
| backend/routers/apps.py:1147 | GET | `/v1/personas` | appstail |
| backend/routers/apps.py:1163 | POST | `/v1/user/persona` | appswrite |
| backend/routers/apps.py:1224 | PATCH | `/v1/apps/{app_id}` | appswrite |
| backend/routers/apps.py:1299 | POST | `/v1/apps/{app_id}/refresh-manifest` | appswrite |
| backend/routers/apps.py:1359 | DELETE | `/v1/apps/{app_id}` | appswrite |
| backend/routers/apps.py:1373 | GET | `/v1/apps/{app_id}` | appscatalog |
| backend/routers/apps.py:1411 | GET | `/v1/apps/{app_id}/backup-audio/{conversation_id}` | appstail |
| backend/routers/apps.py:1412 | HEAD | `/v1/apps/{app_id}/backup-audio/{conversation_id}` | appstail |
| backend/routers/apps.py:1427 | POST | `/v1/apps/{app_id}/zapier-connection` | appstail |
| backend/routers/apps.py:1469 | GET | `/v1/app-categories` | appscatalog |
| backend/routers/apps.py:1491 | POST | `/v1/apps/review` | appswrite |
| backend/routers/apps.py:1530 | PATCH | `/v1/apps/{app_id}/review` | appswrite |
| backend/routers/apps.py:1571 | PATCH | `/v1/apps/{app_id}/review/reply` | appswrite |
| backend/routers/apps.py:1610 | GET | `/v1/apps/{app_id}/reviews` | appscatalog |
| backend/routers/apps.py:1617 | PATCH | `/v1/apps/{app_id}/change-visibility` | appswrite |
| backend/routers/apps.py:1643 | GET | `/v1/app/proactive-notification-scopes` | appscatalog |
| backend/routers/apps.py:1653 | GET | `/v1/app-capabilities` | appscatalog |
| backend/routers/apps.py:1713 | GET | `/v1/app/payment-plans` | appscatalog |
| backend/routers/apps.py:1720 | GET | `/v1/app/plans` | appscatalog |
| backend/routers/apps.py:1729 | POST | `/v1/app/generate-description` | Deferred LLM |
| backend/routers/apps.py:1749 | POST | `/v1/app/generate-description-emoji` | Deferred LLM |
| backend/routers/apps.py:1777 | GET | `/v1/app/generate-prompts` | Deferred LLM |
| backend/routers/apps.py:1834 | POST | `/v1/app/generate` | Deferred LLM |
| backend/routers/apps.py:1884 | POST | `/v1/app/generate-icon` | Deferred LLM |
| backend/routers/apps.py:1943 | GET | `/v1/personas/twitter/profile` | appstail |
| backend/routers/apps.py:1976 | GET | `/v1/personas/twitter/verify-ownership` | appstail |
| backend/routers/apps.py:2009 | GET | `/v1/personas/twitter/initial-message` | Deferred LLM |
| backend/routers/apps.py:2023 | POST | `/v1/apps/migrate-owner` | appstail |
| backend/routers/apps.py:2124 | POST | `/v1/apps/mcp` | appstail |
| backend/routers/apps.py:2282 | GET | `/v1/apps/mcp/callback` | appstail |
| backend/routers/apps.py:2392 | POST | `/v1/apps/{app_id}/mcp/authorize` | appstail |
| backend/routers/apps.py:2435 | POST | `/v1/apps/{app_id}/mcp/refresh` | appstail |
| backend/routers/apps.py:2533 | POST | `/v1/apps/enable` | appswrite |
| backend/routers/apps.py:2661 | POST | `/v1/apps/disable` | appswrite |
| backend/routers/apps.py:2682 | POST | `/v1/apps/tester` | appstail |
| backend/routers/apps.py:2696 | POST | `/v1/apps/tester/access` | appstail |
| backend/routers/apps.py:2708 | DELETE | `/v1/apps/tester/access` | appstail |
| backend/routers/apps.py:2720 | GET | `/v1/apps/tester/check` | appscatalog |
| backend/routers/apps.py:2727 | GET | `/v1/apps/public/unapproved` | appstail |
| backend/routers/apps.py:2734 | PATCH | `/v1/apps/{app_id}/popular` | appstail |
| backend/routers/apps.py:2744 | POST | `/v1/apps/{app_id}/approve` | appstail |
| backend/routers/apps.py:2760 | POST | `/v1/apps/{app_id}/reject` | appstail |
| backend/routers/apps.py:2777 | POST | `/v1/app/thumbnails` | appstail |
| backend/routers/apps.py:2810 | DELETE | `/v1/personas/{persona_id}` | appstail |
| backend/routers/apps.py:2821 | GET | `/v1/personas/{persona_id}` | appstail |
| backend/routers/apps.py:2831 | POST | `/v1/apps/{app_id}/keys` | appswrite |
| backend/routers/apps.py:2849 | GET | `/v1/apps/{app_id}/keys` | appstail |
| backend/routers/apps.py:2862 | DELETE | `/v1/apps/{app_id}/keys/{key_id}` | appswrite |
| backend/routers/apps.py:2884 | GET | `/v1/summary-app-ids` | appstail |
| backend/routers/apps.py:2895 | POST | `/v1/summary-app-ids/{app_id}` | appstail |
| backend/routers/apps.py:2908 | DELETE | `/v1/summary-app-ids/{app_id}` | appstail |

## Ownership and admission

The count is by method and literal path at the pinned Python revision. The two decorators at backend/routers/apps.py:1411 and backend/routers/apps.py:1412 share a function. The multiline callback decorator starts at backend/routers/apps.py:2282. A static path such as /v1/apps/mcp cannot claim the catalog's GET detail route. No route is mounted in apid.

- The apix Firebase and admin-impersonation classes admit first-party users behind the deletion gate. The shared admin-key class protects tester grants, moderation, admin personas and summaries. The shell also accepts X-Admin-Key and returns 403 for a missing or invalid admin key. FastAPI requires secret-key and can return 422 for absence. Summary authorization uses the shell's standard detail.
- Signed plugin verifiers receive the complete authorization header list through apix. Reject duplicates before deriving a tenant. The verifier must check signature, capability, app, expiry, purpose and conversation, with no network access. The derived grant carries a nonce digest, launch binding and expiry. See backend/routers/apps.py:1420, backend/utils/plugin_backup_audio.py:16 and backend/utils/plugin_transport_wire.py:171.
- Only the MCP callback is public. It requires code and state, consumes state before discovery and compares the stored subject with the current app owner. Both callback and Twitter verification are mutations despite using GET. No route in this unit needs a Python rate-limit bucket. The rate-limited Twitter introduction at backend/routers/apps.py:2009 is a generation route.
- Request validation follows backend/routers/apps.py:493, backend/routers/apps.py:500 and backend/routers/apps.py:2103. JSON is bounded to 1 MiB. A multipart envelope may use 11 MiB with a 10 MiB file limit. The upload uses a server-issued ID and never uses the client filename for storage. Some invalid bodies return concise 422 details instead of Pydantic's field-by-field array.

## Implicit state

| Source | Data and decisions |
|---|---|
| backend/database/apps.py:474, backend/database/apps.py:479, backend/database/apps.py:484, backend/utils/apps.py:289 | Replace testers/{uid} with extra fields and a UTC added_at timestamp. Grant and revoke perform set membership changes in a transaction. Keep the tester document even when the last grant is removed. Invalidate is_tester and both user_apps_slice variants. |
| backend/utils/apps.py:536, backend/database/apps.py:696 | Check creator deletion first. A tester can see ordinary private apps. A non-owner sees an MCP app only when public and approved. Visibility alone never grants API-key access. Project id, label and created_at in descending time order, return a null secret and recheck the owner under the deletion fence before disclosure. |
| backend/database/apps.py:83, backend/database/apps.py:147, backend/database/apps.py:408, backend/models/app.py:44 | Pending means explicitly public and unapproved. Strip OAuth material recursively. Moderation changes approved and status together. Popularity changes is_popular. An unknown app returns 404, including for popularity, where Python's merge can create a partial document. |
| backend/database/apps.py:547, backend/database/apps.py:568, backend/database/apps.py:577, backend/models/app.py:167, backend/models/app.py:234 | Admin list looks up username and returns doc_id. Admin delete uses the document ID. Owner detail filters uid and persona capability. The wire projection fills defaults and drops unknown fields. Deletion and social linking additionally require a persona, and social linking requires the caller to own it. |
| backend/database/apps.py:590, backend/database/apps.py:606, backend/database/apps.py:618, backend/utils/social.py:191, backend/utils/social.py:261 | Prefer the caller's personality-emulation persona before matching a Twitter handle. A verified Google or Apple user links an existing persona. The other branch publishes a persona with a generated prompt and maintains both username indexes. |
| backend/database/apps.py:661, backend/routers/apps.py:2024, backend/routers/apps.py:2071 | Migration requires a distinct, verified anonymous source. Move each matching plugins_data document separately. Check both deletion markers and current ownership inside the transaction. The post-migration port owns memory transfer and connected-account regeneration. |
| backend/utils/plugin_backup_audio.py:16, backend/routers/apps.py:1427 | Check availability and enabled membership before reading users/{uid}/conversations/{id}. HEAD does no signing. Missing, locked, discarded or deleted audio is unavailable. Zapier checks launch binding before SET NX with expiry, then returns a no-store connection response. |
| backend/utils/mcp_client.py:881, backend/utils/mcp_client.py:897, backend/database/apps.py:316, backend/database/apps.py:334 | mcp_oauth_state:{state} stores app_id and uid for 600 seconds. GETDEL admits one callback. Reauthorization rotates the verifier. Completion checks the pre-exchange snapshot, updates the resolved endpoint and tools, then enables the app in users:{uid}:enabled_plugins. A private ready status does not grant marketplace approval. |
| backend/routers/apps.py:205, backend/routers/apps.py:233, backend/routers/apps.py:2109, backend/routers/apps.py:2435 | Normalize tool defaults and parse JSON schemas for comparison. Store parameters as JSON strings. Refresh retries discovery once with a refreshed bearer. Changed public tools return to review. |
| backend/database/redis_db.py:1109, backend/database/redis_db.py:1113, backend/database/redis_db.py:1120, backend/database/redis_db.py:1127 | Redis owns conversation_summary_app_ids. SADD distinguishes duplicates. SREM of an absent ID gives 404. The member order is unspecified. |

The adapter bypasses read caches. It removes apps:projection:v2:{id} after writes and conservatively clears both lists for catalog changes. This includes the compressed approved key, both review views and the encoded popular key. It publishes cache_invalidation for subscribers. See backend/database/redis_db.py:183, backend/database/redis_db.py:212, backend/utils/apps.py:364, backend/utils/apps.py:597 and backend/database/redis_pubsub.py:116. Existing process snapshots in other Go units can remain stale until their own expiry. Prefix is empty outside tests.

## D5 boundaries

The unit has no live provider implementation. The composition root must supply a clock, ULID generator, store and provider ports before serving traffic. Protected fields stay inside their designated ports. No handler logs payloads, credentials, signed URLs or provider errors. A production adapter must honor call cancellation, enforce generated-compute eligibility, use Call.Operation for paid effects and support recovery before rollout.

| Boundary | Responsibility |
|---|---|
| Identity | Firebase account details, Google or Apple provider check and source proof. Verify revocation, exact UID, anonymous sign-in, enabled user, empty provider list and deletion eligibility. Fail closed on lookup errors. See backend/database/auth.py:23 and backend/routers/apps.py:2035. |
| Media and Plugins | GCS thumbnail upload, signed playback including window-exact recording pieces, scoped plugin verification and opaque connection issuance. See backend/routers/apps.py:2777 and backend/utils/plugin_backup_audio.py:43. |
| Social and Prompts | Profile, ownership tweet, timeline-based prompt and memory extraction. The six direct generation routes in the table remain unregistered. |
| MCP | Logo and discovery, dynamic registration, PKCE pair and authorization URL, code exchange, refresh and tools. Network policy and secret handling belong to this port. The handler owns state, owner checks, storage, review transitions and escaped HTML. It returns a compact callback page without Python's styling. |
| Notify and Identity.Migrated | Notification delivery and migration follow-up scheduling. No goroutines or live push. See backend/routers/apps.py:2745, backend/routers/apps.py:2761 and backend/routers/apps.py:2065. |
| Stripe and setup webhooks | Already behind appswrite Billing and Integrations at 460bb681b24c, including enable at backend/routers/apps.py:2533 and the setup helper at backend/routers/apps.py:2501. No residual Stripe or probe route exists. The catalog owns both plan endpoints. |

## Crash and race table

| Interleaving | Durable result and recovery |
|---|---|
| Two grant or revoke requests | Firestore retries the tester transaction against current membership. No external effect runs in the transaction. |
| Owner changes, deletion begins, or verifier rotates during discovery | The fenced commit rejects a changed snapshot or blocked marker. A superseded callback returns 409. This comparison also rejects unrelated concurrent document changes. Start fresh authorization. |
| Crash after state or nonce consumption | Replay fails. Obtain a new launch grant or authorization URL. State created before an unsuccessful app write expires automatically. |
| Firestore succeeds before cache eviction, notification or Redis enablement | The document survives. A later failure is surfaced. Cache expiry, explicit reconciliation or a new authorization may be necessary. No cross-store atomicity or notification deduplication is claimed. |
| Migration or social follow-up fails | Earlier writes remain. Requery the source for outstanding apps and reconcile username indexes, memories and account links before retrying provider work. |
| Concurrent summary mutations | Redis linearizes each set operation. A repeated removal can return 404. |

## Verification

The adapter tests mount the complete unit with apitest and offline provider fixtures. Direct store tests use apixtest.NewCall. redistest.Open runs first, followed by docstoretest.Open where needed. Each fixture has an independent Firestore project and Redis prefix. No test cleanup precedes these helpers.

From backend-go run `scripts/with-redis.sh scripts/with-firestore.sh go test -count=1 -race ./internal/api/appstail ./internal/adapters/appstailstore`. For the skip path run the same Go command with REDIS_TEST_ADDR empty and TEST_REDIS_REQUIRED unset. The pure review, redaction, validation and authorization tests still run.
