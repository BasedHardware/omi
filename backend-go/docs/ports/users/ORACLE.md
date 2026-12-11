# Users oracle

The real FastAPI app at `fbbdf09155de` recorded the cases on the
Firestore emulator. The draft serves 18 operations in the parity binary. Cases include missing and older user documents,
validation, grant and revocation, and D1. The shared harness records
Firestore and response effects. `users-location-revoke-cache` observes deletion
of the caller’s Redis location key and preservation of a second tenant’s key.
The Redis adapter test also covers a committed revocation with a retained cache value.

| Path group | Python business Firestore reads/writes | Go business Firestore reads/writes |
| --- | --- | --- |
| Profile and setting GET, excluding catalog | 0–1 / 0 | 1 / 0 |
| Language catalog | 0 / 0 | 0 / 0 |
| Language PATCH | 0 / 2 | 0 / 1 |
| Transcription and onboarding PATCH | 0 / 0–1 | 0 / 0–1 |
| Recording permission POST | 0 / 1 before projection | 0 / 1 |
| Location consent PUT | 0 / 1 before projection | 0 / 1 |

The table excludes auth/gate reads and any shared privacy version write.
There are no paid provider calls in the draft. Language/transcription cache
eviction and location revoke eviction are best effort after commit.

The memo-emitting Firestore cases opt into
`privacy-memo-version`. The rule checks lowercase 32-hex versions and
rotation when a prior version is seeded. Recording permission also invalidates
Home policy in the fenced transaction. The two Home UUIDs use the recorder’s
seeded sequence in parity and fresh UUIDs at runtime. Location consent’s corpus OpenAPI
slice admits the FastAPI validation list and the disclosure refusal string
under 422. The old-profile case includes the stored onboarding map.
Boundary cases cover a 50-character update channel, zero confidence,
longitude 180, and the Traditional Chinese language alias with a seeded
prior memo version.

The [owner-contract answer](../integration/answers/users-remaining-owner-contracts.md)
and [design](DESIGN.md#draft-boundary-and-cache-retention) identify the
remaining dependencies.

## Round 12 verification

Base `1961f51dd5922cf59c8846f17ddfb2c3e11849f0`, harness `58981b0b233a`,
Python `fbbdf09155de`. The baseline replay passed 59/59 (1.00) with zero
errors, unexplained differences, or cost overruns. The official seed-1
mutation run killed 13/20 (65%) with zero must-kill survivors. The comparator
self-test detected 258/268 mutations at baseline and 267/277 with the two
new recordings. The token self-test detected 8/8 in both runs.

The expanded replay passed 61/61 (1.00), with 1,375 comparisons and zero
errors, unexplained differences, or cost overruns. The official command
`make parity-mutate UNIT=users` killed 16/20 (80%), including all four
must-kill mutants.
All 20 overlays built. The new kills came from three checks:

| Mutant | Check | Observed failure |
| --- | --- | --- |
| 08 | `users-geolocation-north-pole` | Latitude 90 was rejected instead of deduplicated. |
| 13 | `users-assistant-maximum-confidence` | Confidence 1.0 incorrectly returned a validation error. |
| 17 | `TestTranscriptionPreferencesUpdateEvictsCachedOwnerProjection` | The old preferences stayed in the owner's Redis cache. |

Both new outcomes were recorded twice from FastAPI on the Firestore emulator
and matched byte for byte. The adapter test ran with Firestore and Redis.

The ten comparator misses all come from the baseline corpus. The
`drop-write` probe removes the first sorted Firestore document, which is
the privacy memo in those cases. The shared memo normalizer rejects the
missing document before comparison, while the self-test requires a
`missing` difference. The shared harness needs to report the missing
document as a difference while still rejecting malformed or unrotated memo
versions.
