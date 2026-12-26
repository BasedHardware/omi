# User notification store

- `TestRoutes` drives defaults, mutations, range errors, and authentication through apix and Firestore.
- `TestLegacyMigrationAndOrderedReplay` covers the legacy token field, fallback deduplication and exact retries after a newer timezone sync.
- `TestConcurrentScheduleAndDeletionFence` covers schedule initialization racing an opt-out and registration blocked by deletion.
