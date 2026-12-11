# Round 13 screenshot deletion cost

Round 12 replays the same successful HTTP response, Firestore changes and
effects for both runtimes. Its unmodified cost check fails on two cases.

| Case | Python writes | Go writes | Python deletes | Go deletes |
| --- | ---: | ---: | ---: | ---: |
| `screen-frames-delete-all` | 4 | 5 | 1 | 2 |
| `screen-frames-delete-one` | 4 | 5 | 1 | 2 |

[The lane custody design](../DESIGN.md#crash-and-race-table) stages cleanup
debt atomically with metadata retirement and acknowledges the debt after the
object delete succeeds. The extra write creates one receipt for the one
removed frame. The extra delete clears that receipt. Both cases meet the
Python read budget.

Captain decision requested. For these two case IDs only, copy each complete
`then` outcome to `expect_go`, set `cost.firestore_writes` to `5` and
`cost.firestore_deletes` to `2`, and regenerate the manifest case hashes.
Keep the Python recordings and their read budgets. The lane uses a scratch
copy to measure the effect of that exact change.
