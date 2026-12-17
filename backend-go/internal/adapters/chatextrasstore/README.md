# Chat extras persistence

Every write goes through docstore.Fenced with the active owner. Redis counts attempts
and invalidates task pages after a committed undo. Run the route tests with
scripts/with-firestore.sh scripts/with-redis.sh go test -race ./internal/adapters/chatextrasstore.
Only provider, billing, canonical retrieval and cross-domain effects are substituted.
