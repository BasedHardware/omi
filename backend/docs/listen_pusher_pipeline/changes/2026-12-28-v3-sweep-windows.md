# Bound discovery after a recovery pause

The [recovery sweep](../../runbooks/conversations-v3.md#recovery-sweep) starts with
one projected read of up to 64 pending markers older than or equal to ten minutes.
A short page contains the entire backlog. Split it locally and count expired markers
without another query. Otherwise use the existing age index for two windows, then
count expired markers with one aggregation. A five-second count timeout leaves the
previous gauge in place. The 512-row discovery allowance includes the probe and
reserves 128 rows for the older window.

The [builder queue](../../../deploy/ops/prod.yaml) allows 256 concurrent dispatches
and 40 starts per second. Limit one run to 256 distinct owner attempts including
failures. Pending recordings can use 128. Markers aged ten minutes through three
hours get the first 96 slots, giving each five or six scheduled chances. Older
markers through seven days use the remaining recording slots. Each window scans
oldest first and remembers its last timestamp and path for an hour. Only the older
pass freezes its upper bound. Both advance past held recordings.

Owed summaries take all remaining slots, at least 128. The existing index orders
by document name. Resume after the last completed page, reading up to 256 projected
rows per run, newest text first within each page of up to 32. At a 30-minute cadence
a static backlog of N rows takes at most ceil(N/128) + 1 scheduled runs to revisit
a row at full throughput, including an empty wrap. Time stops, outages, arriving
rows or lost hints can extend that. Hints expire in an hour. Only the durable markers
determine what remains owed.

The [sweep origin](../conversations-v3.md#recovery-task-origin) follows builder and
summary tasks. Automatic summaries whose words were ready more than a day ago
must commit the quiet mark before handoff. A failed fence leaves the work owed.
A delayed automatic created delivery is withheld at claim. Manual End and explicit
reprocessing retain their own behavior. Both scans skip and count rows older than
seven days. A woken builder still loads that owner's oldest pending recordings first,
whatever their age.

[Unit tests](../../../tests/unit/test_conversations_v3_sweep_failures.py) cover limits
and failures. [Emulator tests](../../../tests/integration/test_conversations_v3_sweep_firestore.py)
cover boundaries, cursor ties and concurrent changes. No new flag, schedule, or
index is needed. Revert to restore the prior sweep. Existing quiet marks persist.
