# Batch content ledger

The adapter uses the Python stage's content and owner collections in the same
Firestore database. The hand-back and admission wire pin is `batch_engine` and
`batch_engine_epoch`. The content ledger records the first handle, admission digest,
generation and accept timestamp. The caller owns the Postgres prepare/activate
transaction and supplies the staged upload separately. Fresh admission fails closed unless
the binary supplies an authoritative funding observer through `AdmissionPolicy`.

| Rule | Emulator test |
| --- | --- |
| F4 binds the complete intake's digest once and recovers the first handle after an ambiguous reply. | `TestAdmissionBridgeReplaysFirstHandleAndMetersFence` |
| Fresh admission requires an authoritative funding observation. | `TestFreshAdmissionRequiresAuthoritativeFunding` |
| Binding refuses foreign-tenant calls and preserves a legacy claimant. | `TestBindingPreservesLegacyClaimAndChecksTenant` |
| E7 reads the marker, global epoch, Python-keyed privacy authority, and each distinct source or target tombstone inside the admission write transaction. | `TestBindingUsesPythonPrivacyKey`, `TestBindingRefusesErasedAuthorities`, `TestAdmissionBridgeReplaysFirstHandleAndMetersFence`, `TestGlobalFreezeSerializesWithVisibleWrite` |
| The pin serializes with admission. Hand-back carries both the log tail and the original capture watermark, advances the epoch, and replays without writing. | `TestBindSerializesWithPinFlip`, `TestHandBackCarriesHeadAndFencesOldAdmission` |
| An expired capability aborts a staged write before commit. | `TestFencedWriteLosesLeaseBeforeCommit` |
| An exact F3 part receipt replays without writing. A changed digest or tombstoned target is refused. | `TestPartReplayWritesNothingAndHonorsTargetTombstone` |
| Erasure requires its exact pre-existing fence. | `TestEraseChecksExactFence` |

The meter counts `privacy_read` (marker, global epoch, owner authority, and tombstones), `read`
(pin and content), and `write` (staged writes). An uncontended admission with
N distinct conversation IDs uses 3 + N privacy reads, 2 additional reads and
one write. Retries add another attempt's reads. The platform does not expose a
callback for a failed marker RPC. The meter can count a marker read when the
callback runs or when an existing marker refuses the operation.

Hand-back assumes the caller has closed Go admission and drained the owner.
It rejects a head with pending projection. The kernel has no new projection,
status or completion writes. F3 replay reads receipts on the content ledger and
returns the deferred error when a part needs its first application.

An owner-cancel fence lives on the content-ID document. The current
`EraseScope` carries the upload handle only. The binary supplies an owner-scoped
prepared-upload lookup through `CancelContent`. With no lookup configured, the
port refuses cancellation.

The privacy authority at `batch_pipeline_privacy/{hex(sha256(uid))}` must have
a valid schema-1 memo token and server update time. A missing, frozen, or
malformed global epoch refuses work. Firestore serializes authority and epoch
changes against fenced writes.
This adapter writes no privacy authority fields.

Admission seeds queued phone status. Status versions only advance, and an
authority denial redacts the result even when seen by an older status writer.
`TestPhoneStatusIsMonotonicAndRevocationRedactsResult` covers both transitions.

Go privacy authority transitions use `WritePrivacyAuthority` at the SHA-256
owner key. `TestPrivacyAuthorityRotatesMemoWitnessAtomically` checks the
generation, flags, new 32-character token and refusal of an old token.

| Completion rule | Check |
| --- | --- |
| Positive completion updates the hourly and monthly counters once and writes the cumulative charge in the content receipt. | `TestCompletionBillsHourlyAndMonthlyOnce` |

The replay binds a local once-key recorder to the guarded fair-use adapter.
A serving runtime must supply the existing fair-use accounting service.
