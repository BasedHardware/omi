# Start a single external handback

For #29267, [start one handback](../../../scripts/go_handback_start.md)
covers a screened external owner still at `to_go`, before there is a cursor
for the existing continuation command. The operator uses the normal
[batch pipeline](../batch-pipeline.md) park and seal path. Only a drained
empty terminal page and matching [Sync](../sync-and-recovery.md) handles
and cancellations permit Python admission. The operator checks the
locked zero ramp, owner and privacy state inside each write transaction.

This adds no serving caller, background work or cohort change. On a
failed or uncertain call, stop and read back custody before proceeding.
Keep the ramp locked. Retire the command when the incident closes.
