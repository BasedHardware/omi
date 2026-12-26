# The blocked counter says when a person's builder has stood still for a day

On 2026-12-25 the Home builder of some people had been stopped, most of them for more than a week, and
nothing reported it. `omi_conversations_v3_blocked_total` counted their refusals together with short ones that clear by
themselves.

The builder lease now keeps when the current row of parks began (`v3_blocked_since`, written with the park itself; a
commit starts the row again). The counter has a second label, `stopped`: `over_a_day` when that is a day ago or more,
else `under_a_day`. Such an owner is retried about once an hour, so

`sum by (reason) (increase(omi_conversations_v3_blocked_total{stopped="over_a_day"}[24h])) / 24`

is about how many owners stand still, by reason. This is a lower estimate: an app open that commits starts the day
again, and an open that is refused delays the hourly retry. The `over_a_day` series start at zero in every process,
because `increase()` misses the first count of a new one; a count before the first scrape (two minutes) is still missed.

- A refusal on an app open is always `under_a_day`: an open skips the backoff, so one person could count as several.
- A recording that is set aside brings the next retry forward, so such an owner can count a few extra times.
- A row of parks from before this change starts its day at the first park after it, so the number is right two days after
  the deploy. After a rollback and a new deploy a lease can still hold an old start; the next commit clears it.
- An owner who no longer records counts while an old recording waits. An account being deleted is `under_a_day`.
- A refusal is counted after it was stored. One that could not be stored raises, as before, and is no longer counted.

`record_blocked` answers since when the owner has been stopped instead of true or false. Waits, wakes and the number of
reads and writes are unchanged. No ids in the metric. An alert follows once the label serves in production.
No switch; revert to undo. Checked by `tests/unit/test_conversations_v3_commit_conflicts.py` and
`tests/unit/test_conversations_v3_head_set_aside.py`.
