# adminopstailstore

`TestHTTPRoutes` exercises the full dark unit, including the operator audit, stage-cache eviction, diagnostic TTL and channel merge. `TestFences` checks ownership, deletion markers and legal holds. Tests open private emulator projects and use unique Redis keys. External identities and jobs are supplied only in tests.

From backend-go, run `scripts/with-firestore.sh scripts/with-redis.sh go test -race ./internal/api/adminopstail ./internal/adapters/adminopstailstore`.
