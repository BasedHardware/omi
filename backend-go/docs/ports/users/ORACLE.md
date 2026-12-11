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
