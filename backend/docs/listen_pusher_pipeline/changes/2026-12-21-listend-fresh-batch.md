# Fresh mobile batch sessions in Go

The [direct percentage](../live-listen.md#go-batch-session-admission) stays
at zero. Positive readiness requires the version 2 [deployment policy](../../../../backend-go/internal/adapters/listenbatch/README.md#deployment-policy)
and matching first-week settings. Owner overrides must live in Firestore.
The runtime ramp still supersedes the snapshot fallback.
A positive percentage samples owners. It never grants batch eligibility.

An absent recording pointer selects read-only discovery. Defer to the
proxy for a calendar overlap, first-run live words, BYOK, Plus warnings,
unsupported input or uncertain state. The write transaction rechecks all
creation fences before sending the session event. It creates a private
capture, recording lease, producer and indexed quiet job and invalidates
Home. V3 intake follows the stored marker. No live provider starts.

Before buffering the first packet, mark input received. Only the original
[receipt protocol](2026-12-21-listend-batch-receipts.md) can release the
phone WAL. A clean empty close wakes the quiet worker for independent
storage and lease checks. An uncertain tail keeps its recovery obligation.
See the [writer inventory and read budget](../../../../backend-go/internal/adapters/listenbatch/README.md).

Compare direct batch socket counts with eligible starts, producer conflicts,
missing receipts and quiet recovery. Set the direct percentage to zero and
drain to return new admissions to the proxy. Existing recordings can resume
in Python. Both writers advance the matching frame span when original
audio commits, preserving reconnect grace across rollback. There is no migration or deployment in this change.
