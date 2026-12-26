# adminopstailstore

`TestHTTPRoutes` exercises the full dark unit, including the operator audit, diagnostic TTL and channel merge. `TestFences` checks ownership, deletion markers and legal holds. Tests open private emulator projects. See the [private service checks](../../api/adminopstail/README.md) for the mounted IAM routes.

From backend-go, run `scripts/with-firestore.sh scripts/with-redis.sh go test -race ./internal/api/adminopstail ./internal/adapters/adminopstailstore`.
