# integrationstailstore

Firestore transactions and single-use Redis state for the dark integrationstail unit. Provider credentials, network clients and worker admission are supplied separately.

- `TestCalendar` checks meeting restoration, onboarding, account selections and interval overlap.
- `TestImports` checks multipart validation and job transitions.
- `TestMessaging` checks partial settings and signed deliveries.
- `TestX`, `TestCallbackFailure` and `TestStateRaceAndFence` check PKCE, expiry, atomic consumption, failed exchanges and deletion.
- `TestUpdateFences` checks that deletion blocks job changes and disconnect writes.

Run from backend-go with `./scripts/with-firestore.sh ./scripts/with-redis.sh go test -race -count=1 ./internal/api/integrationstail ./internal/adapters/integrationstailstore`.

## Import jobs

Only cancellation and deletion belong to the full-mode `import-jobs` unit.
It needs the normal Firebase identity, activity and deletion gates and Firestore
read, update and delete access to `import_jobs/{id}`. Both lookups are point
reads. No upload bucket, worker or new index is involved. Cancellation reads
the settled job again and converts counters using the Python integer rules.

Extract `cmd/apidreplay/testdata/import-jobs.tar.gz` into an empty directory.
Use the port goldens recorder with `--unit import-jobs --dir <directory>` and run
`TestImportJobsPython` with Firestore and Redis. The retry seeds use the
post-cancel document and the absence left after a successful deletion.
