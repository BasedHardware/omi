# v3 head set-aside for closure budgets and deleted targets (#27655)

On Dec 7, about 100 owners held 41,143 recordings pending for more than a day: their builder was parked
on a deterministic conflict. `_oldest_pending` seeds the same recording on every backoff, so one head
froze each owner's builder. The size quarantine only covers `document_too_large`.

`CONVERSATIONS_V3_HEAD_SET_ASIDE` (default off, so nothing changes until it is bound on) extends the size
quarantine's set-aside to the two closure budgets, `v3_derived_budget` and `v3_source_closure_budget`,
for the narrow case that can be proven from the pass itself:

- **Attribution** costs no extra load. The bounded ladder already ends with two single-seed lanes: one
  pending seed alone, and the unlocked work with no pending seed. A pass names the head only when the
  pending-seed lane overflowed the budget while it held nothing but that seed's closure (no open window,
  no set-aside head pulled back in) and, in the same pass, the lane without it loaded nothing at all: no
  open window and no unlocked row. Beside an open window the two can overflow together while each fits
  alone, so no head is named and the owner parks as today. An owner on the locked-closure allowlist is
  never set aside either (the park ignores the head for it): its budget is larger while the day's
  allowance lasts.
- **Run.** The lease keeps the run in `v3_blocked_head` (`id`, `reason`, `passes`, `since`). The head is
  due once `HEAD_SET_ASIDE_PASSES` (5) parks were pinned on it for the same reason, the first at least
  75 minutes before the last. That is the backoff ladder of an owner nothing else unparks: 5, 10, 20 and
  40 minutes, then the hourly ceiling. Commits of other work restart that ladder, so the run keeps its own
  clock. Another head or another reason starts a new run; parks that name no head leave it as it is. A
  run from before the recording last became pending (it landed and a late file made it owed again) is
  dropped when the head comes due.
- **Alone in time.** Only a due park reads the head's time. The head is set aside only when no other
  pending recording's time is within 10 seconds of its own. That is the widest window the outline matches
  lines of two recordings over: its duplicate rule pairs lines 2 seconds apart, and a sync copy's phrase
  is hidden by a live one (a deleted one too) up to 10 seconds away (`sync_repeats.WINDOW`). Receipt
  copies are matched only between recordings whose stored spans overlap. The check reads the pending
  recordings that started from 12 hours before the head to 10 seconds after its end, at most 34 rows
  (the head and 32 others prove it; more is not proof).
  Otherwise the owner stays parked and the park counts `outcome="overlap"` (one does meet it) or
  `outcome="unproven"` (the head is still recording or unreadable, more recordings than the read covers,
  or a failed read).
- **The loader keeps the fence.** While a head is set aside, a load that reads any recording whose time
  is within 10 seconds of the head's, as a seed or through a closure, owed or not, loads the head too, as
  it did before the head was set aside. The overflow of such a load is not blamed on its seed. The held
  heads' times are read once per load ladder.
- **A pulled back head is released for good.** The time check reads only pending recordings. A placed
  recording next to the head (back to back audio) that a later seed's closure or time neighbours reach
  pulls the head back in on every pass. The overflowing load names the heads it pulled in
  (`Conflict.pulled`), and the park ends their hold, counts `outcome="pulled_back"` and marks them
  `pulled_back` in `v3_set_aside_reason`. Such a head is seeded first again, parks the owner as before
  the change, and is not set aside again while it stays owed. Without the mark it would read as alone
  after every hold, be set aside on its first repeat and be pulled back by the next pass, once a day.
  The mark keeps the pull time. It is dropped on the next park after the recording lands, or after it
  became pending again later than the pull. A marked head takes none of the 32 head places.
- **Set aside like a size quarantine.** Same list, same 24 hour hold, same skips in seeding, the pass
  chain and the sweep, same pruning of ids that stopped being pending. Heads take at most 32 of the 64
  slots. `v3_set_aside_reason` records why each head is listed. The recording stays `v3_pending`. When
  its hold lapses it is seeded again and stays listed, unheld; if it overflows the same way it is set
  aside on that attempt.
- **Signals.** `omi_conversations_v3_set_aside_total{reason,outcome}` counts parks, for set-asides of
  both kinds: `set_aside`, `full` (no room, on every park until there is), `overlap`, `unproven` and
  `pulled_back`. A
  head set-aside also records `omi_fallback_total{component="conversations_v3",to_mode="head_set_aside",
  reason="closure_budget"}`, degraded or exhausted. The sync scrape profiles now keep the set-aside
  counter and `omi_conversations_v3_blocked_total`.

## A head that keeps planning a deleted id (`target_deleted`)

On Dec 9, `target_deleted` parked 23 owners 218 times in 13 hours. The commit refuses a plan when one of
its ids holds a deletion tombstone; a new window's id is derived from its start, so the same pending
recording plans the same deleted id on every pass and everything behind it waits.

With the switch on, the head of such a park is set aside by the same run, time check, fence and hold:

- **Attribution** is the commit's own. It names a head only when every tombstoned id in the plan is a new
  window (no stored row, no patched neighbour) and one pending recording alone feeds all of them
  (`_deleted_head`). Then only that recording's own speech makes the deleted id. Anything else (a stored
  row, a patched neighbour, a window fed by two recordings) names no head and the owner parks as before.
- **Nothing is created under another id.** The head stays `v3_pending` and is not planned at all while it
  is held, so the deleted conversation cannot come back under a new id. The recordings behind it are
  planned without it only while none of them meets its time (the time check on the due park, the
  loader's fence afterwards).
- **Pulled back.** A load that pulls a held head back in and plans a deleted id from it again, alone or
  together with the recording that pulled it in (`Conflict.feeders`), ends its hold as above
  (`outcome="pulled_back"`). A held head pulled into a pass that parks on another recording's deleted id
  keeps its hold.
- **Next pass.** `target_deleted` has no early bounded attempt to re-arm, so a set-aside clears the
  backoff instead: the next seed runs on the post-park wake.
- The locked-closure allowlist does not apply: that rule is about budgets.
- **Signals.** `omi_conversations_v3_set_aside_total{reason="target_deleted"}` and
  `omi_fallback_total{component="conversations_v3",to_mode="head_set_aside",reason="deleted_target"}`.

It does not explain why a live recording plans a deleted id. In a metadata read of 11 parked owners, 9
had one or two recordings with deleted spans among their first 32 pending ones, and one had an empty
span (start equal to end), which masks no line. The set-aside frees the backlog; the held recording still
needs that cause found.

## Reasons left parked

- `account_deletion` blocks the builder on purpose and is never set aside.
- `target_exists` stays parked, and so does a `target_deleted` park whose commit names no head. The
  planned id is derived from the window start. It is the only fence against recreating a deleted or
  already written conversation when the deleted spans for it are missing. Planning the same stretch
  without the head gives a different start and so a different id, which that fence would not catch.
- `document_too_large` attribution is unchanged. An owner whose oversize document sits in the open
  window's own closure, or whose rejection names no document, still parks with nothing set aside.
- A budget park beside an open window or an unlocked row, or of an owner on the locked-closure allowlist.
  Binding `CONVERSATIONS_V3_LOCKED_CLOSURE_OWNERS` (to `*` especially) turns this feature off for those
  owners.

## Existing parks

Nothing changes on deploy except the new counter, which also counts size quarantines. Once the switch
is on, each attributable budget or deleted-target park counts one pass, so a parked owner's head is set
aside on its fifth hourly pass, about four to five hours later. There is no backfill and no operator step. On Dec 7,
16 of the 30 `v3_derived_budget` owners held no open window and no unlocked row; the other 14 and the
one `v3_source_closure_budget` owner held an open window and stay parked. 16 is an upper bound: the head
must also be completed and alone in time, and no later seed may read a recording within 10 seconds of
it. Back to back recordings are the normal case for pendant audio, so the share that stays released is
unknown and may be small.

Extra cost: a park pinned on a head reads the lease and the listed ids (field-masked, up to 64). A due
park also reads the head and at most 34 pending recordings around it, fully decoded. A load ladder
reads and decodes the held heads once (a retry after a commit-time batch cap runs a new ladder, so up to
four times a pass), and each head it pulls back in once more. The decoded time is not cached on the
lease: late text can move a head's last line, and a stale time would be a hole in the fence. No new index.

Rollback: set the switch off on the builder runners. Head ids stop being skipped at once and are dropped
from the list on the next size park; size quarantine ids are unaffected.

See the [runbook](../../runbooks/conversations-v3.md) and the
[size quarantine](2026-11-26-v3-size-quarantine.md) note.
