# Native batch session engine in listend

The [admission switch](../live-listen.md#go-batch-session-admission) stays
at zero. No new routes, deployments or live ownership changes. The Go
engine can resume an existing drained recording on the Firestore emulator.
It orders original frames and pusher controls, then requires a matching
producer seal before disconnect. The current PCM-only writer cannot prove
original Opus custody. A future adapter must verify both media and manifest
generations, preserve regional routing and projection debt, and fence
writes against deletion and consent changes before any device receipt.

The [producer contract](../../../../backend-go/internal/adapters/listenbatch/README.md)
lists the emulator and Python interoperability checks.
