# Finished text of free owners inside the month's minutes (cohort `free-ready-text`, empty)

**What changed.** The backlog release published finished text of paid owners only (2026-12-22, see
[the paid release](2026-12-23-held-release.md)). In the runtime cohort `free-ready-text` a free owner's piece passes too,
while its whole recording still fits the plan minutes of the month it is charged to. The cohort is empty. The release
list, its rate, the age rule and the privacy fence still decide.

**Rules** (`utils/batch_pipeline/free_ready.py`, inside merge's commit transaction):

- The unit is a recording: pending pieces up to the pause that ends a conversation on Home, closed over whole uploads,
  because an upload is charged as one. One unfinished piece, or more than 300 pieces, holds all of it.
- Each piece counts in the month `prepare_accounting` charges: the month chosen at upload, else the month of the
  recording. A recording over midnight of the month must fit both. A piece received less than 72 hours ago must fit
  this month and its own, since the charge can move while it waits.
- Whole lengths are compared, the charge is only the speech in them, so a release never charges more than was checked.
- One recording at a time. `owners.free_ready` keeps the grant (time, first and last piece, uploads); the next recording is
  judged when every upload of the last is charged (`usage_committed_at` after the grant, or completed).
- Only a stored free plan without a trial, with cloud storage on and our own recognition in use. An unreadable plan
  holds.

Nothing is recognised again and nothing is sent out. A released piece is marked as backlog like a paid one: no push,
no live fair use.

**Known limit.** A new upload that is already in recognition is admitted from the counter alone, as before
([allowance checks](../entitlement-and-caps.md)), so it can still end a few minutes past the limit next to a release.

**Refusals** in `omi_batch_pipeline_backlog_refused_total{reason}`: `free_minutes` (does not fit),
`free_unfinished` (a piece is missing or the recording is too long), `free_uncharged` (waits for the last charge).
Released pieces: `omi_batch_pipeline_free_ready_committed_total`.

**Rollout.** One account, then five, then the rest, each added by name here and on the release list. Rollback: take
the account out of either; published text and its charge stay.

**Evidence.** `backend/tests/unit/test_batch_free_ready.py`.
