# Pushd speaker learning tasks

The adapter creates unnamed Cloud Tasks for the dedicated backend-sync handler. The existing
Firestore ledger owns teaching identity, claim leases and learning outcomes.

| Rule | Test |
| --- | --- |
| Each accepted 105 creates an unnamed task 120 seconds after enqueue. Only identifiers and the sample rate enter the body. Creates that lose their response can yield duplicate tasks. | `TestEach105CreatesAnUnnamedTask` |
| An applied C4 projection gets a retry wake unless a confirmed task is scheduled after the refresh. Failed creates and expired schedule times cannot suppress the wake. | `TestAppliedProjectionCoalescesOnlyBeforeConfirmedDispatch` |

The C4 projection committer calls `ProjectionApplied` after committing readable audio. The caller can
use the error to record a wake failure. The adapter keeps up to 4096 confirmed schedule times per
process. Eviction and concurrent creates can produce extra hints. See
[the speaker learning contract](../../../../backend/docs/listen_pusher_pipeline/speakers.md#pushd-speaker-learning).
