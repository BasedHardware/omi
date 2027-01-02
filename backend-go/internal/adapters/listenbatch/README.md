# Mobile batch producer for listend

DESIGN: Go can open a fresh English mono mobile batch recording or
resume a drained producer within its grace window. Both require a verified
Firebase owner, independent Silero availability, a supported data plane,
cloud sync, a known device, shared receipt enrollment and framed Opus.
Live vendors, unsupported profiles and unresolved admission stay on Python.

Only an absent recording pointer can select creation. Check the mobile
and pipeline cohorts, runtime ramp, first-run compatibility, V3 capability
and holdout, subscription, privacy and calendar overlap before upgrade.
Repeat under the owner fence when claiming. A changed decision closes the
upgraded socket. Never rebind an orphaned row or overwrite a prior quiet job.
Store the conversation, root session, active producer, quiet wake and Home
invalidation together. The app's UUID names all three recording identities.
The indexed job survives a crash before the first lifecycle event.

A fresh capture of an owner in the seal cohort carries `record_seal_engine="go"`,
unless a legal hold or stopped builder would make workerd refuse it. The pusher
registers its audio and queues the seal. listend reads the same four settings as
`backend/config/record_seal_owner.py`. Give it the values backend-listen has
before raising `LISTEND_DIRECT_PERCENT`.

## Implicit state

The conversation and recording session share one random producer token.
Their Firestore transaction checks the account deletion marker, profile,
privacy generation, legal-hold gate, tombstone, both rows, the original
recording pointer and the indexed quiet check. Admission reads one flag
and up to nine documents for reconnects. Fresh discovery and claim each
read ten documents and run a one-result meeting query (plus index entries).
Fresh claim writes five documents and, for the seal cohort, reads two more. The first packet marks receipt of input
with eight reads and one write before buffering, even if decode fails. Producer checks read up to nine documents
per attempt, with two writes for claim or renewal and three for disconnect.
Each pack uses two route transactions (up to ten reads each), two pre-write
checks, two post-write deletion checks (three reads each, repeated once if one fails), a receipt check before
the relay and another before the send. Each pusher connection adds one check. At most four writes per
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
destructive gate, tombstone or account deletion. A failed pack ends the socket
and a new socket has a new capture root, so the cleanup happens in the same call.
For a new object a failed check is read once more. The delete has its own time,
apart from the check's, and up to three attempts. A 404 counts as erased. If the
authority stays unreadable, or every delete fails, the object is left to the purge.
Commit monotone audio bounds, projection
repair and regional discovery together under the same producer token.
The first verified decoded pack replaces the fresh creation point with its
frame span. Later Go and Python packs extend only a matching frame clock. This keeps
reconnect grace tied to committed audio without advancing a separate speech
or device clock.

New direct sessions use a 20-second message deadline, including up to
12 seconds for storage and 4 for projection. Direct drain jitter starts
when readiness drops, leaving a separate 24-second seal budget.
The pusher stream must negotiate timeline v2 before conversation ID (103)
and timestamped PCM (101). Its ACK cannot release the phone WAL. Only mapped
original packets produce an audio receipt. Queue it once the pack is durable and
the producer check has run, before the relay. Only account deletion keeps it out
of the queue. The session repeats the producer check immediately before each
send and sends nothing if that check fails for any reason. While the peer is
connected, a relay failure still sends the receipt, then ends the socket without
a drain. Once the peer has closed, no receipt is sent and the phone recovers
from its WAL. The repair debt owns the missing projection. A receipt leaves the
queue only after its send succeeds.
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
| `create` | create and `claim` / bump | Initial in-progress row, binding, token, lease and quiet wake |
| `received` | `note_server_batch_audio_received` / not_live | Input seen, no assertion of durable storage |
| `Claim` | `claim` / bump | New producer token, phase and boundary |
| `Check(renew=true)` | `renew` / not_live | Lease clocks only |
| `Expire` | `renew` / not_live | Shorten only both lease clocks, without asserting drain |
| `publish` | `note_server_batch_audio` / not_live | Audio bounds, matching frame span and received marker only |
| `Disconnect` | `disconnect` / bump | Phase, deadline, drained, shortened boundary and closed flag on a proven empty fresh exit |

## Crash and race table

| Event | Result |
| --- | --- |
| Competing create, orphan or stale quiet job | The transaction aborts before any opening event. |
| Clean close without input | Set the watched audio-closed flag and advance the quiet wake. The worker checks storage and lease expiry. |
| Input received without a verified manifest | No empty proof, drain or receipt. Original bytes remain due. |
| Competing reconnect, changed owner or revoked consent | No new binding or receipt. |
| Crash or ambiguous commit | No second writer. The existing quiet check and lease own recovery. |
| Failed drain or missing original frames | No drained mark. The client keeps its WAL. |
| Lost post-bump | The pending writer expires in 60 seconds. Python also rereads within 30 seconds. |
| Clean drop or explicit stop | After custody, release the recording lease and bring forward the indexed quiet check. |

Rollback leaves LISTEND_DIRECT_PERCENT at zero. No data migration or
reversal of an existing producer token is required.

| Rule | Test |
| --- | --- |
| Fresh capture, regional receipt, epoch and real Python handoff agree. | `TestBatchFreshMobileAndPythonResume` |
| A drop after the initial quiet timeout retains grace in Go and Python. | `TestBatchFreshLongSessionRetainsReconnectGrace` |
| Python and Go select the same owners and never mark an account workerd refuses. | `TestSealOwnersMatchPython`, `TestBatchFreshSealOwner` |
| Racing creators cannot split the binding, producer, quiet job or Home state. | `TestBatchFreshAtomicClaim` |
| Only a sealed no-input exit can assert emptiness. | `TestBatchFreshNoInputAndUncertainExit` |
| Recheck privacy, calendar, policy, profile and absence at commit. | `TestBatchFreshRefusesChangesBeforeClaim`, `TestBatchFreshRampDenialOverridesSnapshot` |
| Python and Go can resume each other's drained rows. The Python fixture exercises the actual server-batch decision and competing claim. | `TestBatchPythonAndGoResumeOneAnother` |
| Claim and disconnect bump the epoch before and after each transaction. The quiet check follows the bounded deadline. | `TestBatchProducerClaimDisconnectEpoch` |
| Missing privacy state matches only generation zero. | `TestBatchMissingPrivacyRequiresZeroGeneration` |
| A typed recording span bounds quiet even when audio arrived more recently. | `TestBatchTypedSpeechBoundsQuietEvenWhenAudioIsRecent` |
| A revocation during sealing prevents a drain and quiet wake change. | `TestBatchProducerRevokedDuringSeal` |
| Overlapping writers release only their own pending token, including after cancellation. | `TestBatchEpochOverlapCancellationAndFailure` |
| Deletion, migration, privacy generation, tombstone, device or ownership changes and missing recovery jobs refuse the claim. | `TestBatchProducerRefusesStaleAndPrivateRows` |
| Original Opus, encrypted manifest, projection and Python wire validation agree. | `TestBatchMobileOriginalReceiptAndProjection` |
| No ACK on incomplete objects or on a tombstone, privacy revocation or stale producer before the pack is durable. | `TestBatchMobileNeverAcknowledgesPartialCustody` |
| A relay failure after the commit keeps the receipt and never stores the pack twice. | `TestReceiptSurvivesRelayFailureAfterCommit`, `TestBatchMobileDeliversReceiptWhenPusherFails` |
| Of all check failures after the commit, only account deletion keeps the receipt out of the queue. | `TestReceiptAfterCommitWithholdsOnlyForAccountDeletion` |
| Account deletion that starts after the receipt is queued still withholds it, with or without a relay failure. | `TestDeletionBeforeSendWithholdsReceipt` |
| A receipt stays queued until its send succeeds. | `TestEventsStayQueuedUntilDelivered` |
| Retry obeys the reserved destination and published generations. | `TestBatchMobileRouteRetryPinsOriginalDestinationAndGenerations` |
| Account deletion that starts during an upload erases the generation just created, keeps an earlier one and leaves an unreadable authority to the purge. | `TestAccountDeletionDuringUploadErasesOnlyTheNewGeneration` |
| A socket erases its own raced upload despite one failed or slow check, failed deletes or a purge that was first, and sends no receipt. | `TestSocketErasesUploadRacedByDeletion` |
| One failed check alone does not fail the pack. | `TestSocketKeepsUploadAfterCheckBlip` |
| Checks and deletes after an upload are bounded, and an earlier generation is never deleted. | `TestCreateBoundsItsRetries` |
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
{"version":2,"project":"based-hardware","database":"omi-uc1","stage":"prod",
 "issued_at":"2026-12-21T00:00:00Z","expires_at":"2026-12-21T01:00:00Z",
 "producer_reconnect":true,"directory_routing":"off","account_cutover":"off",
 "fresh":{"intake":"mobile_batch","mobile_percent":100,"batch_fallback_percent":42.5,
 "owner_overrides":"firestore_only","v3_stage":"beta","v3_holdout":true}}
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

Use version 2 for both reconnects and new recordings. The fresh section
attests the effective mobile intake policy and the fallback when no runtime
batch percentage exists. The transactional ramp takes precedence. Only
deployments with all owner overrides in Firestore are supported. Never copy
an account allowlist into the snapshot. Match the V3 stage and holdout
policy and supply the same first-week settings as listen. If any effective
value cannot be proven, keep the percentage at zero.
