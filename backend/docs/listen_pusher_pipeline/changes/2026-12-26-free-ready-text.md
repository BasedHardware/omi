# Finished text of free owners inside the month's minutes (cohort `free-ready-text`, empty)

**What changed.** The backlog release published finished text of paid owners only (2026-12-22, see
[the paid release](2026-12-23-held-release.md)). In the runtime cohort `free-ready-text` a free owner's piece passes too,
while its whole recording still fits the plan minutes of the month it is charged to. The cohort is empty. The release
list, its rate, the age rule and the privacy fence still decide.

**Rules** (`utils/batch_pipeline/free_ready.py`, inside merge's commit transaction):

- The unit is a recording: pending pieces up to the pause that ends a conversation on Home, closed over whole uploads,
  because an upload is charged as one. One unfinished piece holds all of it, also one that is parked for the allowance or
  can still recover from quarantine. So do more than 100 pieces: they are read while the gate document is locked.
- A piece of the upload that is parked in quarantine for good (`held_without_recovery`) does not hold it, but its length
  counts: a new recovery rule or an operator can bring it back. The grant covers the upload, so it then passes.
- Each piece counts in the month `prepare_accounting` charges: the month chosen at upload, else the month of the
  recording. A recording over midnight of the month must fit both. A piece received less than 72 hours ago must fit
  this month and its own, since the charge can move while it waits.
- Whole lengths are compared; the charge is only the speech in them. A published piece counts with its speech, and not
  at all once the charge of its upload includes it.
- One recording at a time. `owners.free_ready` keeps the grant (time, uploads with their pieces, pieces still to
  come); the next recording is judged when no piece of the last waits any more.
- What earlier uploads of the grant still have to be charged for is taken off the month as well. That is read from the
  rows `prepare_accounting` charges from (job, result, upload record), not remembered at publication, so the way a
  piece was published does not matter:

  | Piece of an earlier recording | Counts with |
  |---|---|
  | waiting, in recovery, parked, `dead` or cancelled, as long as its row exists | its length |
  | published, not on a card yet, or held on the way to one (`quarantine_held`) | its length |
  | on a card, the upload is not charged for all of that speech yet | its speech, with the rest of the upload |
  | on a card and in the partial charge; or the upload is completed | nothing |
  | erased; the conversation was deleted; the upload record expired (never charged) | nothing |

  Such an upload stays in the grant for the recordings after it, so a piece that comes back later is published without
  a judgement and finishes its recording. With more than 100 such pieces nothing new is released.
- A recording that began to appear is finished. Its pieces go before a held or unfinished one that comes in front of
  them later, also when other uploads used the minutes meanwhile or the account left the cohort. When such a
  piece was offered at an earlier visit and is still there, whatever refused it, what is in front of it gets its ordinary
  turn for a minute.
- No paid plan or trial stored, cloud storage not switched off, our own recognition in use. An unreadable record holds.
- Recordings go in order: what waits behind one that does not fit, or is unfinished, waits too.

Nothing is recognised again and nothing is sent out. A released piece is marked as backlog like a paid one: no push,
no live fair use.

**Known limits.** A new upload that is already in recognition is admitted from the counter alone, as before
([allowance checks](../entitlement-and-caps.md)). Next to a release it can still end past the limit, by the length of
what is in recognition and what was released but not charged at that moment. A piece of a begun recording that the
privacy fence refuses holds the next recording until the cleanup takes it out of the queue. One whose quarantine hold
expired is pending again: it holds what was captured after it, as it does for a paid owner, until the nightly redrive or
an operator runs it. A quarantined piece of another upload inside the recording is not seen:
check for one before adding an account. A piece of the upload that ended for good without a result (its conversation was
deleted, or it was replaced or cancelled) holds its recording and what waits behind it: `prepare_accounting` does not
charge such an upload either.

**Refusals** in `omi_batch_pipeline_backlog_refused_total{reason}`: `free_minutes` (does not fit),
`free_unfinished` (a piece is missing or the recording is too long), `free_uncharged` (the last recording has a
piece to come, or both do not fit until it is charged).
Released pieces: `omi_batch_pipeline_free_ready_committed_total`.

**Rollout.** One account, then five, then the rest, each added by name here and on the release list. Rollback: take
the account off the release list, which stops it at once, also inside a recording. Out of the cohort alone, a begun
recording is still finished. Published text and its charge stay.

**Evidence.** `backend/tests/unit/test_batch_free_ready.py`.
