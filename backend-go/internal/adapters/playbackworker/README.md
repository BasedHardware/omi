# Audio merge worker

This package has no default mount. A dedicated binary can pass an explicit
`Config` to `New`, pass the worker to `synchttp.AudioMergeUnit`, and mount that unit with `apix.NewInternalOIDC`
bound to the audio merge audience and invoker. Use the existing Cloud Tasks
dispatcher with that same destination, queue attempts, stage-prefixed Redis
and regional playback bucket. Supply the owner's cutover policy and
`pushdowner.Store.CheckWrite` with typed deletion and destructive errors.
The route replaces the sync stub on this listener. It handles no public traffic.

The runtime must provide a pinned FFmpeg executable with libmp3lame on PATH,
seekable `/dev/fd/1` and writable private temporary storage. The encoder
unlinks the temporary file before receiving audio. Seeking allows FFmpeg
to write delay and padding metadata for sample-aligned playback.
Neither distroless image includes it today. The probe encodes synthetic PCM
before registration. No Go dependency, cgo setting or image changes here.
`Chunks` takes a private-cloud codec, an Opus decoder factory and owner routing.
It supports PCM, encrypted and length-prefixed Opus chunks and unframed
16 kHz mono PCM raw packs. Keep framed, gapped, compressed raw packs and
regional raw receipts on Python pending a custody reader. A refused layout
returns retry. The PCM budget is 256 MiB per timeline.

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
| Stamp failed after upload | Reuse the immutable sidecar and MP3 | `TestStampRecovery` |
| Account or source changed | Refuse publication, record terminal markers only through the write gate | `TestFileAndFailures` |
| Stale chunk identity | Reject a replaced generation | `TestPinnedSources` |
| Raw and encoded coverage intersect | Clip to disjoint sample ranges | `TestRawFragment` |
| Claim missing or pending | Preserve Python hash and render only authorized windows | `TestPythonFingerprints` |
| FFmpeg unavailable | Fail registration when the encoder probe fails | `TestEncoder` |

`TestLockOwnership` verifies the Redis compare-delete lease. `TestVersionFence`
exercises the account marker and recording version race on the Firestore emulator.
`TestCreateOnly` verifies generation-pinned sidecars, markers and exact rollback.
