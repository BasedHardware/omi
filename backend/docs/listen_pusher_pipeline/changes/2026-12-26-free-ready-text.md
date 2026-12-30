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
- A piece that is gone holds nothing and takes no minutes, also when an expired hold has put it back in the queue: its
  conversation was deleted (its row is gone too), another piece has its audio, or its audio was deleted or no longer
  matches its digest.
- At most 100 pieces a recording and 300 in its uploads: they are read while the gate and the owner row are locked. A
  longer recording is passed over like one that does not fit.
- Each piece counts in the month `prepare_accounting` charges: the month chosen at upload, else the month of the
  recording. A recording over midnight of the month must fit both. A piece received less than 72 hours ago must fit
  every month its charge can still go to.
- Whole lengths are compared; the charge is only the speech in them.
- What was let through is kept on the owner row (`free_ready`: time and the pieces still to come). Those pieces need no
  second judgement, also when other uploads used the minutes meanwhile.
- No paid plan or trial stored, our own recognition in use. An unreadable record holds.

**What else takes minutes** (`utils/batch_pipeline/free_ready_unpaid.py`). A recording may only use what nothing else
will. So what is still to be charged for pieces that reached the queue, or are in Go, is taken off the month. It is read
from the rows the charge is made from, so the way a piece was published does not matter:

| Piece | Counts with |
|---|---|
| let through and still to come, also when parked meanwhile | its length |
| waiting, in recovery or held in any other way, and published without a judgement: a fresh one, one of our own recogniser, an alias. A held one counts also when its recovery gave up: an expired hold is queued again every night, and a sweep lifts parked ones | its length |
| waiting, and judged when its turn comes | nothing |
| published, not on a card yet | its length |
| on a card, the upload is not charged for all of that speech yet | its speech, with the rest of the upload |
| in the charge; the upload is completed; its conversation was deleted; its record expired | nothing |
| parked for the allowance | its length in the month of the recording, where the idle release charges it. One that comes back without a judgement: in every month it can be charged to then, too |
| its audio was deleted or no longer matches its digest, so only an operator can send it again | nothing until it is back in the queue |
| in Go, for an owner whose uploads went there at any time | what `session-waiting` says, plus what is settled there and not debited |
| in Go, over the cap before (`stt_cap_hold_reservations`) | nothing is released while there is one |

This read is too long for the commit, so it goes before it, at most once a minute for an owner in each process. The
answer holds for two minutes from the end of the read, and only while the queue of the owner is as it was. More than
1,500 waiting pieces, 1,500 parked, 1,500 uncharged or held, 5,000 held rows, 3,000 in their uploads, or a read of over
20 seconds: nothing is released.

**Go.** The GPU worker has no Go address. For an owner who may have audio in Go it cannot tell what waits there, so it
releases nothing. The four backend services have the address, and their serving pass releases it. An older
workerd without the route, or any other answer, releases nothing. Neither does anything while Go takes server-only
recordings on its own (`GO_BATCH_NATIVE_RECORD_DECLARED_SERVER_BATCH_ENABLED`, off today): it does not name them.

Nothing is recognised again and nothing is sent out. A released piece is marked as backlog like a paid one: a transcript
only, no push, no live fair use.

**Known limits.**
- New audio does not wait for a release. An upload that arrives meanwhile is admitted by the minutes charged so far, as
  beside any other upload ([allowance checks](../entitlement-and-caps.md)). Next to a release it can end past the limit
  by what is in recognition at that moment.
- Audio that has not reached the queue is not in the answer: a server recording that is finished but not admitted, one
  over the cap that its owner asks for later, live minutes that are not written yet, and direct transcription. Each is
  admitted by the minutes charged so far.
- An operator's redrive through Go, and Go's own queue, change neither of the two rows the answer is compared with. They
  are seen after two minutes at most.
- A held piece takes its minutes off the month for as long as it is held, also when it never comes back.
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
