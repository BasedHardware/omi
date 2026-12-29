# speakerstailstore

Run through scripts/with-firestore.sh and scripts/with-redis.sh with go test -race.
`TestOwnerAndDeletion` and `TestRollback` cover authority and atomic writes.
`TestRejectRestore` and `TestRestorePreservesLaterDecisions` cover generation fences.
`TestSettingsInvalidation` covers privacy retraction and cache eviction.
`TestPromptsAndMatches`, `TestClipAccess` and `TestRecordingScope` exercise the speaker routes.
`TestSpeakerMarkerFailure` and `TestRecordingMarker` check that an unavailable
visibility check returns 503 with `Retry-After: 2` for clips, prompts, rejections,
answers and speaker renames. The recording picker answers 503 for its own marker check.

## Owner voice history and preferences

Both new routes use the existing speakerstail mutation selection. Reading
voice matches can reconcile learning jobs. No deployed selection changes.

Follow the [recorder instructions](../../api/speakers/README.md#python-replay)
once each for `speakers-matches` and `speakers-settings`. The cases include
the Python response and changed documents and Redis entries. The storage
fake and the loopback GCS server use the same encrypted binary16 fixtures.
Run with the Firestore emulator available and FIRESTORE_EMULATOR_HOST set.

```bash
./scripts/with-postgres.sh ./scripts/with-redis.sh go test -count=1 -v ./cmd/apidreplay -run 'TestVoice(Matches|Settings)'
```

| Replay case | Go Firestore reads | Python Firestore reads |
| --- | ---: | ---: |
| One voice match | 10 | 12 |
| Six people sharing a ledger | 26 | 35 |
| Six distinct ledgers | 26 | 45 |
| 504 people | 513 | 515 |
| Preference opt-out and retry, each | 7 | 8 |
| Resume after a newer enrollment | 16 | 18 |
| Scrub 101 conversations | 515 | 517 |

The replay includes admission in each count. Neither handler uses SQL.
The settings response resolves defaults from the pre-write read. Each
nonempty patch advances the privacy version. Cleanup checks the current job
and enrollment authority inside each transcript transaction. The final
checkpoint only clears the same job. A failed scrub can resume on a later
patch. Compare compressed writes by their decoded contents and storage type.

Before selection, verify the activity hooks, Redis privacy windows, Firestore
read/write grants for people, generation, learning jobs, recurring profiles,
Home receipts, privacy tokens and transcripts, and read access to gate,
prompt and marker documents. Check the discarded / descending created_at
index and the transcript parts collection. Set BUCKET_PRIVATE_CLOUD_SYNC
explicitly with object get access and provide ENCRYPTION_SECRET. Match
SPEAKER_AUTO_ENROLL_ENABLED and CONVERSATION_SPEAKER_VOICE_MATCH_THRESHOLD
to Python. Confirm the account authority writer mode, the settings event
sink and object lake transcript support before rollout. The replay covers
the default writer and inline transcripts. The Go cache reader caps an
encrypted object at 64 MiB.
