# Request: register and validate the Pass 2 draft

The lane owns `mount_conversations.go`. The generated `apid` registry is
Captain-owned. Regenerate it when mounting the draft is authorized. Register
the parity factory in `cmd/parityd/main.go` and remove the temporary
lane-local initializer as part of that change.

The lanecheck corpus guard treats Python recorder transitions from a
staged null `then` to a recorded outcome as edits of recorded outcomes.
Its deletion guard also treats removed, unrecorded candidates as recorded
cases. Validate recorder-authored additions and candidate removal while
keeping the protections for existing outcomes and the manifest floor.

A fenced child scan that provides the snapshot update time would let list
reuse the scan projection without rereading each parent. The result would
still need a per-conversation tombstone check. A fenced visibility
aggregation for count needs a strategy that accounts for those tombstones.
The cost comparator currently rejects the bounded read implementation.
