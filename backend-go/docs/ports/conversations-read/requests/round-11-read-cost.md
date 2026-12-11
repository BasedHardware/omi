# Round 11 read-cost departures

Status: open. Decision owner: Go port Captain.

Keep the Python `then` for both cases. Approve a case-specific
`expect_go` by copying each full recorded outcome and replacing only
`cost.firestore_reads` with the measured Go value below.

| Case | Python reads | Go reads | HTTP outcome |
| --- | ---: | ---: | --- |
| `conversations-read-count-archive` | 4 | 6 | 200, `{"count":3,"sources":null}` |
| `conversations-read-shared-private` | 1 | 3 | 404, `{"detail":"Conversation is private"}` |

The archive count pays for one HTTP deletion gate read, one deletion
marker in the transaction, three projected conversation rows, and one
empty tombstone query. It reuses that query's result across the
transaction. When there are tombstones, it still checks each candidate
by document ID. A plain aggregate cannot apply the separate tombstones
or the visibility rules for legacy rows with optional fields.

The anonymous share resolves a candidate owner from Redis and reads
the account deletion marker, conversation tombstone, and conversation
in one Firestore snapshot. The Redis key carries the owner ID.
The Firestore snapshot supplies current visibility before returning any
content. Both cases return JSON and have zero writes, deletes, model calls,
document changes, and outbound effects.

Keep the existing routing decision pending Captain review. The archive
case's proposed budget is specific to its three candidates; larger
archives still need a visibility-safe aggregate before cutover.
