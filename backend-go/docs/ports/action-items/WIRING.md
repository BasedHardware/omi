# Wiring: the worker side of `action_item_effects`

The request side is built and tested (`internal/adapters/actionitemstore/effects.go`). This is
what the worker has to do. Nothing here is built; the request is
`requests/effects-job-family.md`.

## The job

| | |
| --- | --- |
| Kind | `action_item_effects` (`actionitemstore.EffectsKind`), format 1, one step `reconcile` |
| Key | `action_item_effects:{operation}:{chunk}`, or `…:{chunk}:{id}` for a reused `Idempotency-Key` (`actionitemstore.EffectsKey`) |
| Tenant | the owner uid |
| Meta | `{"ids": [...], "effects": [...], "admitted_at": "...", "completion_marker": "..."?}`: references only, never task text |
| Admission | inserted `Initializing`; `Activate` after the write returned; removed again when this request inserted it and changed nothing |

## The handler, in order

1. **If the claimed job is still `Initializing`:** when `now < admitted_at + 300 s`
   (`actionitemstore.EffectsSettleAfter`), yield until then and do nothing else. After that
   instant the admission can no longer commit (a Firestore transaction cannot commit more than
   270 s after it began), so reconcile and settle as below. This is the custody rule: the absence
   of an `Activate` is not proof that the write did not commit.
2. **Read each id** in one `docstore.FencedRead` for the tenant. `docstore.ErrOwnerDeleting` is a
   hold, not a success: the erase owns the documents and the job row.
3. **For each id and each named effect, make the derived store match the row.** Every step is
   state-derived, so running the job twice, late, or for a write that never committed is harmless.

| Effect | Row present | Row absent or soft-deleted | Python today |
| --- | --- | --- | --- |
| `vector` | upsert the description under the item id, keyed by the job's operation | delete the vector | `upsert_action_item_vector`, `delete_action_item_vector` in the request |
| `reminder` | `rules.ReminderFor(row)`: schedule message for an open item with a due time, else cancel message | cancel message | `sync_action_item_reminder`, `send_action_item_deletion_message` |
| `task_sync` | for an open item, run the task-integration auto sync, skipping Apple Reminders | nothing | executor submission after the response (`routers/action_items.py:421-427`) |
| `proactivity` | nothing | purge proactivity items sourced from the task | `database/proactivity.py:711-727` |
| `followup` | when completed, record the follow-up outcome | nothing | `database/action_items.py:1328-1334` |
| `dream` | mark the item dirty for the Dream agent when its mode is not off | the same | `database/dream_dirty.py:32-62` |
| `share_completion` | when the row is completed, has `shared_from.sender_uid`, and its `completed_at` equals `completion_marker`: one push to the sharer, `rules.CompletionNotice(recipient name, description)`, keyed by the job's operation | nothing | `routers/action_items.py:880-892` |

4. **Settle.** A provider failure is a retry with the queue's backoff; the job never holds
   provider payloads or error text.

## What apid and workerd must do

- `cmd/apid`: open the queue declaring `actionitemstore.EffectsDeclaration()` and set
  `builder.Queue`; `mountActionitems` refuses to serve without it.
- `cmd/workerd`: declare the kind with the handler's causes and run it.
- A Go writer of `users/{uid}/action_items` outside this unit (finalization, when it starts
  writing action items) must bracket its commit with `actionitemstore.Store.Invalidator().Begin`
  so the two caches stay coherent, and must enqueue its own effects.

## Not decided here

- Where the `Task Assignee Corrected` event goes (`requests/product-telemetry.md`).
- Whether a deleted conversation's items get reminder cancels: Python's
  `DELETE /v1/conversations/{id}/action-items` sends none (`routers/action_items.py:1004-1025`),
  and `rules.EffectsOf(MutationDeleteConversation)` reproduces that. Adding `reminder` there is a
  one-word change in `rules/decide.go` and a behaviour change for the client; it is not made.
