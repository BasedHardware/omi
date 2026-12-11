# Folders oracle

Base `08132ca50cdc4c366d2d6e3e55a9dea72c2f53aa` recorded 55/65.
The corpus has 65 synthetic cases against local Firestore and Redis. The Python
recording remains at `012329830a9e`.

- H9 supplies both conversation views. Parity already uses them. The apid factory
  uses the same adapter and is ready for the Captain to regenerate the mount list.
- D1 accounts for the metered deletion-marker reads in the ten affected list and
  move fixtures. The shell gate and all other reads still count. Response, state,
  writes and effects remain in comparison, including move-side Home invalidation.
- F2 keeps the recorded Python 404 and asserts the Captain's Go 422 above 200 IDs.
  Bulk moves at or below the cap remain atomic.

See the [Round 9 rulings](../integration/answers/round-9-h6.md).

## Verification

The combined local run passed build, vet, architecture, lint (0 issues),
Firestore and Redis race tests, and lanecheck (0 violations).

```text
PARITY unit=folders score=1.00 passed=65 total=65 failed=0 errors=0 unexplained=0 cost_over=0 rules_uncovered=0 stale=0 executed=65 comparisons=2294 python=012329830a9e harness=4dc67ce48a18 mutants_killed=17/20
SELFTEST unit=folders mutations=11 cases=68 applied=298 detected=298 missed=0
```

Seed 1 killed 85%, including every required kill. The surviving mutants
covered the stored name's upper bound, the malformed JSON error type, and
floating-point boolean coercion.
