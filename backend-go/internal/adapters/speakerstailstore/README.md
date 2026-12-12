# speakerstailstore

Run through scripts/with-firestore.sh and scripts/with-redis.sh with go test -race.
`TestOwnerAndDeletion` and `TestRollback` cover authority and atomic writes.
`TestRejectRestore` and `TestRestorePreservesLaterDecisions` cover generation fences.
`TestSettingsInvalidation` covers privacy retraction and cache eviction.
`TestPromptsAndMatches`, `TestClipAccess` and `TestRecordingScope` exercise the speaker routes.
`TestJournalRoundTrip`, `TestJournalLimits`, `TestPutCustody` and
`TestPutRevokedDuringStorage` verify source binding, capacity, replay and revocation.
