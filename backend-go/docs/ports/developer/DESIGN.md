# Developer API GET routes

DESIGN: The developer unit declares 17 unmounted GET routes. The Python references
below are relative to backend/routers at f2f51d2640. The table describes the
Python read dependencies, including those supplied by sibling ports at cutover.

K denotes a developer key. A cold lookup updates credential metadata even if the
handler only reads. This makes all 14 K routes mutations under the apix effect
policy, including routes that also populate derived caches. F denotes Firebase.
Its two inventory reads report metadata repairs as metrics only. The scope
contract is static. No route qualifies for the cache-only effect.

## Route inventory

| # | Method and path | Python | Auth, scope | Buckets | Reads | Effect |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | GET `/v1/dev/key` | `developer_key.py:15-41` | K, none | `dev:key_read` 120/h, keyed `app:developer_api:key:{key_id}` | `dev_api_keys/{key_id}` | EffectMutation |
| 2 | GET `/v1/dev/keys` | `api_key_management.py:94-104` | F | none | `dev_api_keys where user_id==uid` | EffectPureRead |
| 3 | GET `/v1/mcp/keys` | `api_key_management.py:27-37` | F | none | `mcp_api_keys where user_id==uid` | EffectPureRead |
| 4 | GET `/v1/mcp/keys/scopes` | `api_key_management.py:40-49` | F | none | none (static `connector_access("mcp_api_key")`) | EffectPureRead |
| 5 | GET `/v1/dev/user/memories` | `developer.py:416-488` | K, `memories:read` | `dev:memories_read` 120/h | grant doc, `MemoryService.read` (`utils/memory/developer_memory_list.py:26`), encrypted page cache | EffectMutation |
| 6 | GET `/v1/dev/user/action-items` | `developer.py:880-935` | K, `action_items:read` | `dev:action_items_read` 120/h | `action_items_db.get_action_items` (`database/action_items.py:658`), developer page cache | EffectMutation |
| 7 | GET `/v1/dev/user/daily-summaries` | `developer.py:1268-1309` | K, `conversations:read` | `dev:conversation_reads_total` 60/h, then `dev:conversations_read` 60/h | `read_daily_summary_page` (`utils/daily_summary_validation.py:73`) | EffectMutation |
| 8 | GET `/v1/dev/user/daily-summaries/{summary_id}` | `developer.py:1312-1355` | K, `conversations:read` | total, then `dev:conversation_detail_read` 60/h | not-found cache, one summary doc | EffectMutation |
| 9 | GET `/v1/dev/user/folders` | `developer.py:1358-1380` | K, `conversations:read` | total, then `dev:conversations_read` | `folders_db.get_folders` (`database/folders.py:498`); never initializes system folders | EffectMutation |
| 10 | GET `/v1/dev/user/conversations` | `developer.py:1504-1684` | K, `conversations:read` | total, then `dev:conversations_read`, plus `dev:conversation_transcript_read` 25/h when `include_transcript=true` | card page (`mcp_server/handlers/conversations.py:72`) or `get_conversations_without_photos`, speaker and folder names, page cache | EffectMutation |
| 11 | GET `/v1/dev/user/conversations/{conversation_id}` | `developer.py:1765-1796` | K, `conversations:read` | total, then `dev:conversation_detail_read`, plus transcript bucket when asked | `read_conversation_item` (`utils/developer_item_reads.py:16`), not-found cache | EffectMutation |
| 12 | GET `/v1/dev/user/goals` | `developer.py:2884-2906` | K, `goals:read` | `dev:goals_read` 120/h | `list_developer_goals` (`utils/goals_response.py:111`) | EffectMutation |
| 13 | GET `/v1/dev/user/goals/{goal_id}` | `developer.py:2909-2939` | K, `goals:read` | `dev:goals_read` | point read with not-found cache, or a full `get_all_goals` scan when the cache is off (`database/goals.py:382,439`) | EffectMutation |
| 14 | GET `/v1/dev/user/goals/{goal_id}/history` | `developer.py:3040-3058` | K, `goals:read` | `dev:goals_read` | `get_goal_history` (`database/goals.py:687`), at most 365 days | EffectMutation |
| 15 | GET `/v1/dev/user/people` | `developer_read.py:144-149` | K, `people:read` (opt-in) | `dev:conversations_read` only, not the total | `mcp_server/handlers/other.py:134` | EffectMutation |
| 16 | GET `/v1/dev/user/profile` | `developer_read.py:152-163` | K, `profile:read` (opt-in) | `dev:conversations_read` only | `users_db.get_ai_user_profile` (`mcp_server/handlers/profile.py:9`) | EffectMutation |
| 17 | GET `/v1/dev/user/screen-activity` | `developer_read.py:166-208` | K, `screen_activity:read` (opt-in) | `dev:conversations_read` only | `screen_activity_core` (`mcp_server/handlers/other.py:340`), released `developer_screen_activity` cursor | EffectMutation |

## Implicit state

The only global collections are `dev_api_keys` and `mcp_api_keys`. Before tenant
admission, authentication looks up one developer credential by the SHA-256 hash
of the secret suffix. The principal takes the document ID and stored owner.
Introspection checks that owner again. Both inventory queries filter on the
authenticated tenant and project public metadata. All reads under users go
through `docstore.ReadTenant`, including grant checks and cursor continuations.

The shared Redis revocation marker is permanent. A positive context expires
after one hour. Cache hits use four GETs. Successful misses use five GETs,
one Lua fill, one Firestore query and one existing-document update. Missing
and null scopes confer the legacy read grant. An explicit empty list grants
no scoped reads. Scope admission precedes the ordered buckets.

## Approved differences

Go serves a recap through `DailySummaryResponse`'s declared fields and the usable extras
listed in `internal/adapters/devapistore/README.md` (Recap fields). It leaves out these
stored bookkeeping fields: `carry_conversation_ids`, `notification_delivery_completed` and
`hidden`. The developer-read replay reports each as a known difference, never as a failure,
and excuses no other field.

## Crash and race table

| Event | Outcome |
| --- | --- |
| Credential disappears before update | The update fails and no positive entry is published. Go delays the fill until after the update, unlike Python. |
| Revoke overlaps a lookup | Atomic fill checks the marker. The final marker check denies a revoked key and fails closed on an unreadable marker. |
| Deletion overlaps a tenant read | The tenant transaction reads the deletion marker in the same snapshot as the content. |
| A bucket is unavailable | Admission fails with 503 before content is read. |
| A recap scan runs out of documents | Return 503 instead of a misleading partial result. Malformed and skipped rows consume budget. |
| A screen cursor changes owner or filters | Reject it before scanning. The scan uses the authenticated tenant and the requested filters. |

See [cutover dependencies](SLICE-1.md) and [fixture provenance](ORACLE.md).
