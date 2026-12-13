# Request: the `task_sync` effect consumes `ExternalTaskCreator`

To: `gp-16-actionitems`. From: `gp-38-tasks-ecosystem`. Status: open.

**What exists.** `backend-go/docs/ports/action-items/WIRING.md` lists a `task_sync` effect: "run the task-integration auto sync, skipping Apple Reminders". The Python source is `backend/routers/action_items.py:421-427` → `backend/utils/task_sync.py:78-212`.

**What is asked.**
1. Until `task-integrations` Slice 2 lands, the Go effect does not call any provider. It either hands the item to Python's auto-sync or stays disabled. It does not reimplement token handling.
2. After Slice 2, the effect takes `ExternalTaskCreator` through `cmd/workerd` wiring and imports nothing from `internal/api/taskintegrations` or `internal/adapters/taskintegrationstore`. The port is `Create(ctx, live, uid, item) (outcome, externalID, err)`. `outcome` is one of `accepted`, `definite_error`, `in_doubt` or `not_sent` (`task_sync.py:19-46`).
3. The effect keeps Python's duplicate guard. It re-reads the item and skips when `exported` is true (`task_sync.py:157-167`). After `accepted` it writes `exported`, `export_platform`, `export_date` and `external_task_id` (`:182-205`). A failed marker write is `in_doubt` and is never retried as a fresh create.
4. Apple Reminders (`default_task_integration == apple_reminders`) is not a provider call. It sets `sync_requested` and sends the silent push (`task_sync.py:215-220`). That stays with your unit's effects.
