# Workstreams oracle

Python source `6b5014f8b56f`. The 60 recorded cases call the FastAPI routes with synthetic
owners, a fixed UTC clock and a loopback Firestore emulator. Replay compares the
status, headers, body, changed documents, outbound effects and operation counts.

| Rules | Cases |
| --- | --- |
| `workstreams.focus-create`, `workstreams.focus-list`, `workstreams.focus-delete`, `workstreams.focus-stats` | Focus and distraction, nullable and legacy rows, UTC day and stored-row offset, duration defaults and tied apps, owner-scoped deletion, request validation and auth |
| `workstreams.attention-list`, `workstreams.attention-dismiss`, `workstreams.attention-seen` | Unseen counts, active lease, aged and expired failures, resolved conversations, all and explicit ID selections, dismissal and missing rows |
| `workstreams.events` | Sequence cursor, append and parent update, owner and generation fences, matching and conflicting idempotency keys, header and evidence validation |
| `workstreams.artifacts` | Limit and ordering, creation and predecessor checks, evidence ownership, matching receipts, status advance, no-op and invalid transitions |
| `workstreams.checkpoints` | List and upsert, journal bounds, monotonic progress, no-op, replay, conflicting receipt content and URL/runtime agreement |

`D1` accounts for the marker read inside each fenced transaction. Admission
and ordinary reads remain in the comparison. The attention scan uses the
rows from its transactional query and queues reconciliation updates after
reading the conversations and claims. Each focus create case checks that a
single generated UUID identifies both the response and the stored row.

The 14 mounted routes cover four focus, three attention and seven journal,
artifact and checkpoint operations. Keep the following routes on Python as
specified in the [Round 10 answer](../integration/answers/workstreams-composition.md).

| Routes on Python | Dependency |
| --- | --- |
| Workstream detail | Action-item projection |
| Workstream PATCH | Replay-safe association refresh |
| Work intent and task-goal link import | Shared action-item transaction, effects and cache invalidation. Intent also needs association refresh. |
| Pending work | Home conversation classification and sync-job projection |
| Screen-activity list and summary | U-13 screen-frame store |
| Attention retry and retry-all | Python retry claims and background pipeline. Preserve the auth and idempotency headers. |

## Round 10 measurements

Replay matched 60 of 60 cases with zero read-cost overruns. Reverse recording
reproduced all 61 files, including the manifest. The comparator detected 270
of 270 injected differences. Source mutation killed 19 of 20 mutants and
every must-kill mutant. The survivor changed the source of the generated
focus UUID while preserving the response and document identity contract.

Run `make parity-record UNIT=workstreams`, `make parity-rerecord UNIT=workstreams`,
`make parity UNIT=workstreams`, `make parity-selftest UNIT=workstreams`, and
`make parity-mutate UNIT=workstreams` from `backend-go`.
