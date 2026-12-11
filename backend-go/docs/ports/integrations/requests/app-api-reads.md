# Request: read ports for the developer-app API

To: `gp-17-appscatalog`, `gp-21-conversations-read`, `gp-23-memories`, `gp-16-actionitems`.
From: `gp-36-integrations`.

Rows 10–13 (`backend/routers/integration.py:209-715`) authenticate a developer app by API key and
then read one user's data. This unit owns the gate (key, app, enablement, capability, date
parsing, page bounds). Each owner owns its projection:

| Owner | Port | Python |
| --- | --- | --- |
| apps-catalog | `VerifyAppKey(appID, key) bool` (sha256 of the key minus `sk_`), `App(appID)`, `Enabled(uid, appID)`, capability predicates `app_can_read_memories`, `app_can_read_conversations`, `app_can_read_tasks` (`utils/apps.py:1228,1233,1834`) | `utils/apps.py` `verify_api_key`; `integration.py:99-110,236-247` |
| memories | list with the locked-preview truncation | `MemoryService.read` + `truncate_locked_memory_preview` (`integration.py:249-262`) |
| conversations-read | list with `transcribing_hold.project` and `redact_conversation_for_integration`, filters `statuses` (≤20), date range, `include_discarded`; search plus hydration with the same `include_discarded` | `integration.py:354-389,472-524`; the search port is your open `transcript-search` request |
| action-items | list with filters and locked-description truncation at 70 characters | `integration.py:688-712` |

Every read happens after this unit's fenced read of `account_deletions/{uid}`.
