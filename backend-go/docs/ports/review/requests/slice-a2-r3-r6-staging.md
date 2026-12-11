# Captain handoff for Slice A2 routes 3 and 6

The staging constructors expose the two GET changes feeds on the approved rev-2 base `e0935d1f7d76`. The serving and parity registries still use the Slice A mount.

| Route | Staged behavior | Local read budget |
| --- | --- | --- |
| Review changes | `review:read`, raw change-ID cursor, 30-day window, physical page boundary, Dream filtering and typed diffs inside one `FencedRead` | At most 34 Firestore reads in the handler, including the fence. Zero writes. Shell admission is measured separately. |
| Spaces changes | `spaces:changes`, active personal owner on `cell1`, repeatable-read read-only cell snapshot, coalesced current state and 425 resync bounds | At most two directory reads. Two cell head checks, one floor query with two aggregates, up to 500 feed rows and 500 current documents. Zero writes. |

The 15 draft cases are in `internal/api/review/testdata/slice-a2/`. Each has `then: null`. The Spaces cases carry draft `given.postgres` seeds for local directory and cell databases. The disabled case carries a draft `given.config` override. The current manifest runner needs Captain-side fixture setup for those fields.

Before serving traffic, supply the local directory and cell pools and the Python Dream audience inputs to the staging constructors. Record Python and Go responses and raw reads and writes, including the Review fence departure and the Spaces SQL counts. Confirm the physical cursor interleaves across runtimes and pin those recordings before registering the routes for serving. Route 6 takes a sequence cursor. The signed snapshot page token belongs to held route 7.
