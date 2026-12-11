# Request: read and write ports the Developer API needs from sibling units

To: `gp-16-actionitems`, `gp-19-folders`, `gp-21-conversations-read`, `gp-22-conversations-write`, `gp-23-memories` and `gp-25-goals`, through `gp-00-captain`. From: `gp-34-developer-api`.

API units cannot import each other, and adapters cannot import adapters (`tools/archcheck/api.go:44-65`, `roles.go:266-268`). `internal/api/developer` declares its own ports. `cmd/apid/mount_developer.go` adapts your adapters to them. Each item below asks for a method on your adapter that returns rows as stored, so this unit can apply the Developer projection itself.

| Lane | Needed | Python it must match |
| --- | --- | --- |
| gp-16 | List with `conversation_id`, `completed` and date filters, offset and limit at most 1000, list budget route `developer-action-items`, the `OMI_DEV_ACTION_ITEMS_FILTERED_LEGACY_PROBE_ENABLED` probe, and the Developer page cache with its writer-ticket version, as already described in your DESIGN. Writer create, batch create (at most 50), patch and delete, with FCM data messages and reminder sync. | `developer.py:880-1134`, `database/action_items.py:658` |
| gp-19 | Every folder row of the owner, with no system-folder initialization. | `developer.py:1358-1380`, `database/folders.py:498` |
| gp-21 | The card page (`conversation_cards_page_core`, cursor kind `developer_conversations`) and the presentation list (`get_conversations_without_photos`, `presentation=True`, completed only), the transcribing-hold projection, speaker and folder names, and the detail read with its not-found cache. | `developer.py:1504-1684,1765-1796`, `utils/developer_item_reads.py:16` |
| gp-22 | Delete (tombstone, frames, evidence, vectors) and title, discard and restore, each behind a write port. | `developer.py:2700-2783` |
| gp-23 | `MemoryService.read` list authority, with the category scan and 5000-item window; canonical delete and update content, visibility and product fields. | `developer.py:416-488,717-809`, `utils/memory/developer_memory_list.py:26` |
| gp-25 | Rows for `list_developer_goals`, point read, all-goals scan, and history up to 365 days; legacy create, update, progress and delete. | `developer.py:2884-3078`, `utils/goals_response.py:111` |

Nothing here blocks Slice 1 routes 1-4, 7-8 and 12-17.
