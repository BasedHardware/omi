# Mobile batch producer for listend

DESIGN: Go can resume a previously bound, English, mono mobile batch recording.
The server supplies the current policy, verified owner, privacy generation,
source, device, recording and origin. Only a previously drained disconnect
inside its grace window can change producer. A fresh recording, uncertain
policy, calendar extension, migration, unowned capture or live provider
stays on the Python path. The factory requires independent Silero availability,
a verified Firebase owner, a supported data plane and privacy policy,
the shared mobile receipt rule and an explicit framed Opus handshake.
It never creates a recording or starts streaming STT.

## Implicit state

The conversation and recording session share one random producer token.
Their Firestore transaction checks the account deletion marker, profile,
privacy generation, legal-hold gate, tombstone, both rows, the original
recording pointer and the indexed quiet check. Admission reads one flag
and up to nine owner documents. Producer checks read up to nine documents
per attempt, with two writes for claim or renewal and three for disconnect.
Each pack uses two route transactions (up to ten reads each), two pre-write
checks, two post-write deletion checks (three reads each) and a final receipt
check. Each pusher connection adds one check. At most four writes per
pack cover reservation, regional publication, audio bounds and projection debt.
The 20-second producer check renews every 120 seconds. Retries repeat reads.
Claim and disconnect bracket the entire transaction with the Python Redis
epoch protocol. Renewal changes only the lease. Redis is a hint. The
account and recording fences are authoritative.

## Original audio

A socket owns a random capture root, sequence, sample clock and bounded
pack. A pack ends at 15 seconds of PCM or 4,096 packets, an hour boundary,
a discontinuity, a decode-state transition, a checkpoint or shutdown.
Reserve the raw-live route before create-only media and manifest writes.
Verify both exact generations and their plaintext digests. Keep the private
or regional destination on retry, including after rollback. Recheck deletion
after uploads and remove only the generation just created on a confirmed
destructive gate or tombstone. Commit monotone audio bounds, projection
repair and regional discovery together under the same producer token.

New direct sessions use a 20-second message deadline, including up to
12 seconds for storage and 4 for projection. Direct drain jitter starts
when readiness drops, leaving a separate 24-second seal budget.
The pusher stream must negotiate timeline v2 before conversation ID (103)
and timestamped PCM (101). Its ACK cannot release the phone WAL. Only mapped
original packets produce an audio receipt, after the final producer check.
After a peer restart the next pack opens and binds a new timeline.
An ambiguous send is never replayed. On an unsealed exit, expire only this
producer's lease clocks. After a transient error or three-second timeout,
retry once with a fresh six-second budget. Each attempt repeats the
owner, privacy and token checks. Deletion or a fence stops retries.
A sustained outage leaves the 300-second crash lease in force and the
phone keeps its WAL. Neither attempt asserts drain or acknowledges audio.

## Listen epoch writer inventory

The Python inventory scans Python ASTs. Its `listen_batch_reconnect`
entries map to these Go methods, exercised against real Redis.

| Go method | Python classification | Watched change |
| --- | --- | --- |
| `Claim` | `claim` / bump | New producer token, phase and boundary |
| `Check(renew=true)` | `renew` / not_live | Lease clocks only |
| `Expire` | `renew` / not_live | Shorten only both lease clocks, without asserting drain |
| `publish` | `note_server_batch_audio` / not_live | Audio bounds and received marker only |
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
| Original Opus, encrypted manifest, projection and Python wire validation agree. | `TestBatchMobileOriginalReceiptAndProjection` |
| No ACK on incomplete objects, tombstone, privacy revocation, stale producer or pusher failure. | `TestBatchMobileNeverAcknowledgesPartialCustody` |
| Retry obeys the reserved destination and published generations. | `TestBatchMobileRouteRetryPinsOriginalDestinationAndGenerations` |
| Only an active destructive operation blocks a well-formed owner gate. | `TestBatchMobileDeletionGateHistory` |
| A 1012 restart requires a fresh v2 handshake and rebind before the next PCM. | `TestBatchMobileRebindsAfterPusherRestart` |
| An upload taking over four seconds can still produce an original receipt. | `TestBatchMobileStorageHasIndependentBudget` |

Run from backend-go with a backend Python 3.11 environment and local emulators.

```sh
LISTEND_TEST_PYTHON="$PWD/../backend/.venv/bin/python" scripts/with-redis.sh scripts/with-firestore.sh go test ./internal/adapters/listenbatch
```

## Deployment policy

Keep `LISTEND_DIRECT_PERCENT=0` until Release can attest the effective
Python policy for this deployment. At zero, no policy file or direct
clients are needed. A positive percentage requires an immutable, read-only
`/etc/listend/direct-policy.json` (at most 16 KiB). For example, this
illustrates the schema with a bounded validity interval:

```json
{"version":1,"project":"based-hardware","database":"omi-uc1","stage":"prod",
 "issued_at":"2026-12-21T00:00:00Z","expires_at":"2026-12-21T01:00:00Z",
 "producer_reconnect":true,"directory_routing":"off","account_cutover":"off"}
```

Only issue a snapshot while all assertions hold. Roll back to zero and drain
before changing them. Bind it to the Firestore target and deployment stage.
Unknown or duplicate keys, an incompatible target, unsupported mode, missing
file, future issue time or expiration prevent direct admission and return
503 on readiness at a positive percentage. Readiness and new admissions
check the startup bytes and validity window again, including immediately
before upgrade. Replace pods to take up a new snapshot. Existing sockets
retain their owner until close. The snapshot contains no account IDs or
credentials and never replaces per-owner privacy or custody checks.
