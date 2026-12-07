# v3 head set-aside for closure budgets (#27655)

On Dec 7, about 100 owners held 41,143 recordings pending for more than a day: their builder was parked
on a deterministic conflict. `_oldest_pending` seeds the same recording on every backoff, so one head
froze each owner's builder. The size quarantine only covers `document_too_large`.

`CONVERSATIONS_V3_HEAD_SET_ASIDE` (default off, so nothing changes until it is bound on) extends the size
quarantine's set-aside to the two closure budgets, `v3_derived_budget` and `v3_source_closure_budget`,
for the narrow case that can be proven from the pass itself:

- **Attribution** costs no extra load. The bounded ladder already ends with two single-seed lanes: one
  pending seed alone, and the unlocked work with no pending seed. A pass names the head only when the
  pending-seed lane overflowed the budget and, in the same pass, the lane without it loaded nothing at
  all: no open window and no unlocked row. The overflowing load was then the head's closure and nothing
  else. Beside an open window the two can overflow together while each fits alone, so no head is named
  and the owner parks as today. An owner on the locked-closure allowlist is never set aside either (the
  park ignores the head for it): its budget is larger while the day's allowance lasts.
- **Run.** The lease keeps the run in `v3_blocked_head` (`id`, `reason`, `passes`, `since`). The head is
  set aside once `HEAD_SET_ASIDE_PASSES` (5) parks were pinned on it for the same reason, the first at
  least 75 minutes before the last. That is the backoff ladder of an owner nothing else unparks: 5, 10,
  20 and 40 minutes, then the hourly ceiling. Commits of other work restart that ladder, so the run
  keeps its own clock. Only another head or another reason restarts it.
- **Alone in time.** The head is set aside only while no other pending recording's time meets its own
  (within the two seconds the outline's duplicate rule pairs lines over). The head's deleted spans and its
  unplaced lines only mask a copy of the same speech while the head is loaded with it. Otherwise the
  owner stays parked and the park counts `outcome="overlap"`. A recording that turns up over a held
  head's time later is handled by the loader: it seeds the head again instead of skipping it, the hold
  ends, and the owner parks as before.
- **Set aside like a size quarantine.** Same list, same 24 hour hold, same skips in seeding, the pass
  chain and the sweep, same pruning of ids that stopped being pending. Heads take at most 32 of the 64
  slots. `v3_set_aside_reason` records why each head is listed. The recording stays `v3_pending`. When
  its hold lapses it is seeded again and stays listed, unheld; if it overflows the same way it is set
  aside on that attempt.
- **Signals.** `omi_conversations_v3_set_aside_total{reason,outcome}` counts set-asides of both kinds:
  `set_aside`, `full` (no room, on every park until there is) and `overlap`. A head set-aside also
  records `omi_fallback_total{component="conversations_v3",to_mode="head_set_aside",
  reason="closure_budget"}`, degraded or exhausted. The sync scrape profiles now keep the set-aside
  counter and `omi_conversations_v3_blocked_total`.

## Reasons left parked

- `account_deletion` blocks the builder on purpose and is never set aside.
- `target_exists` and `target_deleted` stay parked. The planned id is derived from the window start. It
  is the only fence against recreating a deleted or already written conversation when the deleted spans
  for it are missing. Planning the same stretch without the head gives a different start and so a
  different id, which that fence would not catch. This needs the cause of the collisions first.
- `document_too_large` attribution is unchanged. An owner whose oversize document sits in the open
  window's own closure, or whose rejection names no document, still parks with nothing set aside.
- A budget park beside an open window, or of an owner on the locked-closure allowlist.

## Existing parks

Nothing changes on deploy except the new counter, which also counts size quarantines. Once the switch
is on, each attributable budget park counts one pass, so a parked owner's head is set aside on its
fifth hourly pass, about four to five hours later. There is no backfill and no operator step. On Dec 7,
16 of the 30 `v3_derived_budget` owners held no open window; the other 14 and the one
`v3_source_closure_budget` owner did and stay parked.

Extra cost per attributable budget park: one lease read, one field-masked read of the listed ids when
the list is not empty, the head's own document, and at most 34 pending recordings that started before
its end. Per bounded load while a head is held: one read per held head. No new index.

Rollback: set the switch off on the builder runners. Head ids stop being skipped at once and are dropped
from the list on the next size park; size quarantine ids are unaffected.

See the [runbook](../../runbooks/conversations-v3.md) and the
[size quarantine](2026-11-26-v3-size-quarantine.md) note.
