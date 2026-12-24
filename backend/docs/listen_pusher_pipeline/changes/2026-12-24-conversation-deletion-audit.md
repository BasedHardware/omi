# Read-only check for deleted conversations that are still there

A deletion marker should end with the conversation row erased or flagged `deleted: true`. Every five
minutes the purge leader reads one page of markers older than one hour and warns when the row is still
there without the flag. The warning has counts only: rows without an erasure job, rows with an unfinished
job, the unknown original mode (markers do not store it, so it overlaps both), merged rows and the oldest
age. A row merged into another conversation is a redirect that the delete route leaves in place, so it is
counted apart and never causes the warning. The
audit never erases, queues or writes to Firestore. Code: `database/conversation_deletion_audit.py`.

Out of scope: a row that is flagged but whose erasure job is stuck. It is hidden from the owner's lists,
but its content is still stored, and this check does not report it.

## One pass for the whole fleet

Production elects the purge leader again every minute, so nothing may depend on one process. One Redis
hash, `conversation_deletion_audit:v1`, holds the last five-minute slot used, the claim of a running pass
(token and expiry, 120 seconds) and the position: the time and document path of the last marker checked.
The path is empty when caught up. The record expires 48 hours after the last saved position.

- One Lua script gives a slot to one process, on the Redis clock. A second one saves the position only for
  the pass that still holds the claim, so a slow former leader cannot move it back.
- A page is at most 289 reads (97 markers with the lookahead, 96 rows, 96 jobs). 288 slots a day bound the
  fleet at 83,232 reads, under its 86,400 limit. A failed or lost pass spends its slot.
- Capacity is 1,152 markers an hour. A larger burst is checked late and raises the lag, never the reads.
- Redis unavailable means no pass, one warning per process and `result="redis_unavailable"`. There is no
  local fallback, because it would multiply the reads by the number of processes.
- A missing record restarts from 24 hours ago in the next slot, inside the same limit, and logs
  `event=conversation_deletion_audit_started`. Findings can repeat. The replay lasts as long as the backlog
  divided by the spare capacity. An outage longer than a day needs a separate check of the skipped time.

## Signals

All names start with `omi_conversation_deletion_audit_`.

- `gaps_total{erasure_job}`: what the warning counts, `missing` or `unfinished`. It has no alert yet: choose
  a threshold from the first full day.
- `merged_total`: rows without the flag that were merged into another conversation. Not gaps.
- `oldest_unprocessed_seconds`: age of the oldest eligible marker left after the last saved pass, zero when
  caught up. Above two hours each pass logs `event=conversation_deletion_audit_lag`.
- `observed_at_seconds`: when that pass ran. A former leader keeps exporting its last value, so a reader must
  drop values older than 30 minutes. On backend-listen both gauges are in `fastMetrics`, so they share one
  scrape job and join.
- `passes_total{result}`: `saved`, `read_failed`, `position_refused`, `redis_unavailable`.

Two agent-tier alerts read them: `omi-conversation-deletion-audit-lag` (expected during a 24-hour replay) and
`omi-conversation-deletion-audit-stale`. Provision the stale rule only after every service that can lead has
rolled: a missing series fires it.

Tests: [test_conversation_deletion_audit.py](../../../tests/unit/test_conversation_deletion_audit.py).
