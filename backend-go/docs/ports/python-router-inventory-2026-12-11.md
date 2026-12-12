# Python router inventory and subtraction plan

Wave 7-7 · Requested inventory date 2026-12-11 · Audited 2026-12-12 against `origin/main` at `c0e42f22ada23810c52af99f77352687bf488ebd`.

## Executive summary

**Start by resolving one shadowed destructive operation.** Keep the released-client stubs until their retirement gates clear. Reuse 50 merged and 294 staged Go method/path implementations before writing new handlers. A staged implementation can be dark, conditional or unwired. These figures measure code coverage, with no inference about traffic served or verified behavioral parity.

| File decision | All files | Default files | Six verbs | All decorated methods | Default methods | Go main | Go staged |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `PORTED_MAIN` | 7 | 6 | 8 | 10 | 9 | 9 | 0 |
| `PORTED_STAGED` | 20 | 20 | 87 | 87 | 87 | 9 | 78 |
| `CORE_NEXT` | 84 | 52 | 482 | 483 | 483 | 15 | 161 |
| `LONG_TAIL_DEFER` | 49 | 41 | 236 | 243 | 227 | 4 | 55 |
| `DELETE_CANDIDATE` | 7 | 3 | 18 | 18 | 13 | 13 | 0 |
| **Total** | 167 | 122 | 831 | 841 | 819 | 50 | 294 |

**Denominators.** The 167 files comprise 127 with decorated routes, one table-driven desktop router and 39 supporting modules. Default means `OMI_ROLE=all` with the harness off. The two Go columns count only default methods, including partial matches in other categories. Main takes precedence. File totals count declarations before removing the one duplicate.

| Scope | Unique method/path pairs | Main | Staged only | Combined | Remaining after both |
| --- | ---: | ---: | ---: | ---: | ---: |
| Default, six requested verbs | 808 | 48 | 294 | 342 (42.3%) | 466 (57.7%) |
| Default, all decorated methods under routers | 818 | 50 (6.1%) | 294 (35.9%) | 344 (42.1%) | 474 (57.9%) |
| Default, including five registrations from outside routers | 823 | 50 (6.1%) | 294 (35.7%) | 344 (41.8%) | 479 (58.2%) |

On main alone **773 of 823** still lack a matching Go implementation. Of the 474 uncovered in-directory pairs after staged work, 306 fall in core and 168 in deferred files. Removing the 13 default compatibility methods would remove 13 already matched pairs. It would save maintenance, without closing any of the 474 gaps.

## Delete before port

**No whole file has proof of safe immediate deletion.** Repository hits establish clients, tests or registrations. They cannot establish zero traffic from shipped binaries. The seven file candidates below are gated. Check per-method ingress by supported build over a complete release window, confirm the minimum supported version and remove fixtures, Go counterparts and OpenAPI references together. Keep fast terminal responses until then.

| Order | Subtract or isolate | Evidence and required action |
| --- | --- | --- |
| 1 | Shadowed bulk DELETE inside `action_items.py` | `backend/app_roles.py:206,213` includes conversations first. `conversations.py:2685–2708` consumes a description at `DELETE /v1/conversations/{conversation_id}/action-items`. `action_items.py:1004–1025` registers the same method/path later and deletes **all** rows and vectors. Direct test calls at `backend/tests/unit/test_action_items_conversation_tombstone_guard.py:194–255` do not exercise route order. Remove the shadow registration after checking the direct callers and writer inventory. Keep single-item semantics. Never activate the older bulk handler from `cloud-w5-gp18-scheduledjobs` (`actionitems/unit.go:138`). The D4 bundle's `actionitems/README.md` excludes it. |
| 2 | `proactivity.py` | Mount line 194. Lines 29–55 return a disabled feed and acknowledge without recording. `desktop/macos/docs/proactivity-v2-consumers.md:3–22` documents consumer removal on October 26 and the one-release bridge. Generated Swift still has the path at `Desktop/Sources/Generated/OmiApi.generated.swift:16334` under that platform. Verify the window before removing both edge routes. |
| 3 | `desktop_agent_vm.py` and `retired_app_client_contracts.py` | Mount lines 303 and 311. VM lines 36–50 return two 410s and a 200 null. The eight app tombstones share the 410 at lines 25–31 and also mount in `backend/desktop_backend.py:164`. See `backend/tests/unit/test_desktop_agent_vm.py:37–69` and `test_retired_app_client_contracts.py:18` in that directory. Retire the matching Go desktop and edge handlers with their clients. |
| 4 | `desktop_deprecated.py` and `retired_desktop_proactivity.py` | Absent from the main table. `backend/desktop_backend.py:168,163` still mounts them. The former expands 94 paths to 130 method pairs returning 410 (lines 6–121). The latter returns 429 with a one-hour cooldown (lines 9–23). Preserve backoff. See `backend/tests/unit/test_desktop_surface_parity.py:10–21` and `test_desktop_proactivity.py:17`. |
| 5 | `chat_first_e2e.py` and `daily_summary_e2e.py` | Mount lines 217–218 have `harness_only=True`. `backend/tests/unit/test_app_roles_route_census.py:58–63` asserts both exclusions. Subtract all four methods from the production port backlog. Move fixtures to test ownership only when harness startup and tests can follow. |
| 6 | One legacy sync operation | `sync.py:731–735` returns 410 for POST `/v1/sync-local-files`. Check versioned clients separately from the active upload decorators at 751 and 758. Keep the rest of sync. |

**Other exclusions.** `backend/pusher/main.py:105` serves `pusher.py` and `backend/support_api.py:56` serves `support_ops.py`. Neither is orphaned. The 39 support files include the package initializers. Examples of live imports include `goals.py:39` for canonical task access, `developer.py:12–13` for segment logic and models, and `transcribe.py:22–25` for listen internals. Even the optional parity exporter has a caller in `listen/parity_capture.py:251`. Keep helper work with its owner.

## Post-D4 port order

This is a cost hypothesis from handler work and reuse potential. The repository snapshot supplies no comparable production QPS series. Use seven days of route-template request rates, CPU seconds, p95, bytes, paid calls, Firestore operations and retry counts before scheduling. Rank by daily avoidable spend and user wait time. Use session-minutes and first partial latency for sockets, and accepted audio-hours and queue age for uploads. Compare cohorts on the same workload. Language changes alone cannot reduce vendor prices.

| Order | Boundary and evidence | Build once and verify |
| --- | --- | --- |
| 0 | Subtract the duplicate, then finish D4 routing and deletion safety. `account_deletion.py:52–89` owns delete, status and restore. `users.py` includes the child and owns cleanup tasks. | Share auth, tenant identity, account markers, fenced writes, legal holds, idempotency and error translation. Reuse `internal/platform/apix`, `docstore` and workerd erasure. Prove concurrent restore, stale jobs and cache invalidation before serving writes. |
| 1 | Capture and sync. `sync.py:335–469,751–768,2071–2199` handles manifests, multipart admission and retries. Follow with batch pipeline, provider STT, pendant and finalization. | Reuse batch and finalization state machines. Share byte limits, GCS ownership, receipt IDs, lease epochs, task authentication and outbox replay. Count duplicate paid seconds and double commits under redelivery. |
| 2 | Live audio. `transcribe.py:198,261,273` and `listen/runtime.py` hold long sessions. Extend the Go edge into STT, speaker work and checkpointing. | Reuse the previous wave's custody and quota controls. Compare audio sequence, backpressure, disconnect, failover and final seal using replay before cohort expansion. |
| 3 | Chat and inference. `chat.py:255,425`, `chat_generation.py:37–105`, remaining session writes, desktop streams, omni, TTS and tools. | Reuse gateway policy, usage reservations and retrieval. Bound provider fallback, cancel on disconnect and deduplicate tool effects. Compare first token, token spend and message order. [Gateway cost model](gateway-policy/DESIGN.md#cost-per-unit) quantifies retry bounds. |
| 4 | Conversation writes, tasks, memory and search. Preserve the 8 staged conversation reads and 5 PATCH operations. Resolve the remaining 29 methods in that file and the separate mutation router. | Share versioned projections, tombstones, pagination, vector invalidation and notification outboxes. Replay retries against locked and deleted conversations. Check read amplification and vector lag. |
| 5 | Apps mutations, remaining user settings and payments. Apps has 46 unmatched methods and users has 27. [Catalog costs](apps-catalog/DESIGN.md#cost-per-unit) show an N-document cold miss versus zero set reads on a fresh snapshot. | Reuse catalog snapshots and creator checks. Invalidate on writes, authenticate webhook events and deduplicate billing and FCM effects. Compare cold reads and stale entitlements. |

Defer remaining admin, experimental, connector and campaign work until telemetry or a concrete retirement deadline moves it up. For every wave replay reads first, suppress duplicate side effects in shadows, canary one writer and retain a tested route-level rollback.

## How to reproduce the census

1. List tracked Python files recursively with `git ls-tree -r --name-only c0e42f22ad backend/routers`. Parse function and async-function decorators with Python AST, including stacked and nonstandard router names. Resolve the provider STT constant and prepend each APIRouter prefix. Six counts GET 346, POST 338, PUT 16, PATCH 65, DELETE 60 and WebSocket 6. All adds eight explicit HEADs and both methods of `other.py:8`. No implicit HEAD, CORS, static mounts or framework docs. Across all entry points, 841 decorated declarations plus 130 loop entries and five external registrations give 976 declarations before any deduplication.
2. Follow `backend/main.py:165` to `backend/app_roles.py:189–315,343–348`. There are 125 mount entries including the harness, separate attributes for pendant, new-owner offers and API keys, and no extra mount prefix. Follow `users.py:215` and `developer.py:1501` to their child files. Count each child once. The default 819 declarations comprise 336 GET, 328 POST, 16 PUT, 65 PATCH, 60 DELETE, 9 HEAD and 5 WebSocket. The four harness and 18 alternate-service declarations account for the rest.
3. Add POST `/v1/pendant-journal` and WS `/v1/pendant-journal/stream` from `backend/utils/batch_pipeline/pendant_journal_routes.py:78–79` via `pendant_journal.py:68`. Add GET `/v2/capture-coverage`, POST `/v2/capture-receipts` and DELETE `/v2/sync-local-files/{job_id}` from `utils/capture/coverage_endpoint.py:24`, `utils/capture/shared_receipt_http.py:28` and `utils/sync/owner_cancel_endpoint.py:57` under backend via `sync.py:314–316`. All five are core gaps outside the table's decorator counts.
4. Check `git ls-remote --heads origin`, then inspect branch trees with `git show` and `git grep`. The map lives at [docs/port-map.yaml](../port-map.yaml). Main maps batch and finalization. The `origin/lane/cloud-w6-port-map-and-archcheck-guards` snapshot at `869f364ad4` adds families including listen-edge and pushd. [Scope](../port-map-scope.md) describes parity review triggers. Match concrete Go route builders to the same service, method and path, expanding constants, loops, gated builders and Go's exact-root `/{$}`. Exclude tests and resolve duplicate branches once. These are source matches. Check adapters, policy and wire parity separately before cutover.

### Go evidence

Package names below and in the inventory expand under `backend-go/internal/api/`, except `pushd` (`backend-go/cmd/pushd/server.go:61`, `internal/pushd`). Staged refs below use `origin/lane/cloud-` as their common prefix.

| Source | Packages or boundary | Default matches added |
| --- | --- | ---: |
| Main | appscatalog 15, desktop 7, edge 16, updates 12. The separate pusher socket is excluded here. | 50 |
| `w6-batch2-apixtest-and-countchildren` · `6531513f0a` | conversations, entitlements, folders, goals, memories, phonecalls | 48 |
| `w6-bundle-d4-batch3-and-4` · `127e30db84` | actionitems, authsession, chatsessions, insights, pilot, review, screenframes, stagedtasks, telemetry, usercontent, usernotifications, users, workstreams | 160 |
| `w6-bundle-wave4-dark-units` · `0773f3d3c3` | conversationwrites, developer, integrations, mcprest, speakers, supportadmin, taskintegrations, voiceproxy | 70 |
| `w6-gp37-payments-pr-ready` · `a2ffe57cc9` | payments | 7 |
| `w4-gp34-51of51` · `4e488649c7` | updates/unit.go lines 61 and 78–86 add nine writes beyond main | 9 |

**Partial infrastructure.** Main's `cmd/listend/main.go:49–51` accepts all three listen paths. `server.go:103–125` dials upstream and relies on Python acceptance. Track the transport separately. `internal/stream/listen` does not replace the Python session. Main's `internal/batch`, `internal/finalization`, `internal/errclassmaint` and `cmd/workerd` cover processing, with internal controls also examined at `w6-bundle-workerd-tombstones-and-followups` (`f445b61137`). Neither an internal job nor an internal status URL replaces the public or task handler. Likewise `w6-gatewayd-pr-ready` (`d05f8448e2`) serves gateway completions through `internal/api/gateway`. Product chat retains its own protocol.

## Full inventory

Paths are relative to `backend/routers/`. Decisions apply to whole files. Retirement takes priority, then complete main coverage, then complete coverage with staged code. Otherwise the decision describes the **remaining** work. Helpers follow their owner or stay deferred. **M** and **S** in Go identify merged and staged matches, including in partial files.

**Main** shows registration and constructor prefix. ∅ means no prefix added, with version strings in the decorators. **Six** and **All** are decorator counts as defined above. The desktop loop contributes 130 separately. **Mode** shows read (R), mutation or compute (M), streaming response (S) and WebSocket (WS). R alone means read-oriented at the product boundary. Auth, metering and cache fills may write. Combined modes are file-level signals. The MCP legacy SSE GET explicitly refuses streaming at `mcp_sse.py:125–136`.

**Dependencies** are primary static leads. Follow imports and referenced functions through local services, utilities and database modules up to four hops, collect collection literals and constants, Redis symbols and provider references, then review indirect boundaries. Lists are selective and include conditional paths. Shared auth, logging and generic infrastructure are omitted unless material. A dash means no specific dependency identified in that pass. Dynamic dispatch, injected storage and deeper calls need runtime tracing before removing access. `{ns}` is the batch namespace. Tasks means Cloud Tasks.


### PORTED_MAIN

| File | Main | Six | All | Mode | Go | Firestore | Redis | External / service |
| --- | --- | ---: | ---: | --- | --- | --- | --- | --- |
| `firmware.py` | yes ∅ | 3 | 3 | R | M updates ×3 | — | get_generic_cache, set_generic_cache | GitHub |
| `metrics.py` | yes ∅ | 1 | 1 | R | M edge ×1 | — | — | Prometheus scrape |
| `omi_flags.py` | yes ∅ | 1 | 1 | R | M edge ×1 | omi_flags, omi_flags_meta | — | — |
| `other.py` | yes ∅ | 0 | 2 | R | M edge ×2 | — | — | — |
| `pusher.py` | no ∅ | 1 | 1 | WS | M pushd ×1 | users, conversations, conversation_finalization_projection_shards, people | get_user_webhook_db, user_webhook_status_db, get_enabled_apps | GCS, webhooks |
| `static_map.py` | yes ∅ | 1 | 1 | R | M edge ×1 | — | _cache_key, with_rate_limit | Google Maps |
| `trends.py` | yes ∅ | 1 | 1 | R | M edge ×1 | trends, topics | — | — |

### PORTED_STAGED

| File | Main | Six | All | Mode | Go | Firestore | Redis | External / service |
| --- | --- | ---: | ---: | --- | --- | --- | --- | --- |
| `advice.py` | yes ∅ | 5 | 5 | R+M | S insights ×5 | users, advice | — | — |
| `announcements.py` | yes ∅ | 10 | 10 | R+M | S telemetry ×10 | announcements, users, dismissed_announcements | — | — |
| `auth.py` | yes (/v1/auth) | 5 | 5 | R+M | S authsession ×5 | users | consume_auth_code, get_auth_session, set_auth_code | Google, Apple, Firebase |
| `auto_model.py` | yes ∅ | 1 | 1 | R | S voiceproxy ×1 | — | — | Artificial Analysis |
| `client_telemetry.py` | yes ∅ | 6 | 6 | R+M | S telemetry ×6 | client_telemetry_rate, client_telemetry_signal_memberships, client_telemetry_signal_hour_shards | — | — |
| `csat.py` | yes ∅ | 2 | 2 | R+M | S telemetry ×2 | csat_ratings, csat_config | PUBLIC_APPROVED_APPS_CACHE_KEY, POPULAR_APPS_CACHE_KEY | — |
| `desktop_screen_crisp.py` | yes ∅ | 1 | 1 | M | S screenframes ×1 | users, screen_activity, conversation_keyframe_jobs, frame_requests | with_rate_limit | Pinecone |
| `developer_key.py` | yes ∅ | 1 | 1 | R | S developer ×1 | dev_api_keys | — | — |
| `email_preferences.py` | yes ∅ | 2 | 2 | R+M | S telemetry ×2 | users | — | email links |
| `fleet_telemetry.py` | yes ∅ | 1 | 1 | M | S telemetry ×1 | — | create_bounded_redis_client, reserve_rate_limit | — |
| `focus_sessions.py` | yes ∅ | 6 | 6 | R+M | S workstreams ×4, S screenframes ×2 | focus_sessions, screen_activity | — | — |
| `folders.py` | yes ∅ | 9 | 9 | R+M | S folders ×9 | conversations, users, port_mutations, folders | — | — |
| `frame_requests.py` | yes ∅ | 7 | 7 | R+M | S screenframes ×7 | users, photos, conversations, frame_upload_orphans | with_rate_limit | GCS |
| `mobile_feedback.py` | yes ∅ | 1 | 1 | M | S telemetry ×1 | feedback_events, users, conversations, recording_sessions | with_rate_limit | — |
| `people.py` | yes ∅ | 1 | 1 | M | S speakers ×1 | port_mutations, users, people, people_meta | — | — |
| `phone_calls.py` | yes ∅ | 6 | 6 | R+M | S phonecalls ×6 | users, phone_numbers, pending_verifications, phone_call_config | r, rate_limit_dependency | Twilio |
| `scores.py` | yes ∅ | 2 | 2 | R | S goals ×2 | users, action_items | — | — |
| `support.py` | yes (/v1/support) | 2 | 2 | R | S supportadmin ×2 | users, hourly_usage, conversations, fair_use_state | — | Firebase |
| `updates.py` | yes ∅ | 18 | 18 | R+M | M updates ×9, S updates ×9 | desktop_release_manifests, desktop_preview_pointers, desktop_update_channels, desktop_preview_manifests | get_generic_cache, set_generic_cache, delete_generic_cache | GitHub |
| `yearly_switch.py` | yes ∅ | 1 | 1 | R | S payments ×1 | users | — | Stripe |

### CORE_NEXT

| File | Main | Six | All | Mode | Go | Firestore | Redis | External / service |
| --- | --- | ---: | ---: | --- | --- | --- | --- | --- |
| `account_cutover.py` | yes (/v1/account/cutover) | 1 | 1 | R | — | users, account_cutover | — | — |
| `account_deletion.py` | yes nested ∅ | 3 | 3 | R+M | — | account_deletions, users, channel_link_proofs | delete_cached_dev_api_key_strict, delete_cached_mcp_api_key_strict | Firebase, Pinecone, GCS, Tasks |
| `action_items.py` | yes ∅ | 19 | 19 | R+M | S actionitems ×18 | users, action_items, events, task_intelligence_control | get_task_share, store_task_share, try_accept_task_share, with_rate_limit | Pinecone, FCM |
| `agent_tools.py` | yes ∅ | 2 | 2 | R+M | — | plugins_data | get_enabled_apps, get_cached_user_geolocation, delete_app_cache_by_id, with_rate_limit | Pinecone, app tools |
| `apps.py` | yes ∅ | 60 | 61 | R+M | M appscatalog ×15 | plugins_data, plugins, testers, users | get_apps_installs_count, PUBLIC_APPROVED_APPS_CACHE_KEY, get_apps_reviews, with_rate_limit | GCS, Stripe, OAuth, webhooks |
| `batch_pipeline.py` | yes (/v2/batch-pipeline) | 14 | 14 | R+M | — | {ns}_jobs, {ns}_results, conversations | get_enabled_apps, get_user_webhook_db, user_webhook_status_db | Cloud Tasks, GPU workers, GCS |
| `batch_provider_stt.py` | yes ∅ | 1 | 1 | M | — | {ns}_jobs, conversations | get_enabled_apps, get_user_webhook_db, user_webhook_status_db | Cloud Tasks, GCS, Modulate/Soniox |
| `boundary_evidence.py` | yes ∅ | 1 | 1 | M | — | users, capture_boundary_signals, capture_boundary_state | with_rate_limit | — |
| `budget_choice.py` | yes ∅ | 2 | 2 | R+M | — | users, hourly_usage, budget_choice | with_rate_limit | — |
| `candidates.py` | yes ∅ | 10 | 10 | R+M | S stagedtasks ×6 | users, action_items, task_intelligence_control, events | create_bounded_redis_client | — |
| `canonical_task_access.py` | no | 0 | 0 | helper | — | — | — | — |
| `chat.py` | yes ∅ | 17 | 17 | R+M+S+WS | — | messages, chat_sessions, files, llm_usage | check_rate_limit, store_chat_share, get_chat_share | LLM gateway, GCS, Deepgram/Soniox |
| `chat_first.py` | yes ∅ | 4 | 4 | M | — | users, conversations, memories, action_items | — | — |
| `chat_generation.py` | yes ∅ | 1 | 1 | M | — | users, plugins_data, chat_sessions, llm_usage | get_app_cache_by_id, set_app_cache_by_id, get_cached_user_geolocation, with_rate_limit | LLM gateway, retrieval |
| `chat_receipts.py` | yes ∅ | 1 | 1 | M | — | chat_sessions, users, inbox, action_items | — | — |
| `chat_sessions.py` | yes ∅ | 13 | 13 | R+M | S chatsessions ×9 | users, chat_sessions, messages, conversations | get_app_cache_by_id, set_app_cache_by_id, with_rate_limit | LLM |
| `chat_video.py` | yes ∅ | 1 | 1 | M | — | users, files | delete_cached_signed_url, with_rate_limit | GCS |
| `conversation_finalization.py` | yes ∅ | 1 | 1 | M | — | conversation_finalization_jobs, conversations, recording_sessions | create_bounded_redis_client, get_cached_user_geolocation, get_user_webhook_db | Cloud Tasks, LLM |
| `conversation_mutations.py` | yes ∅ | 1 | 1 | M | — | conversations, mutation_receipts | — | — |
| `conversation_tasks.py` | yes ∅ | 2 | 2 | R | — | users, conversations, action_items | create_bounded_redis_client, set_credits_invalidation_signal, with_rate_limit | — |
| `conversations.py` | yes ∅ | 42 | 42 | R+M+S | S conversations ×8, S conversationwrites ×5 | users, conversations, action_items, deleted_conversations | get_enabled_apps, get_async_redis_client, create_bounded_redis_client, with_rate_limit | GCS, LLM, Pinecone, Tasks |
| `conversations_v3_tasks.py` | yes ∅ | 5 | 5 | M | — | users, conversations, deleted_conversations, conversations_v3_backfill_starts | create_bounded_redis_client | Cloud Tasks, LLM |
| `desktop_chat.py` | yes ∅ | 1 | 1 | M+S | — | users, llm_usage, chat_quota_events | check_rate_limit | OpenAI, Anthropic, Google |
| `desktop_proxy.py` | yes ∅ | 2 | 2 | M+S | — | users, llm_gateway_attempts | check_rate_limit | Vertex/Gemini |
| `desktop_realtime.py` | yes ∅ | 2 | 2 | M | — | users, llm_usage, realtime_sessions, chat_quota_events | — | OpenAI, Gemini |
| `desktop_task_gate.py` | yes ∅ | 2 | 2 | R+M | — | users | check_rate_limit | Gemini |
| `desktop_tts_updates.py` | yes ∅ | 6 | 6 | R+M+S | S voiceproxy ×3 | desktop_releases, users | check_tts_rate_limit_for_user | OpenAI |
| `enrichment.py` | yes ∅ | 2 | 2 | M | — | conversations, users, sync_reprocess_outbox, account_deletions | get_user_webhook_db, user_webhook_status_db, create_bounded_redis_client | Cloud Tasks |
| `episodes.py` | yes ∅ | 9 | 9 | R+M | — | conversations, account_deletions, episode_links, batch_pipeline_privacy | r, with_rate_limit | — |
| `goals.py` | yes ∅ | 20 | 20 | R+M | S goals ×16 | goals, action_items, users | create_bounded_redis_client, with_rate_limit | LLM |
| `knowledge_graph.py` | yes ∅ | 5 | 5 | R+M | S insights ×3 | memories, knowledge_nodes, knowledge_edges | cache_user_name, with_rate_limit | LLM |
| `listen/background_stt.py` | no | 0 | 0 | helper | — | — | — | Deepgram, Soniox |
| `listen/batch_close.py` | no | 0 | 0 | helper | — | users, conversations | — | — |
| `listen/batch_preview.py` | no | 0 | 0 | helper | — | — | — | STT |
| `listen/boundary_poll.py` | no | 0 | 0 | helper | — | users, capture_boundary_signals, capture_boundary_state | — | — |
| `listen/capture_merges.py` | no | 0 | 0 | helper | — | — | — | — |
| `listen/contracts.py` | no | 0 | 0 | helper | — | — | — | — |
| `listen/conversations.py` | no | 0 | 0 | helper | — | users, conversations, recording_sessions, conversation_finalization_projection_shards | create_bounded_redis_client, get_in_progress_conversation_id, get_async_redis_client | Cloud Tasks |
| `listen/coverage.py` | no | 0 | 0 | helper | — | users, capture_coverage | — | — |
| `listen/demand_routing.py` | no | 0 | 0 | helper | — | plugins_data, testers | PUBLIC_APPROVED_APPS_CACHE_KEY, get_user_webhook_db, user_webhook_status_db | webhooks |
| `listen/demand_switch.py` | no | 0 | 0 | helper | — | — | — | — |
| `listen/edge.py` | no | 0 | 0 | helper | — | — | — | — |
| `listen/end_checkpoint.py` | no | 0 | 0 | helper | — | — | get_async_redis_client | audio storage |
| `listen/lane_meter.py` | no | 0 | 0 | helper | — | — | — | — |
| `listen/legacy_recovery.py` | no | 0 | 0 | helper | — | — | — | STT replay |
| `listen/lifecycle_epoch.py` | no | 0 | 0 | helper | — | — | epoch_key | — |
| `listen/live_words.py` | no | 0 | 0 | helper | — | — | — | Soniox |
| `listen/local_preview.py` | no | 0 | 0 | helper | — | — | — | — |
| `listen/persistence.py` | no | 0 | 0 | helper | — | injected DB calls | injected calls | — |
| `listen/policy.py` | no | 0 | 0 | helper | — | users, conversations, meetings | get_async_redis_client, get_in_progress_conversation_id | — |
| `listen/preview_custody.py` | no | 0 | 0 | helper | — | users, conversations | — | — |
| `listen/realtime_demand.py` | no | 0 | 0 | helper | — | — | — | — |
| `listen/receiver.py` | no | 0 | 0 | helper | — | users, conversations, stt_cap_live_storage, reservations | get_async_redis_client, create_bounded_redis_client, get_user_webhook_db | STT |
| `listen/registry.py` | no | 0 | 0 | helper | — | — | get_async_redis_client | — |
| `listen/runtime.py` | no | 0 | 0 | helper | — | users, conversations, recording_sessions, account_deletions | user_webhook_status_db, get_async_redis_client, get_enabled_apps | GCS, STT, LLM |
| `listen/speaker_audio.py` | no | 0 | 0 | helper | — | — | — | — |
| `listen/speaker_queue.py` | no | 0 | 0 | helper | — | — | — | audio storage |
| `listen/speaker_rejector.py` | no | 0 | 0 | helper | — | — | — | — |
| `listen/speakers.py` | no | 0 | 0 | helper | — | users, people, conversations | cache_signed_url, get_cached_signed_url, create_bounded_redis_client | GCS |
| `listen/stt_callbacks.py` | no | 0 | 0 | helper | — | — | — | — |
| `listen/transcripts.py` | no | 0 | 0 | helper | — | users, conversations, sync_reprocess_outbox, messages | publish_proactive_message, delete_app_cache_by_id, incr_daily_notification_count | STT, push |
| `listen/watched_stream.py` | no | 0 | 0 | helper | — | — | — | STT |
| `memories.py` | yes ∅ | 18 | 18 | R+M | S pilot ×2, S memories ×1 | users, memories, memory_review_queue, memory_items | can_update_persona, set_persona_update_timestamp, delete_app_cache_by_id, with_rate_limit | Pinecone, LLM |
| `memory_product.py` | yes ∅ | 3 | 3 | R | — | users, memories, memory_source_replacements, memory_review_queue | — | — |
| `notifications.py` | yes ∅ | 4 | 4 | M | S usernotifications ×2 | users, fcm_tokens, chat_sessions, plugins_data | get_enabled_apps, get_app_cache_by_id, set_app_cache_by_id | FCM |
| `omni_relay.py` | yes ∅ | 1 | 1 | WS | — | users, llm_usage, chat_quota_events, llm_gateway_attempts | — | OpenAI, Gemini, Deepgram |
| `payment.py` | yes ∅ | 22 | 22 | R+M | S payments ×2 | users, action_items, conversations, memories | set_user_app_subscription_customer_id, get_generic_cache, set_generic_cache | Stripe, webhooks |
| `pendant_journal.py` | yes ∅ | 2 | 2 | R+M+WS | — | pendant_journal_work, epochs, users, intents | check_rate_limit | — |
| `pending_work.py` | yes ∅ | 6 | 6 | R+M | S workstreams ×3 | users, conversations, attempts, processing_retry_claims | r | processing jobs |
| `recording_speakers.py` | yes ∅ | 2 | 2 | R+M | — | conversations, users, people | — | — |
| `review.py` | yes ∅ | 13 | 13 | R+M | S review ×3 | users, action_items, review_changes, review_do_not_redo | create_bounded_redis_client, with_rate_limit | — |
| `screen_frames.py` | yes ∅ | 8 | 8 | R+M | S screenframes ×7 | screen_frames, conversations | get_conversation_uid, get_screen_frame_adjudication_response, reserve_screen_frame_adjudication_attempt, with_rate_limit | GCS, LLM |
| `search.py` | yes ∅ | 1 | 1 | R | — | users, conversations, memories, people | — | — |
| `speaker_labels.py` | yes ∅ | 2 | 2 | R+M | — | users, conversations, people, speaker_recurring_voices | create_bounded_redis_client | GCS |
| `speaker_tag_prompts.py` | yes ∅ | 9 | 9 | R+M | S speakers ×4 | users, conversations, people, speaker_tag_prompts | get_generic_cache, set_generic_cache, with_rate_limit | audio storage |
| `speech_profile.py` | yes ∅ | 7 | 7 | R+M | S speakers ×1 | users, people, people_meta | get_speech_profile_duration, set_speech_profile_duration, cache_signed_url | Deepgram, GCS |
| `staged_tasks.py` | yes ∅ | 10 | 10 | R+M | S stagedtasks ×4 | users, action_items, task_intelligence_control, events | create_bounded_redis_client | — |
| `stt.py` | yes ∅ | 1 | 1 | M | — | users, hourly_usage, sync_content_ledger, llm_usage | with_rate_limit | Deepgram, Modulate |
| `sync.py` | yes ∅ | 16 | 16 | R+M+S | — | conversations, {ns}_jobs, sync_content_ledger | sync_job:, sync_job_lock: | GCS, Tasks, Pub/Sub, STT |
| `tools.py` | yes ∅ | 9 | 9 | R+M | — | users, action_items, conversations, events | cache_user_name, with_rate_limit | Pinecone |
| `transcribe.py` | yes ∅ | 3 | 3 | WS | — | users, conversations, recording_sessions, hourly_usage | user_webhook_status_db, get_enabled_apps, has_credit_limit_notification_been_sent | STT, GCS, Tasks |
| `tts.py` | yes ∅ | 4 | 4 | R+M+S | S voiceproxy ×3 | users | check_tts_rate_limit_for_user | ElevenLabs, Gemini |
| `users.py` | yes ∅ | 80 | 80 | R+M+S | S users ×18, S usercontent ×23, S entitlements ×6, S usernotifications ×6 | users, conversations, hourly_usage, daily_summaries | disable_user_webhook_db, try_acquire_job_run_lock, with_rate_limit | Stripe, GCS, Tasks, FCM, LLM |
| `workstreams.py` | yes ∅ | 11 | 11 | R+M | S workstreams ×8 | users, events, action_items | create_bounded_redis_client | — |

### LONG_TAIL_DEFER

| File | Main | Six | All | Mode | Go | Firestore | Redis | External / service |
| --- | --- | ---: | ---: | --- | --- | --- | --- | --- |
| `__init__.py` | no | 0 | 0 | helper | — | — | — | — |
| `api_key_management.py` | yes ∅ | 7 | 7 | R+M | S developer ×3 | dev_api_keys, mcp_api_keys, users | delete_cached_dev_api_key_strict, delete_cached_mcp_api_key_strict | — |
| `app_review_config_sweep.py` | yes ∅ | 2 | 2 | M | — | app_review_config | POPULAR_APPS_CACHE_KEY, PUBLIC_APPROVED_APPS_CACHE_KEY, rate_limit_dependency | — |
| `calendar_meetings.py` | yes ∅ | 4 | 4 | R+M | S integrations ×2 | users, meetings | — | Google Calendar |
| `calendar_onboarding.py` | yes ∅ | 3 | 3 | R+M | S integrations ×1 | users, integrations | — | Google OAuth |
| `candidate_integration_sweep.py` | yes ∅ | 1 | 1 | M | — | candidate_integration_sweep_state, candidate_integration_outbox, users | — | task providers |
| `desktop_core.py` | yes ∅ | 5 | 5 | R | M desktop ×4 | — | r.ping | — |
| `desktop_prompts.py` | yes ∅ | 1 | 1 | R | — | desktop_prompts | — | — |
| `developer.py` | yes ∅ | 29 | 29 | R+M | S developer ×10 | users, conversations, action_items, deleted_conversations | create_bounded_redis_client, get_user_preferred_app, can_update_persona, with_rate_limit | GCS, Pinecone, FCM |
| `developer_read.py` | yes nested ∅ | 5 | 5 | R | S developer ×3 | users, memories, screen_activity, conversations | r | Pinecone |
| `developer_segments.py` | no | 0 | 0 | helper | — | — | — | — |
| `developer_segments_models.py` | no | 0 | 0 | helper | — | — | — | — |
| `device_diagnostics.py` | yes ∅ | 4 | 4 | R+M | S supportadmin ×2 | users, mobile_chunk_diagnostics | r, with_rate_limit | GCS |
| `dream_cohort.py` | yes ∅ | 1 | 1 | M | — | users | — | — |
| `dream_report.py` | yes ∅ | 2 | 2 | R+M | — | users, dream_runs, dream_due, review_changes | — | Firebase |
| `dream_sweep.py` | yes ∅ | 2 | 2 | M | — | users, review_changes, dream_due, review_do_not_redo | — | scheduler |
| `error_class_sweep.py` | yes ∅ | 1 | 1 | M | — | — | errclass:baseline, errclass:alerted | Cloud Logging, alerts |
| `fair_use_admin.py` | yes ∅ | 8 | 8 | R+M | S supportadmin ×5 | users, fair_use_state, fair_use_events | r, rate_limit_dependency | — |
| `feedback_admin.py` | yes ∅ | 5 | 5 | R+M | S supportadmin ×3 | feedback_reports, feedback_events, users, messages | — | Firebase |
| `google_calendar.py` | yes ∅ | 4 | 4 | R+M | — | users, integrations, conversations | with_rate_limit | Google Calendar |
| `imports.py` | yes ∅ | 7 | 7 | R+M | S integrations ×2 | import_jobs, users, conversations, people | cache_user_name, release_capture_day, try_mark_capture_day, with_rate_limit | import providers |
| `integration.py` | yes ∅ | 7 | 7 | R+M | S integrations ×4 | users, plugins_data, memories, conversations | get_enabled_apps, PUBLIC_APPROVED_APPS_CACHE_KEY, get_user_preferred_app | app integrations |
| `integrations.py` | yes ∅ | 7 | 7 | R+M | S integrations ×1 | users, integrations | r, with_rate_limit | OAuth, Google, LLM |
| `listen/__init__.py` | no | 0 | 0 | helper | — | — | — | — |
| `listen/parity_capture.py` | no | 0 | 0 | helper | — | — | — | — |
| `listen/parity_pack_export.py` | no | 0 | 0 | helper | — | — | — | GCS |
| `listen/parity_telemetry.py` | no | 0 | 0 | helper | — | — | — | — |
| `mcp.py` | yes ∅ | 25 | 25 | R+M | S mcprest ×2 | users, mcp_oauth_grants, people, memories | can_update_persona, set_persona_update_timestamp, delete_app_cache_by_id, with_rate_limit | Pinecone, OAuth |
| `mcp_sse.py` | yes ∅ | 18 | 25 | R+M | — | mcp_oauth_grants, mcp_oauth_authorization_codes, mcp_oauth_refresh_tokens, mcp_oauth_access_tokens | bounded_redis, cache_mcp_api_key_auth_context, claim_mcp_key_first_use | MCP, OAuth, Pinecone |
| `memory_admin.py` | yes ∅ | 2 | 2 | R+M | — | memory audit (dynamic) | — | — |
| `messaging.py` | yes ∅ | 5 | 5 | R+M | S integrations ×1 | chat_sessions, inbox, channel_link_proofs, users | try_acquire_goal_extraction_lock, get_app_cache_by_id, set_app_cache_by_id, with_rate_limit | messaging adapters, webhooks |
| `monthly_switch.py` | yes ∅ | 1 | 1 | M | — | users, fair_use_state, action_items, conversations | create_bounded_redis_client, release_token_lock, set_credits_invalidation_signal | Stripe |
| `new_owner_offer.py` | yes ∅ | 4 | 4 | R+M | S payments ×1 | new_owner_offers, users | get_generic_cache, set_generic_cache | Tasks, push |
| `oauth.py` | yes ∅ | 2 | 2 | R+M | — | plugins_data, testers | enable_app, increase_app_installs_count, get_user_paid_app | app OAuth |
| `paywall_tests.py` | yes ∅ | 1 | 1 | M | — | users | — | — |
| `pipeline_ledger.py` | yes (/v2/pipeline-ledger) | 2 | 2 | R | — | pipeline_ledger, users, conversations | — | — |
| `play_billing.py` | yes ∅ | 3 | 3 | M | — | play_subscription_purchases, users, play_billing_accounts, action_items | set_credits_invalidation_signal, with_rate_limit | Google Play, Pub/Sub |
| `public_shared_conversation_chat.py` | yes ∅ | 1 | 1 | M | — | users, conversations | check_rate_limit, get_conversation_uid | LLM gateway |
| `redeem_code.py` | yes ∅ | 2 | 2 | M | — | promotion_code_redemptions, users | with_rate_limit | Stripe |
| `referrals.py` | yes ∅ | 7 | 7 | R+M | S payments ×2 | users, account_deletions | create_bounded_redis_client | webhooks |
| `retention_offer.py` | yes ∅ | 4 | 4 | R+M | S payments ×1 | users | r | Stripe |
| `spaces.py` | yes ∅ | 4 | 4 | R+M | S review ×1 | — | with_rate_limit | Postgres cells |
| `storefront.py` | yes ∅ | 1 | 1 | R | — | users, hourly_usage, app_review_config, monthly_usage_totals | get_generic_cache, set_generic_cache, POPULAR_APPS_CACHE_KEY, with_rate_limit | Stripe |
| `summary_auto_retry.py` | yes ∅ | 1 | 1 | M | — | users, conversations, processing_retry_claims, attempts | — | Cloud Tasks |
| `support_ops.py` | no (/v1/support) | 16 | 16 | R+M | — | users, conversations, hourly_usage, legal_holds | — | Firebase |
| `task_integrations.py` | yes ∅ | 16 | 16 | R+M | S taskintegrations ×2 | users, task_integrations | r | Google Tasks, ClickUp, Asana, Todoist |
| `task_recommendations.py` | yes ∅ | 8 | 8 | R+M | S taskintegrations ×6 | users, task_snapshot_receipts, task_recommendation_decisions, task_attention_overrides | — | LLM |
| `wrapped.py` | yes ∅ | 2 | 2 | R+M | S insights ×1 | users, action_items, conversations, wrapped | with_rate_limit | — |
| `x_connector.py` | yes ∅ | 6 | 6 | R+M | S integrations ×2 | users, integrations, x_connector_users, x_posts | r | X OAuth/API |

### DELETE_CANDIDATE

| File | Main | Six | All | Mode | Go | Firestore | Redis | External / service |
| --- | --- | ---: | ---: | --- | --- | --- | --- | --- |
| `chat_first_e2e.py` | harness (/v1/dev-harness/chat-first) | 3 | 3 | R+M | — | goals, users, task_intelligence_control, action_items | — | — |
| `daily_summary_e2e.py` | harness (/v1/dev-harness/daily-summary) | 1 | 1 | M | — | users, daily_summaries | — | — |
| `desktop_agent_vm.py` | yes ∅ | 3 | 3 | stub | M desktop ×3 | — | — | — |
| `desktop_deprecated.py` | no ∅ | 0 | 0 (+130 loop) | stub | — | — | — | — |
| `proactivity.py` | yes ∅ | 2 | 2 | stub | M edge ×2 | — | with_rate_limit | — |
| `retired_app_client_contracts.py` | yes ∅ | 8 | 8 | stub | M edge ×8 | — | — | — |
| `retired_desktop_proactivity.py` | no ∅ | 1 | 1 | stub | — | — | — | — |

## Partial file lookup

For each file with a mixture of matched and unmatched declarations, these are the **matched** Python decorator lines at the pinned revision. Subtract them before designing the next slice. The package counts above separate main and staged. The action-items remainder is shadowed.

| File | Matched lines in Python | Unmatched declarations |
| --- | --- | ---: |
| action_items.py | actionitems 209, 240, 259, 376, 582, 699, 715, 751, 762, 845, 898, 921, 957, 981, 1028, 1103, 1122, 1151 | 1 |
| api_key_management.py | developer 27, 40, 94 | 4 |
| apps.py | appscatalog 611, 623, 629, 706, 782, 916, 929, 1373, 1469, 1610, 1643, 1653, 1713, 1720, 2720 | 46 |
| calendar_meetings.py | integrations 140, 167 | 2 |
| calendar_onboarding.py | integrations 62 | 2 |
| candidates.py | stagedtasks 191, 236, 257, 334, 363, 382 | 4 |
| chat_sessions.py | chatsessions 130, 138, 149, 160, 172, 215, 239, 280, 382 | 4 |
| conversations.py | conversations 1437, 1747, 1775, 1843, 2147, 2157, 2530, 3101 · conversationwrites 1925, 2112, 2540, 2884, 3088 | 29 |
| desktop_core.py | desktop 76, 77, 82, 107 | 1 |
| desktop_tts_updates.py | voiceproxy 288, 299, 316 | 3 |
| developer.py | developer 416, 880, 1268, 1312, 1358, 1504, 1765, 2884, 2909, 3040 | 19 |
| developer_read.py | developer 144, 152, 166 | 2 |
| device_diagnostics.py | supportadmin 129, 158 | 2 |
| fair_use_admin.py | supportadmin 127, 141, 204, 226, 268 | 3 |
| feedback_admin.py | supportadmin 83, 92, 149 | 2 |
| goals.py | goals 46, 53, 64, 74, 88, 120, 143, 163, 186, 194, 216, 225, 242, 257, 265, 369 | 4 |
| imports.py | integrations 267, 311 | 5 |
| integration.py | integrations 209, 267, 392, 579 | 3 |
| integrations.py | integrations 297 | 6 |
| knowledge_graph.py | insights 183, 228, 347 | 2 |
| mcp.py | mcprest 948, 1114 | 23 |
| memories.py | memories 984 · pilot 480, 713 | 15 |
| messaging.py | integrations 42 | 4 |
| new_owner_offer.py | payments 58 | 3 |
| notifications.py | usernotifications 35, 65 | 2 |
| payment.py | payments 607, 879 | 20 |
| pending_work.py | workstreams 58, 191, 219 | 3 |
| referrals.py | payments 50, 60 | 5 |
| retention_offer.py | payments 39 | 3 |
| review.py | review 125, 173, 188 | 10 |
| screen_frames.py | screenframes 166, 181, 342, 363, 378, 391, 404 | 1 |
| spaces.py | review 177 | 3 |
| speaker_tag_prompts.py | speakers 54, 62, 148, 168 | 5 |
| speech_profile.py | speakers 83 | 6 |
| staged_tasks.py | stagedtasks 317, 470, 476, 500 | 6 |
| task_integrations.py | taskintegrations 233, 247 | 14 |
| task_recommendations.py | taskintegrations 174, 190, 206, 222, 243, 264 | 2 |
| tts.py | voiceproxy 65, 73, 78 | 1 |
| users.py | entitlements 1290, 1947, 1957, 2690, 2710, 3054 · usercontent 568, 593, 598, 604, 619, 633, 744, 766, 786, 810, 903, 917, 930, 2260, 2294, 2390, 2414, 2429, 2447, 2572, 2902, 2910, 2924 · usernotifications 1986, 2008, 2626, 2642, 2778, 2783 · users 352, 364, 526, 665, 671, 708, 733, 1014, 1020, 1031, 1061, 1068, 1227, 1244, 1270, 1276, 2866, 2871 | 27 |
| workstreams.py | workstreams 103, 128, 151, 172, 195, 225, 240, 271 | 3 |
| wrapped.py | insights 52 | 1 |
| x_connector.py | integrations 155, 160 | 4 |
