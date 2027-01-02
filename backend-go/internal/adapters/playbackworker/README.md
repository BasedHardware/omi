# Audio merge worker

The dedicated `cmd/audiomerged` listener requires `AUDIO_MERGE_WORKER_ENABLED=true`.
It mounts only `POST /v2/audio-merge-jobs/run` under internal OIDC. Both the
validator and the Cloud Tasks dispatcher use `AUDIO_MERGE_HANDLER_URL` and
`SYNC_TASKS_INVOKER_SA`. Configure the existing sync project, location,
attempt limit, audio queue, Redis, Firestore, encryption and stage bindings.
The task body cannot select a destination. Keep Python authoritative until
a separate runtime and routing change. Roll back by routing to Python.

The runtime must provide a pinned FFmpeg executable with libmp3lame on PATH,
seekable `/dev/fd/1` and writable private temporary storage. The encoder
unlinks the temporary file before receiving audio. Seeking allows FFmpeg
to write delay and padding metadata for sample-aligned playback.
Neither distroless image includes it today. The probe encodes synthetic PCM
before registration. Build with cgo and `-tags libopus`. A stub build refuses startup.

The reader validates private raw-live PCM16, PCM8, FLAC and Opus WAL objects
against their plaintext SHA-256 after decryption. Python excludes AAC. The
separate `AUDIO_MERGE_AAC_ADTS_ENABLED` option accepts explicit `aac-adts`
only. Framed projections and raw packs use the custody manifest. Gapped
unframed packs require a unique matching outbox manifest unless disabled by
`RAW_LIVE_GAPPED_PACKS_ENABLED=false`. A zero-sample packet is verified but
contributes no PCM. The PCM budget is 256 MiB per timeline.

With `AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED=true` the worker also reads
published owner routes for the recording. It validates the bucket against
`BUCKET_AUDIO_CANONICAL_REGIONAL`, the owner paths, both generations, both
digests and the sample count. Above 12 routes it lists the recording's media and
manifest prefixes once each and uses a listed object only when its path,
generation and digest equal the receipt's. Any other route, or a failed listing,
reads the object. A listing never publishes a pack.
`RAW_LIVE_REGIONAL_LIST_JOIN_ENABLED=false` restores one read per object. Playback output
uses the private or derived bucket according to the regional cache cohort.

## Implicit state

File tasks share Python's Redis key. Conversation tasks use the current
owner, recording claims, source metadata and deletion windows. Artifact
identity includes the Python JSON types, datetime spelling and format salt.
The fixture in `testdata/python.json` was computed from the functions in
`backend/utils/conversations/v3/audio.py`, `utils/other/storage.py` and
`utils/other/playback_identity.py` at 3929c022fe5f with synthetic documents.
The absent case removes the claim. The pending case removes chunk timestamps.

## Crash and race table

| Interruption | Recovery | Test |
| --- | --- | --- |
| Late metadata or bytes | Replace only after queue acceptance, retaining scope and both counters | `TestReadiness` |
| Any part has no audio | Publish and stamp nothing. Python skips the part in an eager unstamped build | `TestMissingPartNeverStampsAShortFile` |
| A cached manifest misses a part | Render again and replace the audio before the manifest, each at its observed generation | `TestCachedShortManifestIsRenderedAgain`, `TestPublishReplacesOnlyAnIncompletePair` |
| Stamp failed after upload | Reuse the immutable sidecar and MP3 | `TestStampRecovery` |
| Account or source changed | Refuse publication, record terminal markers only through the write gate | `TestFileAndFailures` |
| Stale chunk identity | Reject a replaced generation | `TestPinnedSources` |
| Raw and encoded coverage intersect | Clip to disjoint sample ranges | `TestRawFragment` |
| Claim missing or pending | Preserve Python hash and render only authorized windows | `TestPythonFingerprints` |
| Missing or ambiguous outbox | Retry without inventing a continuous span | `TestManifestAmbiguity` |
| Unpublished regional reservation | Ignore until publication | `TestRegionalDiscovery` |
| Regional listing fails, truncates or disagrees with a receipt | Read each unmatched object, keeping that read's answer | `TestRegionalListingPages`, `TestRegionalListingInexactObject` |
| Generation or marker race | Withhold acknowledgement until a fenced verdict | `TestSchemaRetries` |
| FFmpeg unavailable | Fail registration when the encoder probe fails | `TestEncoder` |

`TestLockOwnership` verifies the Redis compare-delete lease. `TestVersionFence`
exercises the account marker and recording version race on the Firestore emulator.
`TestCreateOnly` verifies generation-pinned sidecars, markers and exact rollback.
