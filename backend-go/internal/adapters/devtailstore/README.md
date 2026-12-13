# devtailstore

Use the Firestore and Redis wrappers from backend-go. External dependencies are injected. Tests use local recorders for those ports.

- `TestCredentialLifecycle` and `TestRefusedRevocation` cover hash storage, isolation and permanent revocation.
- `TestMemoryLifecycle`, `TestActions`, `TestConversations` and `TestGoalProgress` exercise the mounted handlers with real storage.
- `TestDeletionFence` checks the shell and direct transaction fences. `TestScopeAndValidation` checks refused requests.

Run `scripts/with-firestore.sh scripts/with-redis.sh go test -race -count=1 ./internal/adapters/devtailstore`.

`TestGrantRevokedDuringSearch` and `TestStaleHits` exercise index races and visibility filters. `TestConcurrentProgress` verifies sequence allocation. `TestMemoryBurst` covers isolated Redis windows. `TestMalformedKeyMetadata` and `TestTaskGeneration` reject invalid persisted authority.
