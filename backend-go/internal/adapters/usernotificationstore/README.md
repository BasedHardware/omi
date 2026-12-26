# User notification store

- `TestRoutes` drives defaults, mutations, range errors, and authentication through apix and Firestore.
- `TestLegacyMigrationAndOrderedReplay` covers the legacy token field, fallback deduplication and exact retries after a newer timezone sync.
- `TestConcurrentScheduleAndDeletionFence` covers schedule initialization racing an opt-out and registration blocked by deletion.
- `TestRegistrationCommitOrder` checks the relative update timestamps of migrated and new tokens and the final profile write.

The ordered replay includes a nonnumeric stored order (Python returns
a plain 500), boolean order, non-string legacy token, competing payload,
duplicate token and fallback cleanup. The incoming order cap keeps every
accepted order exactly representable as a float. The legacy lookup filters
on token and stops at one match. Python streams the device collection.
Each separate write still needs a fresh account fence.

Keep the notification senders separate. The app sender has its own
authorization, installation and delivery checks. The team sender has
no direct caller in the checked clients. Registration still needs the
PostHog lifecycle event before an analytics-equivalent cutover.
