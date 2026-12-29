# Speaker routes

Mounted exposes ignored voice restoration, voice matches, voice preferences
and the recording speaker picker. See the [restore replay](../../adapters/speakerstore/README.md#owner-writes-and-sample-access)
and [voice matches and settings replay](../../adapters/speakerstailstore/README.md#owner-voice-history-and-preferences).
TestDarkManifest checks the draft declaration. TestInvalidInputs,
TestLegacyIDs and TestClipBounds exercise request validation.

## Recording picker

Run the [Python recorder](../speakers/README.md#python-replay) with
`unit=speakers-picker`. The history cases supply a local flag snapshot.
Python evaluates the rule and reads the user's account and device records.
Use the same synthetic owner in Go because encrypted transcripts are bound
to that owner. Start the Firestore emulator and set FIRESTORE_EMULATOR_HOST.

```bash
./scripts/with-postgres.sh ./scripts/with-redis.sh go test -count=1 -v ./cmd/apidreplay -run TestSpeakerPicker
```

| Case | Go Firestore reads | Python Firestore reads |
| --- | ---: | ---: |
| Missing conversation | 5 | 6 |
| One conversation | 6 | 8 |
| Eight conversations | 21 | 40 |
| Multipart transcript | 7 | 9 |
| Over the member limit | 71 | 76 |

Counts include admission and use a local flag snapshot. Check MEMORY-READS
for the ceiling on each case. The handler uses no SQL. Replay compares the
activity writes in Firestore and Redis. The reader uses one owner snapshot
and reuses the documents returned by the scope and origin queries. Coverage
describes lineage before the history gate. Only visible members contribute
to the recording offsets. A repeat changes the displayed text while keeping
the line's original ID and timestamps.

No deployment selection changes. Before selecting this GET, check the
speakerstail full-mode wiring and activity hooks, Redis, ENCRYPTION_SECRET,
MARKETPLACE_APP_REVIEWERS and the OMI_FLAGS_FIRESTORE_PROJECT and
OMI_FLAGS_FIRESTORE_DATABASE settings. Match RECORDING_SPEAKER_RENAME_ENABLED
and CONVERSATIONS_V3_SYNC_REPEAT_DEDUPE to Python. Verify read grants on
users, conversations, transcript parts, photo and correction collections,
recurring voices, client devices, deletion markers and flag documents.
Check the array index on recording_speaker_scopes and single-field indexes
on external_data.recording_origin_id and external_data.recording_session_id.
The shared decoder assumes BUCKET_OBJECT_LAKE is unset. The picker declares
person_id, level and suggest for each voice candidate.

Prompt list, playback and answers still require the evidence and audio
services. Recording edits and speaker rejections require the assignment
transaction's learning and retraction effects.
