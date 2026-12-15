# Owner audio playback

`cmd/apid` registers `synchttp-audio` as an explicit full or per-route selection.
Read-only mode excludes it. There is no default selection or Python client.
The Firestore emulator selects an unavailable storage adapter, so local requests
cannot use cloud credentials. The HTTP replay test supplies its own GCS server.

## Routes and storage

Each path is relative to `/v1/sync/audio/{conversation_id}/`. The API shell
checks the Firebase or admin UID, activity and account deletion policy.
A fenced read loads that owner's conversation. Missing or deleted conversations
give 404 and locked conversations give 402. Cache hits and PCM reads use that admission
snapshot through disclosure. A later deletion does not revoke an in-flight read.

| Method and suffix | Supported behavior |
| --- | --- |
| POST `precache` | Empty conversation or completed cache warm. Inline builds finish in the request. In artifact mode every part must already be cached. |
| GET `urls` | One-hour IAM-signed GCS links. In artifact mode the combined MP3 also needs a current source fingerprint and timeline. |
| GET `{audio_file_id}` | Current ID or legacy alias. Default WAV selects cached MP3 then legacy WAV in artifact mode. Inline WAV uses a valid cache or merges. PCM always renders source chunks. Single ranges return 206 or 416. |

The source listing covers `chunks/{uid}/{conversation_id}/` in
`BUCKET_PRIVATE_CLOUD_SYNC` and optional `BUCKET_AUDIO_DERIVED`. Reads pin the
object generation. A cached range pulls only that interval. PCM is mono 16 kHz,
with owner-bound encrypted chunks opened by the shared `ENCRYPTION_SECRET`
codec. Opus containers require the existing libopus build tag. Gaps insert
silence and complete v2 spans allow overlap trimming. The adapter caps each
listing at ten pages per bucket and decoded media or a requested range at
128 MiB. It refuses incomplete selections.

The only media write is a generation-conditional inline cache publication at
`merged/{uid}/{conversation_id}/{id}.wav` with a 72-hour expiry. Each upload uses the admitted manifest and checks
the account deletion marker and destructive-operation gate immediately before
writing. After the last upload the adapter checks both authorities again,
the conversation tombstone and the playback projection in one snapshot.
If the final snapshot refuses access, the adapter rolls back only the GCS
generations that request created. It pins both the version and generation
condition. A failed rollback returns an error. Source objects and conversation
documents are never modified. Cache and `playback/` paths use the private bucket, or the derived
bucket for a fully enabled regional cache. Partial regional cohorts are refused.
Signing uses `APID_AUDIO_SIGNER_EMAIL` and ADC. No key material is stored here.

## Firestore read budget

`TestSyncAudioReadBudget` counts document reads at the Firestore RPC boundary,
excluding the shared shell's account gate and activity hooks. A cached download
or cached `urls` request reads three documents once at admission (account
marker, conversation tombstone and conversation). A cold one-file precache
uses nine reads: three at admission, two before upload and four at completion.
Each additional upload adds two reads.

Python uses a conversation lookup and two authority reads before each upload.
The Go adapter still exceeds that budget. Keep these routes out of the traffic
allowlist. Checking only after upload would allow publication while a destructive
operation already holds the gate. The four final documents can change
independently during upload, as exercised by `TestSyncAudioPublicationFence`.

## Remaining Python paths

Keep routing with the incumbent until the following are supported. Unsupported
shapes return 503 with Retry-After. The adapter never acknowledges queued work.

* In `AUDIO_MERGE_DISPATCH_MODE=cloud_tasks`, cold parts reach
  `utils/sync/playback.py` through `precache_audio_files`,
  `_get_audio_urls_via_artifacts` or `_get_artifact_download_payload`. Cold or stale
  combined audio reaches `_conversation_audio_urls_entry`. The task receiver is
  `POST /v2/audio-merge-jobs/run` in `routers/sync.py`. Schema 1 builds a part
  with `build_playback_artifact`. Schema 2 uses `_run_conversation_merge_job`,
  `playback_build.ensure_conversation_artifact` and
  `build_conversation_playback_artifact`. Dispatch, retries, MP3 encoding,
  timeline publication and legacy short fingerprints remain outside this unit.
* Recording aliases and pieces need `utils/conversations/v3/audio.py` functions
  `resolve`, `playback_snapshot` and `build_artifact`. They enforce live membership
  and deleted windows. Raw pack fragments, framed receipts, lazy metadata repair
  in `playback_metadata.refresh_on_open` and partially resolved manifests also
  need a resolver. Never sign a covering recording as a substitute.
* Python can warm extra cold parts in background. Inline Go completes each part
  synchronously and stops on failure. No background work survives cancellation.

## Verification

`TestOwnerBoundConcatenatedAudio`, `TestMergeSelector`, `TestSpanTrimGapAndBound`,
`TestStorageRejectsMismatchedRanges` and `TestExpiredWAVIsNotSigned` exercise
the adapter. `TestSyncAudioMatchesPython` replays the real FastAPI responses
recorded by `cmd/apid/testdata/syncaudio/record.py` using synthetic boundaries.
`TestSyncAudioPublicationFence` verifies rollback when an authority changes
during upload. `TestSyncAudioFencesAndUnsupportedRequests` exercises the account gate and
conversation changes against the Firestore emulator.
