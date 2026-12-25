# A v3 builder pass that saved a summary and ran out of budget re-queues itself at once

## What changed

- A reconcile delivery (`/v1/conversations-v3/reconcile`) that settled at least one owed summary and then spent its
  120 s pass budget now creates the same task again, due now, on the queue that delivered it, and answers 200
  `{"outcome": "continued"}`. Before, it answered 409 `policy_defer` and the queue retried it after its backoff.
- The new task carries the delivery's body unchanged (lane, stage, conversation ID, End landing, trigger, card
  clock) and is named `conversations-v3-<owner hash>-continue-<hash of the delivery's task name and retry count>`.
  A second delivery of the same attempt is refused by that name, and the second delivery keeps the 409 retry, so
  one yield never starts two immediate passes.
- The 409 retry stays the safety net: a refused name, a failed create (counted as
  `omi_fallback_total{component="conversations_v3",from_mode="budget_continuation",to_mode="queue_retry"}`), a
  delivery without Cloud Tasks queue and task headers, or a queue that is not a conversations-v3 queue all answer
  409 as before. A yield before any summary settled also answers 409, so passes that make no progress are still
  paced by the backoff.
- "Settled" is `service.summarise` returning from a begun summary pass (written, skipped or failed), marked with
  `pass_budget.settled()`. A summary that could not begin (`NOT_BEGUN`), one that raised (including a model wait
  that spent the budget, whose attempt is refunded) and a lost summary lease are not progress.
- Rows the user ended (`policy.manual_intent`) are summarised first on every lane, not only on the user lane. A
  chain of continuations runs the owner's builder passes back to back, so an End that lands during the chain is
  written by the next pass instead of after the backlog.
- Telemetry: `omi_conversations_v3_wakes_total{source="budget_continuation"}` counts each create attempt,
  `omi_conversations_v3_deliveries_total` gains outcome `continued` and name class `continue`.
- No change to the speaker resolver's time limit, the pass budget, queue configuration or any 429/503 answer.

## Why

Production, Dec 12 22:00Z to Dec 13 22:00Z. A plain builder wake answers 200 even when another pass holds the
owner, so for those wakes the budget yield is the 409 that makes a pass wait:

- The route answered about 78k 409s a day: 55.9k busy answers to settlement and native wakes, 15.0k budget
  yields (`omi_conversations_v3_reconciles_total{outcome="budget_yield"}`) and 7.3k dependency retries. The
  unsampled request log agrees at the evening peak: 6,137 409s in the 20:00Z hour, 1,143 of them after 25 s or
  more (yields).
- In a 10% log sample of `event=v3_pass_timing outcome=raised`, 1,067 passes yielded in the summary drain after
  writing a summary (about 10.7k a day). 680 of them yielded at the admission of the next summary (80 s or less
  left, below the 90 s a summary reserves), so another summary was already owed.
- At least 384 owners had such a yield in the 10% sample, and 130 of them appear twice or more even in the sample.
  The busiest owner appears 13 times, so about 130 summaries that day each waited a backoff.
- In the Cloud Tasks attempt log (10% sample, 6 h), 78% of these long 409s were a task's first attempt, so the
  next attempt came 30 s later. The rest waited 60 s to 300 s. The expected wait is 57.7 s, median 30 s.

Expected effect: each summary after the first in a backlog starts about 30 s sooner (median), 58 s on average,
for about 7k to 11k summaries a day.

## Rollout

No flag: it ships with the next backend-sync release. Rollback is a revert. Done check over one serving day:
`deliveries_total{outcome="continued"}` near the old `budget_yield`-after-summary rate,
`wakes_total{source="budget_continuation",result="error"}` and the new fallback near zero, no growth in
conversations-v3 queue depth or 5xx, and the time from a backlog owner's first summary to their last down.
Hard limit: the End summary must not get slower. `omi_conversations_v3_end_to_summary_seconds{end="manual"}` p50 and
p95 measure it directly and must be no higher than the serving day before. If they move, two signals show where Ends
waited:
`omi_conversations_v3_end_lock_wait_seconds_count{outcome=~"busy|gave_up"}` and user-lane 409s
(`deliveries_total{name_class="end",outcome=~"busy|deferred|budget_yield|retry"}`). Late rewrites no longer wait for
the 30 s backoff that used to batch them: `omi_conversations_v3_summary_writes_total{kind="rewrite"}` no higher than
the serving day before.
