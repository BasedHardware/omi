# Rebuild or erase the day summaries of a deleted conversation

A day summary keeps the text it was written with. When its owner deleted a conversation it names, reads hid the
whole summary for good, and the text stayed stored. Now each such summary is written again from the conversations
that still live, or erased. Until then it stays hidden, as before.

## Path

1. The commit that first records the owner's delete also writes one `daily_summary_rebuild_jobs` row, due in 10
   minutes. It looks at `deleted_by_owner` on the new tombstone. A merge or a repair does not set it, a repeated
   delete creates no tombstone, and a deletion accepted before this shipped has no row, so none of them owes
   anything. Until the delete routes set the field, nothing is owed at all.
2. The purge reconciler (`utils/conversations/deletion_batch_purge.py`) sends the row to backend-sync on the
   conversation-erasure queue as `kind=daily_summary`: one row per owner and pass, ten owners at most.
3. `utils/other/daily_summary_rebuild.py` takes every row the owner has. It settles each summary that names one of
   the deleted conversations, in the fields reads check (`database/conversation_sources.py`), newest first. It also
   drops the ids from `carry_conversation_ids`, which needs no model.
4. The write re-reads the summary, and the tombstones of everything the new text names, in one transaction. A
   conversation deleted during the model call sends the summary back for another run.

| Outcome | When |
|---|---|
| `rebuilt` | Same id, date, creation time, sharing, delivery mark and window |
| `erased_nothing_left` | No living conversation with content |
| `erased_no_entitlement` | The daily job would not write one for this person either |
| `erased_over_limit` | More than 10 summaries of one person in a day |
| `erased_failed` | Four tries failed, over about 7 hours |
| `erased_replaced` | The person made a new summary of that date after the deletion |
| `retry`, `held`, `unreadable`, `debounced`, `no_summary`, `carry_dropped` | See `utils/observability/daily_summary_rebuild_reasons.py` |

They are the labels of `omi_daily_summary_deletion_rebuild_total`.

## Rules

- A legal hold is checked by `legal_holds.background_erase_gate`, as for other background erases: no hold can be
  placed while a write is possible. Under a hold nothing is written and the row is checked again hourly. When the
  hold cannot be read, nothing is written and the row is due again in 10 minutes. Neither counts as a try.
- A try is counted before it starts, so a worker that keeps dying also ends in the erase.
- Nothing is announced: no push, webhook, task or memory.
- Summaries quarantined as recorded before pairing are left alone. They have a hold of their own.

`DAILY_SUMMARY_REBUILD_AFTER_DELETION_ENABLED` (default on) stops both writing and running rows. Set it on backend
and backend-sync. Rows wait while it is off, and a deletion accepted then owes nothing later.

An older backend-sync drops the unknown kind, and the row is sent again later.
