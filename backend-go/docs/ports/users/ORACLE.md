# Users oracle

45 cases recorded by the real FastAPI app at `be7cdd0c80d4` with the
Firestore emulator. The 13 parity-mounted operations span nine paths in the
recorded OpenAPI schema. Cases include missing and older user documents,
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

```
PARITY unit=users score=0.78 passed=35 total=45 failed=10 errors=0 unexplained=12 cost_over=0 rules_uncovered=0 stale=0 executed=45 comparisons=1021 python=be7cdd0c80d4 harness=8932ba36f660
SELFTEST unit=users mutations=8 cases=47 applied=202 detected=202 missed=0
```

Round 4’s 422 schema correction makes `users-location-refused` pass. Nine
cases differ on the generated memo token, including the new cache case.
The Redis observations in that case match. The profile projection remains
visible in `users-profile-old-shape`. The
[parity answer](../integration/answers/users-parity-observations.md)
specifies scoped token normalization and requires supported-client evidence
before approving a profile departure. The harness still needs that rule.
The [owner-contract answer](../integration/answers/users-remaining-owner-contracts.md)
keeps the remaining dependencies open.

The mutation runner stops at the initial parity gate. In Stage 1, a separate
Go overlay omitted location eviction and failed
`TestRevocationRemainsAuthoritativeWhenRedisCleanupIsLost` at the cleanup
assertion. The unmodified adapter passes that test.
