# Mobile batch producer for listend

DESIGN: Go can resume a previously bound, English, mono mobile batch recording.
The server supplies the current policy, verified owner, privacy generation,
source, device, recording and origin. Only a previously drained disconnect
inside its grace window can change producer. A fresh recording, uncertain
policy, calendar extension, migration, unowned capture or live provider
stays on the Python path. No production factory is installed in this change.

## Implicit state

The conversation and recording session share one random producer token.
Their Firestore transaction checks the account deletion marker, profile,
privacy generation, tombstone, both rows and the indexed quiet check.
At most seven reads per attempt, two writes for claim/renew, three for
disconnect including the finalization wake. No per-frame database work.
Claim and disconnect bracket the entire transaction with the Python Redis
epoch protocol. Renewal changes only the lease. Redis is a hint. The
account and recording fences are authoritative.

## Listen epoch writer inventory

The Python inventory scans Python ASTs. Its `listen_batch_reconnect`
entries map to these Go methods, exercised against real Redis.

| Go method | Python classification | Watched change |
| --- | --- | --- |
| `Claim` | `claim` / bump | New producer token, phase and boundary |
| `Check(renew=true)` | `renew` / not_live | Lease clocks only |
| `Disconnect` | `disconnect` / bump | Phase, deadline and drained |

## Crash and race table

| Event | Result |
| --- | --- |
| Competing reconnect, changed owner or revoked consent | No new binding or receipt. |
| Crash or ambiguous commit | No second writer. The existing quiet check and lease own recovery. |
| Failed drain or missing original frames | No drained mark. The client keeps its WAL. |
| Lost post-bump | The pending writer expires in 60 seconds. Python also rereads within 30 seconds. |
| Clean drop or explicit stop | After custody, release the recording lease and bring forward the indexed quiet check. |

Rollback leaves LISTEND_DIRECT_PERCENT at zero. No data migration or
reversal of an existing producer token is required.

| Rule | Test |
| --- | --- |
| Python and Go can resume each other's drained rows. The Python fixture exercises the actual server-batch decision and competing claim. | `TestBatchPythonAndGoResumeOneAnother` |
| Claim and disconnect bump the epoch before and after each transaction. The quiet check follows the bounded deadline. | `TestBatchProducerClaimDisconnectEpoch` |
| Missing privacy state matches only generation zero. | `TestBatchMissingPrivacyRequiresZeroGeneration` |
| A typed recording span bounds quiet even when audio arrived more recently. | `TestBatchTypedSpeechBoundsQuietEvenWhenAudioIsRecent` |
| A revocation during sealing prevents a drain and quiet wake change. | `TestBatchProducerRevokedDuringSeal` |
| Overlapping writers release only their own pending token, including after cancellation. | `TestBatchEpochOverlapCancellationAndFailure` |
| Deletion, migration, privacy generation, tombstone, device or ownership changes and missing recovery jobs refuse the claim. | `TestBatchProducerRefusesStaleAndPrivateRows` |

Run from backend-go with a backend Python 3.11 environment and local emulators.

```sh
LISTEND_TEST_PYTHON="$PWD/../backend/.venv/bin/python" scripts/with-redis.sh scripts/with-firestore.sh go test ./internal/adapters/listenbatch
```
