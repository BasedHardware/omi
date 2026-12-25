# taskspacestailstore

Use a Firestore emulator and Redis with the API test kit. External ports are deterministic test implementations.

| Rule | Test |
| --- | --- |
| Merge selections, clear defaults and stop cyclic pagination | `TestIntegrationLifecycle` |
| Single-use state, provider binding and callback persistence | `TestOAuth` |
| Refuse deleting owners at admission and commit | `TestFencing` |
| Bind devices, recheck rollout and require service OIDC | `TestRecommendationsAndSweep` |
| Admit generation once, restart stale claims and throttle | `TestWrapped` |
| Sign pages, split budgets, encode bytes and preserve cell failures | `TestSpaces` |
| Reject concurrent state redemption and a marker after redemption | `TestGrantRace` |
| Only one concurrent generation claim succeeds | `TestConcurrentWrappedClaims` |
| Enforce cursor, mutation and continuation budgets independently | `TestSpaceBudgets` |
