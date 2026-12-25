# integrationstailstore

Firestore transactions for the dark integrationstail unit. Provider credentials, network clients and worker admission are supplied separately.

- `TestCalendar` checks meeting restoration, onboarding, account selections and interval overlap.
- `TestImports` checks multipart validation and job transitions.
- `TestMessaging` checks partial settings and signed deliveries.
- `TestX` checks the retired sign-in answer, the optional handle and disconnect.
- `TestUpdateFences` checks that deletion blocks job changes and disconnect writes.

Run from backend-go with `./scripts/with-firestore.sh go test -race -count=1 ./internal/api/integrationstail ./internal/adapters/integrationstailstore`.
