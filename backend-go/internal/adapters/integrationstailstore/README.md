# integrationstailstore

Firestore transactions and single-use Redis state for the dark integrationstail unit. Provider credentials, network clients and worker admission are supplied separately.

- `TestCalendar` checks meeting restoration, onboarding, account selections and interval overlap.
- `TestCoverageSkipsDeletedConversations` checks that a deleted or discarded conversation covers no time.
- `TestImports` checks multipart validation and job transitions.
- `TestMessaging` checks partial settings and signed deliveries.
- `TestX`, `TestCallbackFailure` and `TestStateRaceAndFence` check PKCE, expiry, atomic consumption, failed exchanges and deletion.
- `TestUpdateFences` checks that deletion blocks job changes and disconnect writes.

Run from backend-go with `./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race -count=1 ./internal/api/integrationstail ./internal/adapters/integrationstailstore`.
