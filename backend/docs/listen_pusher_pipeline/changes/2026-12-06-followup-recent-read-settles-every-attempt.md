# Follow-up recent read: every attempt settles it, and one spare offer

A fix to the read of recent commits (rule `batch_followup_recent_read`, see
[2026-12-04-followup-scan-age-split-and-pushes.md](2026-12-04-followup-scan-age-split-and-pushes.md)), found by
a rerun of the whole-chain study on the merged code. No new rule and no change while the rule is off: the
read's memory is empty then, and the one new call returns on its first line.

## What was wrong

The read marks a row as offered when it reads it. If another queue of the same process already holds the row
(a wake, a walk, a retry or the old-row cursor), the read does not queue it a second time and counts it
`queued`. The read then learned how an attempt ended only for attempts it had started itself. So when the
other queue's attempt met a claim held by a process that had been killed (`claim_busy`), nothing gave the row
another offer: it stayed "offered" until it left the 15 minute window, and only the old-row cursor could find
it.

Rule `batch_followup_push` makes this likely for exactly the rows that matter to a waiting duplicate: a source
row whose holder died gets pushed attempts on every process while the dead claim is alive, so the new leader's
read is likely to meet the row while one of those attempts holds it.

With the cursor on every pass the row is still found by the cursor. With the cursor paced, a row skipped this
way waits for the paced cursor, which is the wait the read exists to remove.

## Change 1: the attempt's end settles the read, whichever queue ran it

`ProjectionFollowups.run_attempt` calls `RecentRead.settle` for every attempt, not only for attempts of
source `recent`. `settle` is unchanged: it does nothing for a row the read has not offered, a broken attempt
(`retry`, `timeout`) earns an offer on the next lap, `claim_busy` earns one half a claim lease later, and any
other outcome is final for the read.

Bounds are unchanged: a row gets at most `RECENT_OFFERS_PER_ROW` offers while it is in the window, and a
re-offered row another queue holds is again not queued twice.

## Change 2: one spare offer

`RECENT_OFFERS_PER_ROW` goes from 3 to 4. A row whose holder was killed inside the attempt is closed by the
third offer, the first that falls after the dead claim's lease (measured below). Before, that offer was also
the last one: if it broke, the row went back to the old-row cursor. The fourth offer is used only then.

## Study harness

`testing/batch_push_chain/followup_study.py`:

- Two phases, `claim` and `claim_leader`: a process is killed (SIGKILL) while it is inside follow-up attempts
  and holds their rows' claims, first a follower and then the maintenance leader. Two of the four rows are
  plain uploads and two are source rows that a duplicate, admitted after the kill, waits on. The phase records
  each claim in Redis before and after the kill and when it is gone.
- Arm `D`, run only when asked for with `--arms`: the read on every pass (as arm A) with both rules on (as arm
  C). This is the state between switching the rules on and pacing the read.

## Evidence

Unit tests (`tests/unit/test_batch_pipeline_followup_recent.py`): a row the read met while a pushed attempt
held it is offered again half a lease after that attempt met a claim, through the real attempt wrapper (fails
before the fix); a row that left the recent queue for a wake is offered again only if the wake's attempt met a
claim or broke; a row is offered at most `RECENT_OFFERS_PER_ROW` times.

Whole-chain study on the merged code before this fix, real durations, one run per arm, on the emulator (a
stock of 5,130 old rows, four serving processes per arm). Seconds from the kill until the upload closed:

| | arm A | arm B | arm C | arm D |
|---|---|---|---|---|
| Follower killed with follow-ups in memory | 65 | none in 30 min | 87 | 63 |
| Leader killed with follow-ups in memory | 393 | none in 30 min | 84 | 92 |
| Follower killed inside attempts | 585 | none in 30 min | 429 | 310 |
| Leader killed inside attempts, plain uploads | 393 | 1,251 | 414 | 414 |
| Leader killed inside attempts, source rows a duplicate waits on | 393 | 1,251 | 414 | 624 |

- The claim of the killed process stayed in Redis for 291 to 295 s after the kill in every arm.
- Arm D's last row is the defect: the read counted both source rows `queued` 83 s after the kill, the pushed
  attempt that held them answered `claim_busy` at the same instant, and the read made no attempt on them
  afterwards. The cursor closed them. Arm C did not hit it in its real run and counted `queued` rows in its
  short runs.
- Text was stored exactly once for every closed unit and no upload was left unclosed at the end of any arm.

This rerun also corrects two statements of the earlier note:

- Arm A's recovery is not a fixed 255 s and 322 s. It is one lap of the cursor over the test stock, a draw
  that ran from 65 s to 585 s in this run and grows with the stock. Arm C's times are fixed by the code (first
  offer at 90 s; a dead claim outlived by the third offer).
- Commit to first text under healthy load was not "the same within a second or two" between arms. The 90th
  percentile for accounts with the commit wake was 2.6 s in arm A, 13.6 s in arm B and 7.4 s in arm C, and
  2.5 s in arm D. For accounts without it the wait follows where a commit falls against the serving pass in
  every arm, and six commit instants per arm do not rank the arms.
- Quiet database reads a minute were 11,972 in arm A, 7,783 in arm B and 7,771 in arm C: the pace now saves
  about a third, not about 70 %, because the precheck for discovered attempts (2026-12-05) already made arm
  A's follow-up step cheaper.

Short whole-chain run with this fix (arms C and D, time compressed five-fold, the claim's lease 60 s; it
checks the driver and is not a measurement): every phase passed, text stored exactly once for every closed
unit, nothing left unclosed. In arm C's two kill-inside-attempt phases the source rows a duplicate waits on
got the read's next offer 62 to 65 s after the kill, right after the dead claim ended, and closed on it. The
pushed attempts on those rows had answered `claim_busy` until about 35 s, and each of those answers now moves
the read's next offer. In the follower phase of the short run before the fix those rows got one attempt from
the read and closed at 81 s. The plain rows, which get no pushes, closed on the read's third offer at 81 s, as
before.

The full study at real durations was not rerun with the fix.

## Rollout

Nothing to switch. The fix takes effect wherever `batch_followup_recent_read` is on, which at the time of
writing is nowhere. Pacing the read (rule `batch_scan_pace` or the interval setting) should wait until this
fix serves.
