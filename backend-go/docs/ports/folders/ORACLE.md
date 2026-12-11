# Folders oracle

Round 8 integration base: `cb8d679e2d48898016d15ca0f98250a8a696b72d`.
65 recorded synthetic cases run against local Firestore and Redis. Python sources
were recorded from `012329830a9e` and were unchanged in this pass.

```text
PARITY unit=folders score=0.83 passed=54 total=65 failed=11 errors=0 unexplained=55 cost_over=10 rules_uncovered=0 stale=0 executed=65 comparisons=2290 python=012329830a9e harness=72628dd696db
SELFTEST unit=folders mutations=8 cases=67 applied=292 detected=292 missed=0
```

Round 8 replay before the fixes passed 43/65. Folder creation replays the
recorder's UUID sequence. Moves and deletes commit Home source and feed
invalidation with the versioned folder patch. The delete path uses scan update
times and recounts use transaction aggregation. Malformed folder GET returns
the recorded plain-text 500.

| Remaining area | Owner and evidence |
| --- | --- |
| Folder list and move projection | Conversations read. Both list cases differ on language, structured category and emoji, and synthesized clock and timestamps. Seven successful move cases differ on language and structured category and emoji. See [conversation views](requests/conversation-views.md). |
| Read costs | Both lists use 8 reads against Python's 7 after shared projected-snapshot reuse. Eight move cases still exceed the Python budget, including a missing destination (7 vs 6). The owner-view read before the transaction and the fresh view after a successful move each carry their own fence and conversation lookup. |
| F2 | The [Round 8 decision](../integration/answers/folders-parity-registration.md) keeps the 200-ID cap and atomicity. Python records 404 and Go returns 422. The Captain owns the exact departure expectation. |

Mutation testing requires a green baseline. The prior manual move mutation that
split the read and write let moves lose competing writes and point at a deleted
folder. Both emulator race tests caught it.
