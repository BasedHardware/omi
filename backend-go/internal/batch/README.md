# Batch kernel

The kernel owns coordination for Go-pinned owners. Python keeps ingestion, GPU
execution, spend policy and transcript planning. The queue issues and fences claims. The batch compute ledger
records charged and refunded attempts for policy. Postgres holds batch facts and the ordered owner log. Firestore holds
user-visible effects, status and their receipts.

- [Wire contract](../../docs/contracts/batch-go-wire.md) defines the Python/Go interfaces and receipts.
- [Migration notes](../../docs/batch-migration/README.md) link port owners and the planner spike.
- [Batch behavior contract](../../docs/contracts/batch.md) defines the B01–B29 replay assertions.

Every port call carries the tenant's live queue capability. Adapters validate it
and the expected scope before I/O. A GPU lease is a separate durable token issued
by the queue. It is checked independently of the scoped admission capability on
every GPU transition. Neither capability nor payload belongs in a job record.

## Compute lease recovery

GB-02 is the proposed replay rule for reclaiming an expired lease at the next
queue claim. The batch store supplies the expired predecessor's token,
deadline and charged attempt to `DecideCompute`. The shell settles the
resulting retry or terminal disposition with the new token before delivery.
The operation identity stays stable across claims, and the previous token
cannot renew or settle.

Voluntary release uses the retry due time from `DecideCompute` and bypasses
the queue retry cap. The batch store records the attempt as charged and the
bridge uses `Yield` to schedule that exact decision. R8 compares terminal
dispositions with Python.

## Contract checks

| Rule | Test |
| --- | --- |
| Each job starts at its declared step. Only projection uses an ordered queue lane. A commit successor preserves its immutable compute receipt. A new engine epoch gets a new queue key. | `TestJobContract` |
| The skeleton refuses work without performing effects. | `TestUnwiredHandlerParks` |
| A missing acoustic measurement and measured silence are distinct. | `TestComputeEvidenceDistinguishesUnknownAndZero` |
| Priority values keep the Python wire order. | `TestPriorityMatchesPythonWire` |
| B03/B04 preserve the first handle, validate all siblings, and preserve exact capture precision and source-only authority. | `TestB03CanonicalEnvelopeExcludesHandleAndPreservesFacts`, `TestB04AdmissionEnvelopeBounds` |
| B08 holds exhausted funded routes and refuses unversioned exhaustion. | `TestB03AdmissionIdentityAndB08Funding` |
| A lost ledger-bind response reconciles and activates the full prepared sibling set. | `TestAdmissionInitializationReconcilesLostBindReply` |
| B11 requires a token-bound grant, settles once, and enqueues its successor atomically. | `TestExternalComputeRequiresGrantAndSettlesExactlyOnce` |
| GB-02 applies the expiry disposition before handing work to a new claim. | `TestReclaimedLeaseAppliesExpiryBeforeDelivery` |
| A voluntary release retains its batch attempt and uses the rule's retry due time. | `TestVoluntaryReleaseKeepsBatchAttemptAndUsesRuleDueTime` |
| B14–B15 require a paid reservation before a vendor call and recover a lost reply without a second charge. | `TestProviderHoldsBeforePayAndRecoversOneCharge` |

The implementation lanes add the B01–B29 rule and integration checks alongside
their code. Register real handlers only where every required port is wired.
