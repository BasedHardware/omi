# Batch kernel

The kernel owns coordination for Go-pinned owners. Python keeps ingestion, GPU
execution, spend policy and transcript planning. The queue owns claims and
attempts. Postgres holds batch facts and the ordered owner log. Firestore holds
user-visible effects, status and their receipts.

- [Wire contract](../../docs/contracts/batch-go-wire.md) defines the Python/Go interfaces and receipts.
- [Migration notes](../../docs/batch-migration/README.md) link port owners and the planner spike.
- [Batch behavior contract](../../docs/contracts/batch.md) defines the B01–B29 replay assertions.

Every port call carries the tenant's live queue capability. Adapters validate it
and the expected scope before I/O. A GPU lease is a separate durable token issued
by the queue. It is checked independently of the scoped admission capability on
every GPU transition. Neither capability nor payload belongs in a job record.

## Contract checks

| Rule | Test |
| --- | --- |
| Each job starts at its declared step. Only projection uses an ordered queue lane. A commit successor preserves its immutable compute receipt. A new engine epoch gets a new queue key. | `TestJobContract` |
| The skeleton refuses work without performing effects. | `TestUnwiredHandlerParks` |
| A missing acoustic measurement and measured silence are distinct. | `TestComputeEvidenceDistinguishesUnknownAndZero` |
| Priority values keep the Python wire order. | `TestPriorityMatchesPythonWire` |

The implementation lanes add the B01–B29 rule and integration checks alongside
their code. Register real handlers only where every required port is wired.
