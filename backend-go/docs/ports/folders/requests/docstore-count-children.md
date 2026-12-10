# Request: an aggregation count inside a fenced transaction

To: `gp-00-captain` (new file in `internal/platform/docstore`). From: `gp-19-folders`.

**What.**

```go
// CountChildren counts the documents of a direct child collection of the fenced owner's
// users/{uid} document that match every filter, with one aggregation query in this
// transaction. Call before writing.
func (t *Tx) CountChildren(parent Ref, collection string, filters ...Filter) (int64, error)
```

The Go client supports it (`Query.NewAggregationQuery().WithCount(...)` with
`AggregationQuery.Transaction(tx)`; `docstore.Counter` already does the non-transactional
form for root collections in `count.go`).

**Why.** A folder's `conversation_count` is the number of member conversations with
`discarded == false`. Python recounts it with an aggregation on every move
(`backend/database/folders.py:359-368`), billed one read per 1000 matched entries. The Go
unit recounts in the same transaction as the move. Without an aggregation, the adapter
(`internal/adapters/folderstore/count.go`) pages a projected `ScanChildren`, one read per
member: correct, and N times the cost on a folder with N kept conversations. The parity
harness's `cost_over` will show it on any case with more than one member.

**Also useful, same file, not blocking.** `func (t *Tx) GetMany(refs []Ref, each func(i int, version time.Time, fields map[string]any) error) error`:
a bulk move reads up to 200 conversations and today makes one `GetAll` RPC per document
(`Tx.GetVersion`).

**Until it lands.** `countMembers` carries a `CLEANUP-NOTE` naming this file; replacing its
loop is the whole change.
