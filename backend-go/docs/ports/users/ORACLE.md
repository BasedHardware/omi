# Users oracle

44 cases recorded by the real FastAPI app at `a3dc2b0d4e93` with the
Firestore emulator. The 13 mounted operations span nine paths in the
recorded OpenAPI schema. Cases include missing and older user documents,
validation, grant and revocation, and D1. The shared harness records
Firestore and response effects. Redis cleanup is covered separately by a
real Redis test, including a committed revocation with a retained cache value.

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
PARITY unit=users score=0.77 passed=34 total=44 failed=10 errors=0 unexplained=12 cost_over=0 rules_uncovered=0 stale=0 executed=44 comparisons=993 python=a3dc2b0d4e93 harness=049b3878203c
SELFTEST unit=users mutations=8 cases=46 applied=197 detected=197 missed=0
```

Eight cases differ at a generated privacy version the current comparator
cannot normalize. The proposed profile projection is visible in
`users-profile-old-shape`. `users-location-refused` matches the Python
HTTP body and fails the Python-produced OpenAPI schema's 422 shape check.
See [shared requests](requests/parity-observations.md).

The harness generated 20 mutants and stopped at its initial parity gate.
A separate Go overlay omitted location eviction. With Firestore and Redis
running, `TestRevocationRemainsAuthoritativeWhenRedisCleanupIsLost` failed
at the expected cleanup assertion. The unmodified adapter passes it.
