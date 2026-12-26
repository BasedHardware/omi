# Finished text of free owners inside the month's minutes (cohort `free-ready-text`, empty)

**What changed.** The backlog release publishes finished text of named accounts on a paid plan only
([contract](2026-12-25-named-account-release.md)). A free owner on the release list who is also in the runtime cohort
`free-ready-text` gets a piece too, while its whole recording still fits the plan minutes of the month it is charged to.
The cohort is empty. The list, its pace, the exclusion list and every check of a piece still decide first.

**Rules** (`utils/batch_pipeline/free_ready.py`, inside merge's commit transaction):

- The unit is a recording: pending pieces up to the pause that ends a conversation on Home, closed over whole uploads,
  because an upload is charged as one. It goes whole or not at all. While a piece of it is unfinished, parked for the
  allowance, in recovery or refused for a reason that can end, all of it is passed over and judged again a day later.
  So is a recording that does not fit. What was recorded after it gets its turn meanwhile.
- A piece the checks refuse for good is left out, as for a paid owner. The rest is judged without it.
- At most 100 pieces a recording and 300 in its uploads: they are read while the gate and the owner row are locked.
- Each piece counts in the month `prepare_accounting` charges: the month chosen at upload, else the month of the
  recording. A recording over midnight of the month must fit both. A piece received less than 72 hours ago must fit
  every month its charge can still go to.
- Whole lengths are compared; the charge is only the speech in them.
- What was let through is kept on the owner row (`free_ready`: time and the pieces still to come). Those pieces need no
  second judgement, also when other uploads used the minutes meanwhile.
- No paid plan or trial stored, our own recognition in use. An unreadable record holds.

**What else takes minutes** (`utils/batch_pipeline/free_ready_unpaid.py`). A recording may only use what nothing else
will. So everything of the owner that is not charged yet is taken off the month. It is read from the rows the charge is
made from, so the way a piece was published does not matter:

| Piece | Counts with |
|---|---|
| let through and still to come, also when parked meanwhile | its length |
| waiting or in recovery, and published without a judgement: a fresh one, one of our own recogniser, an alias | its length |
| waiting, and judged when its turn comes | nothing |
| published, not on a card yet | its length |
| on a card, the upload is not charged for all of that speech yet | its speech, with the rest of the upload |
| in the charge; the upload is completed; its conversation was deleted; its record expired | nothing |
| of another recording, parked until someone decides about it | nothing until it is back in the queue |
| in Go, for an owner of the Go engine | what `session-waiting` says, plus what is settled there and not debited |
| in Go, over the cap before (`stt_cap_hold_reservations`) | nothing is released while there is one |

This read is too long for the commit, so it goes before it, at most once a minute for an owner. The answer holds for two
minutes, and only while the queue of the owner is as it was. More than 1,500 waiting pieces, 300 uncharged or 1,000 in
their uploads: nothing is released.

**Go.** The GPU worker has no Go address. For an owner who may have audio in Go it cannot tell what waits there, so it
releases nothing. The four backend services have the address, and their serving pass releases it. An older
workerd without the route, or any other answer, releases nothing.

Nothing is recognised again and nothing is sent out. A released piece is marked as backlog like a paid one: a transcript
only, no push, no live fair use.

**Known limits.**
- New audio does not wait for a release. An upload that arrives meanwhile is admitted by the minutes charged so far, as
  beside any other upload ([allowance checks](../entitlement-and-caps.md)). Next to a release it can end past the limit
  by what is in recognition at that moment.
- An operator's redrive through Go, and Go's own queue, change neither of the two rows the answer is compared with. They
  are seen after two minutes at most.
- An upload with a piece that was refused for good is never charged in full, as for a paid owner.
- A piece longer than two hours is `malformed` for the checks and stays held.

**Refusals** in `omi_batch_pipeline_backlog_refused_total{reason}` and `..._passed_over_total{reason}`: `free_minutes`
(does not fit), `free_unfinished` (a piece cannot go yet), `free_uncharged` (fits only once the rest is charged). Only
in the first: `unpaid`, `free_unread` (the read is still to come), `free_uncounted` (too much to count, or Go did not
say). Released pieces: `omi_batch_pipeline_free_ready_committed_total`.

**Rollout.** One account, then five, then the rest, each added by name here and on the release list. Go's route comes
first. Rollback: take the account off the release list, which stops it at once, also inside a recording. Published text
and its charge stay.

**Evidence.** `backend/tests/unit/test_batch_free_ready.py`, `test_batch_free_ready_unpaid.py` and
`test_go_usage_publish.py`.
