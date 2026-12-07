# v3 head set-aside for closure budgets (#27655)

On Dec 7, about 100 owners held 41,143 recordings pending for more than a day: their builder was parked
on a deterministic conflict. `_oldest_pending` seeds the same recording on every backoff, so one head
froze each owner's builder. The size quarantine only covers `document_too_large`.

`CONVERSATIONS_V3_HEAD_SET_ASIDE` (default off, so nothing changes until it is bound on) extends the size
quarantine's set-aside to the two closure budgets, `v3_derived_budget` and `v3_source_closure_budget`
(31 of those owners, 22,536 of the rows):

- **Attribution** costs no extra load. The bounded ladder already ends with two single-seed lanes: one
  pending seed alone, and the unlocked work with no pending seed. A pass names the head only when the
  pending-seed lane overflowed the budget and, in the same pass, the lane without it loaded inside the
  budget. The lease's open window is loaded by both lanes, so an open window that overflows on its own
  names nobody and the owner parks as today.
- **Count.** The lease keeps the run in `v3_blocked_head` (`id`, `reason`, `passes`, `count`). After
  `HEAD_SET_ASIDE_PASSES` (5) parks in a row on the same head for the same reason, the head joins
  `v3_size_quarantine`. Five is the first park at the one-hour backoff ceiling: the escalating retries
  (5, 10, 20 and 40 minutes) are used up and the owner would otherwise only be retried hourly, forever.
  A different head, a different reason, a commit or any unattributed park restarts the run.
- **Set aside like a size quarantine.** Same list (at most 64 ids), same 24 hour hold, same skips in
  seeding, the pass chain and the sweep, same pruning of ids that stopped being pending.
  `v3_set_aside_reason` records why each head is listed. The recording stays `v3_pending`. When its hold
  lapses it is seeded again; if it overflows the same way it is set aside on that attempt.
- **Signals.** `omi_conversations_v3_set_aside_total{reason,outcome}` counts set-asides of both kinds
  (`set_aside`, or `full` when the list had no room). A head set-aside also records
  `omi_fallback_total{component="conversations_v3",to_mode="head_set_aside"}`, degraded or exhausted.

## Reasons left parked

- `account_deletion` blocks the builder on purpose and is never set aside.
- `target_exists` and `target_deleted` stay parked. The planned id is derived from the window start. It
  is the only fence against recreating a deleted or already written conversation when the deleted spans
  for it are missing. Planning the same stretch without the head gives a different start and so a
  different id, which that fence would not catch. This needs the cause of the collisions first.
- `document_too_large` attribution is unchanged. An owner whose oversize document sits in the open
  window's own closure, or whose rejection names no document, still parks with nothing set aside.

## Existing parks

Nothing changes on deploy. Once the switch is on, each attributable budget park counts one pass, so a
parked owner's head is set aside on its fifth hourly pass, about four to five hours later. There is no
backfill and no operator step. Owners whose open window overflows alone stay parked.

Extra cost per attributable budget park: one lease read, one field-masked read of the held ids when the
list is not empty, and one small field in the park's existing lease update. No new query, no index.

Rollback: set the switch off on the builder runners. Head ids stop being skipped at once and are dropped
from the list on the next size park; size quarantine ids are unaffected.

See the [runbook](../../runbooks/conversations-v3.md) and the
[size quarantine](2026-11-26-v3-size-quarantine.md) note.
