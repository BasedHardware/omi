# Pushd speaker learning tasks

The adapter creates unnamed Cloud Tasks for the dedicated backend-sync handler. The existing
Firestore ledger owns teaching identity, claim leases and learning outcomes.

| Rule | Test |
| --- | --- |
| Each accepted 105 creates an unnamed task 120 seconds after enqueue. Only identifiers and the sample rate enter the body. Creates that lose their response can yield duplicate tasks. | `TestEach105CreatesAnUnnamedTask` |
| An applied C4 projection gets a retry wake unless a confirmed task is scheduled after the refresh. Failed creates and expired schedule times cannot suppress the wake. | `TestAppliedProjectionCoalescesOnlyBeforeConfirmedDispatch` |

The socket recorder in `cmd/pushd/testdata/record.py` runs direct Python learning and the
backend-sync task receiver against separate emulator owners. It compares the job ledger
and extraction arguments after duplicate learns, early and due retries, and authorization
decisions. Audio extraction, OIDC and identity scheduling stay outside this comparison.
`TestPythonLearningTasks` checks the Go Cloud Tasks request against each receiver input
and rejects the malformed cases before enqueue.

The pushd drain calls `ProjectionApplied` for readable audio observed at seal. The caller can
use the error to record a wake failure. The adapter keeps up to 4096 confirmed schedule times per
process. Eviction and concurrent creates can produce extra hints. See
[the speaker learning contract](../../../../backend/docs/listen_pusher_pipeline/speakers.md#pushd-speaker-learning).
