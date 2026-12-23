# Keep the Go cleanup obligation for a released source

A visible conversation can release several [source recordings](../conversations-v3.md#deleting-the-final-claim-on-a-recording). Go stores the chunks and results under each source ID. A missing session stamp on the visible conversation cannot prove that the sources have no Go data.

The Python producer (`V3_SOURCE_CASCADE`), dispatcher (`V3_SOURCE_DISPATCH`) and the private Go handler (`v3SourcePurge`) are both off. No historical scan runs. Before activation, migrate the nullable columns, replace every older worker, test Firestore and SQL together including late settlement and inferred deletion, then separately review activation. To stop new work, disable production of new markers first and keep both consumers until pending notices drain. Do not downgrade workers while any shared original remains pending.

Unsettled multipart uploads defer enqueue. A committed receipt that names an erased chunk becomes ineligible for replay. Shared originals remain pending in `v3_original_pending` until every referenced chunk has been erased and accounted for. Separate extraction of a surviving chunk from an original is outside this change. Legal holds and the existing erasure gate still apply.

[Python transaction tests](../../../tests/unit/test_go_v3_source_erasure.py) cover partial deletion, transfer, settlement after deletion, and retry. [SQL tests](../../../../backend-go/internal/adapters/sessionprivacy/v3_source_test.go) use synthetic chunks and a simulated object store.

When enabled, a new cascade tombstone carries `v3_source_cascade`. Only removal of an actual last claim marks the recording with `v3_go_source_release`. Processing may finish later. The audio purge transaction rechecks that the source is complete, unclaimed and outside pending work, then records `v3_source_notice` and a separate `go_source_due_at` obligation. An authenticated POST to `/internal/batch/privacy/v3-source-delete` carries the owner and source ID. Only a 204 acknowledges durable SQL enqueue.

The ordinary workerd additive installer covers queue and sessionstore only. A disabled worker can run on privacy schema 008. Before enabling source notices, use the reviewed workerd migration path for 009. Both runtime startup and the preflight probe require the new columns when source notices are enabled. The [compatibility test](../../../../backend-go/cmd/workerd/v3_source_test.go) runs a legacy deletion on 008, checks that activation is refused there, and verifies readiness after migration.
