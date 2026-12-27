# speakerstailstore

Run through scripts/with-firestore.sh and scripts/with-redis.sh with go test -race.
`TestOwnerAndDeletion` and `TestRollback` cover authority and atomic writes.
`TestRejectRestore` and `TestRestorePreservesLaterDecisions` cover generation fences.
`TestSettingsInvalidation` covers privacy retraction and cache eviction.
`TestPromptsAndMatches`, `TestClipAccess` and `TestRecordingScope` exercise the speaker routes.
`TestSpeakerMarkerFailure` and `TestRecordingMarker` check that an unavailable
visibility check returns 503 with `Retry-After: 2` for clips, prompts, rejections,
answers and recording speakers.
