# Request: a count aggregation inside a fenced read

Status: met. Integration built `Tx.CountChildren` (`internal/platform/docstore/tx_count.go`, answer
`docs/ports/integration/answers/folders-docstore-count-children.md`); both places below use it
(`bucketReader.hasLegacyRows` and `Store.Count` in `actionitemstore/list.go`). The text below is
the request as filed.

To: the owner of `internal/platform/docstore`. From: `gp-16-actionitems`.

**Need.** `Tx.Count(parent Ref, scan GroupScan) (int64, error)` (or `CountChildren`), usable inside
`Store.FencedRead`, billed as Firestore bills an aggregation (one read per 1,000 index entries).

**Why.** Two places in the action-items unit:

1. The default list (`GET /v1/action-items` with no `completed` filter). Python decides whether
   rows from before the `completed` field exist by comparing two counts
   (`backend/database/action_items.py:598-633`) and runs its bounded compatibility scan only when
   they differ. With no count, `actionitemstore.bucketReader.rows` takes Python's own fallback
   and runs the scan of up to `max(8P, 128)` documents every time the open bucket is short of
   the page demand P. That is extra reads on most default lists of small accounts.
2. `GET /v1/conversations/{conversation_id}/action-items/count`. Python uses two count
   aggregations and a stream of the soft-deleted subset
   (`backend/database/action_items.py:862-896`); Go scans the conversation's items with a
   two-field projection, one read per item.

**Until it lands.** Both are correct and bounded, and cost more reads than Python. The list
route must not take production traffic before this lands; the DESIGN note's cost table says so.

**What changes here when it lands.** `bucketReader.rows` in `actionitemstore/list.go` (one
condition) and `Store.Count`. Tests: `TestListRanksOpenBeforeCompletedAndDatedBeforeUndated`,
`TestCountLeavesSoftDeletedRowsOutOfBothNumbers`.
