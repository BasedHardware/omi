# 2026-12-01: the ordered merge's head wait gets a retry when it ends, and is skipped behind units that cannot arrive

Behaviour and switches:
[head wait: retry timer and gone-head skip](../../listen_pusher_pipeline.mdx#head-wait-retry-timer-and-gone-head-skip-per-account-rules).
Both are parts of the per-account rule `commit_wake` in the Omi flag store (the rule that already switches
the commit wake), default off. With no rule nothing changes. One rule for the three, so an account is on the
push path as a whole or not at all; the scans' pace, which cannot be per account, has its own rule
(`batch_scan_pace`, see the [stock pace note](2026-12-01-projection-stock-discovery-pacing.md)).

## Why

Production, one weekday, a sample of committed units read back by time and state fields only:

- About three in ten speech units in quiet hours, and four in ten at the peak, committed through the head
  wait. Their median time from "result ready" to "committed" was 65 s; for units that did not wait it was
  under a second.
- Six in ten of those waiting units committed later than 62 s after becoming ready, and about one in
  twenty later than five minutes. The 60 s rule does not hold them that long: nothing tries the owner again
  when the wait ends. The commit happens when another unit of the owner finishes, or when the ready
  discovery pass (20 owners a pass, one shared cursor) reaches the owner.
- For more than half of the waiting units (about seven in ten in quiet hours) the unit ahead still had no
  result a day later. Two groups make up nearly all of these: vendor-route units that never finished, and
  `dead` units that still hold their place in the owner's log. In the sample no unit that had been without a
  result for a day got one within the wait of the unit behind it.
- Capture order in the log is already loose: more than a third of committed rows were marked
  `late_capture` that day.

So the wait keeps order only when the unit ahead is seconds or minutes old. Behind the rest it is a fixed
minute, often more, for nothing.

## What changed

**Retry timer (`merge_wait.timer_on`).** `OrderedMerge.commit_next` records, for an admitted owner, the instant at which the
owner's longest-waiting ready row will have waited out the head wait, when that is the only reason the call
committed nothing (`wait_due`, taken once). The GPU pump's `drain_owner` sets a timer for that instant and
drains the owner again (`utils/batch_pipeline/merge_wait.py`, one timer per owner, at most 4,096, in
memory). Units of many owners finish in one GPU flight, so their waits end in the same second: timers fire
one to three seconds after the instant, spread at random, and at most two timer drains run at once in a
process. A timer drain that fails (transaction contention) is tried again after 2 s and after 5 s more,
then left to discovery. The same rule gives a drain that failed outright after publication one such timer
two seconds later; today that drain also waits for the owner's next unit or for discovery. An owner the
merge holds at the projection depth is already re-offered by every maintenance pass, so it gets no timer
until a pass finds it no longer held. The transaction that decides a commit is untouched, so the log is
what it would have been, only sooner.

**Gone-head skip (`merge_wait.skip_on`).** A ready row commits without the head wait when every pending row captured
before it is gone:

| Reason | Row |
|---|---|
| `dead` | state `dead`, still pending |
| `not_due` | `ready` or `retry` whose `available_at` is later than now plus the head wait: it cannot be leased inside it |
| `aged` | admitted at least a day ago and still without a result; a row in `ready`, `retry` or `leased` must also have sat that long on its own clock (due that long, or its lease expired that long ago) |

Never gone: a row `leased` with a live lease, `provider_running`, `privacy_blocked`, and any row requeued,
released or leased within the last day. Vendor-route units have clocks of their own: a `vendor_held` unit
whose `vendor_hold.redrive_at` falls within the head wait (or that has none), and a `provider_pending` unit
whose `provider_eligible_at` is less than a day old, keep the wait however long ago they were admitted.
The rows ahead are read once outside the commit transaction, in a short read transaction of their own (the
owner's 33 earliest pending rows on the strict path, the existing fresh probe page on the fresh-first path)
and each passed row is read again by id inside it, together with a check that the transaction's own head
is one of them and that the earliest ready row is the one the read found. So the commit transaction locks
the passed rows and nothing else of the owner's: an in-transaction page of pending rows, as the canary
uses, also locks the owner's units that are on a GPU at that moment, and in the whole-chain run that showed
as extra transaction retries. A longer backlog, or a failed read, keeps the wait. The committed row carries `gone_head_skip: true` instead of `head_wait_bypass`. The passed rows keep
their place and append later as `late_capture`, exactly as after an expired wait. Units of one sealed
native recording still commit in order, head wait off still means strict order, and the stale-head canary
(`BATCH_PIPELINE_MERGE_STALE_HEAD_UID_ALLOWLIST`) is unchanged and takes precedence for its listed owners.
On the fresh-first path with the transactional gate, a gone first row only lets the probe look for the
skip: when the skip does not apply, the gate's refusal stands and the commit is the one made without the
rule. The rule itself is read after that transaction, never with one open.

Outcome against today, by the age of the unit ahead: when it is seconds or minutes old, identical (the wait
runs). When it cannot arrive, the same rows are committed in the same order with the same late marks, a
minute or more earlier.

## Counters and logs

- `omi_batch_pipeline_merge_wait_timer_total{outcome}`: `armed`, `fired`, `retried`, `dropped_full`, `error`
  (GPU worker; `error` is a timer that gave up after its retries).
- `omi_batch_pipeline_merge_gone_head_skips_total{reason, source}`: `dead`, `not_due`, `aged` by committing
  process (`gpu_pump`, `ordered_merge`).
- `event=batch_merge outcome=gone_head_skip source= head_state= reason= wait_bucket=`.
- A timer's reads carry the Firestore origin `task:batch_merge_wait_timer`.
- Result rows: `gone_head_skip` beside `head_wait_bypass`, so a sample of rows separates the two.

## Failure cases

| Case | What happens |
|---|---|
| Timer lost (worker restart, table full) | The owner waits for its next unit or for ready discovery, as today. `dropped_full` counts the second case. |
| Timer fires early or twice | The merge transaction refuses or commits as it would for any drain; the refusal sets the next timer. |
| Timer drain fails (contention) | Tried again after 2 s and 5 s (`retried`), then counted as `error` and left to discovery. |
| Timer drain refused by a privacy fence | Not tried again and no timer after a failed publication drain: the fence refuses every time until an account action lifts it. |
| Worker stops with timers waiting for a drain slot or draining | Cancelled with the sleeping ones; they count against the 4,096 bound while they wait. A cancelled drain may have committed without sending its wake: the row is durable, the wake a hint. |
| Two worker processes hold a timer for one owner | Both drain; the per-owner transaction serialises them. |
| A unit judged gone gets a result later | It appends as `late_capture`, as it would after an expired wait. |
| A unit ahead changes state between the read and the commit (leased by a GPU, released) | The commit transaction re-reads it and keeps the wait. |
| Older audio is admitted ahead between the read and the commit | It is the transaction's head and was not among the rows read: the wait is kept. A row admitted in the middle is not seen and appends late, as it would had it been admitted a moment later. |
| The read of the rows ahead fails | Logged as `gone_head_probe_retry`; the wait runs. |
| Flag store unreadable | The rule reads off. |

## Verification

- `tests/unit/test_reliability_experiment_merge_wait.py`: every reason and every exempt state, off and on,
  strict and fresh-first paths (transactional fresh gate on and off), transaction re-check on both paths,
  page bounds, sealed-recording order, per-account isolation, the timer's bound, close and failure handling,
  and the pump committing on time with the rule on and not with it off.
- `scripts/merge_gone_head_emulator_test.py` (sim and Firestore emulator, wired into
  `scripts/run-emulator-proofs.sh`): heads produced by the scheduler itself (a failed unit backing off, a
  lease left to expire), a unit on a GPU keeping the wait and order, the privacy fence still refusing.
- Existing merge, pump and publication suites pass unchanged with the rules off.
- Whole-chain run on a private emulator with production's batch settings: the production pump with a fake
  GPU, two serving instances with their real scans, commit wake over HTTP. Results are in the pull request.

## Rollout and rollback

Rule `commit_wake`: allow list first (internal accounts), then 5 %, 25 %, 100 % per its registry row. The
skip changes when the ordering rule applies, so the rule needs the pipeline owners' agreement before any
account outside the allow list. The timer and the skip act in the GPU worker, so the worker needs an image
with this build. Rollback: deactivate the rule; the wake, the timer and the skip stop together. Nothing
durable depends on it: timers are in memory, and a row committed through a skip is an ordinary committed row.
