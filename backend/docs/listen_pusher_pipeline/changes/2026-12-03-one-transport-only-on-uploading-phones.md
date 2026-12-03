# One transport: the upload only on a phone that uploads by itself

Reliability experiment `one_capture_transport` kept pendant audio off a connection the server only
keeps for batch as soon as the phone's safety copy took the packet, and relied on the upload. Nothing
checked that an upload would run. A phone with Auto-Sync off (or a custom transcription service)
uploads nothing by itself, so an admitted account on such a phone had no transport at all and
recorded nothing while Home showed "Listening"
([issue 27127](https://github.com/BasedHardware/omi/issues/27127)). The rule was set inactive on
2026-12-02 and the experiment's code was removed the same night
([removal note](2026-12-02-one-capture-transport-removed.md)).

This change brings the code back as it was, with the missing rule added and under a new key. Nothing
is switched on by it: the new key has no flag store rule, and admitting accounts is a separate
decision of the pipeline owners.

## The rule now

For an account with both experiment flags, the open socket carries pendant audio until
the server declares a batch-only session and grants the phone-file journal. The phone uses the
journal only with Auto-Sync on and Omi transcription. The routing decision is per frame.

| Phone and session | Primary delivery |
| --- | --- |
| Auto-Sync off or custom transcription | Socket from the first frame |
| Live, awaiting mode, or no file grant | Socket |
| Batch-only, grant active, append succeeds | Upload the journal file |
| Journal warming up, at capacity, or append refused | Socket and ordinary local safety copy |

A file-owned frame has its owner sidecar and original bytes on disk before capture skips the
socket. Complete frames can be recovered after process death, including from an unsealed file.
The writer syncs at seal and periodically while open. This protects against app termination;
sudden device power loss has the journal's existing sync interval.

A socket send does not release its safety WAL. Those copies retain their existing recording
binding and confirmation/repair policy across mode changes. Journal frames never entered that
WAL. The client does not untag an entire mixed window and re-upload its streamed prefix.

Turning Auto-Sync off takes effect for subsequent frames. Files already waiting for upload
require manual sync or re-enabling the setting. The setting also applies to an offline gap:
reconnecting the socket sends new frames; it does not itself upload the outstanding WAL.

## New key

The experiment is now `one_capture_transport_v2`, for the app and the server. TestFlight 1.0.603
contains the app half without this rule and reads only the old key, which has no rule reader left on
the server and must not be activated again. The flag store has no per-build condition, so a new key
is the only way to keep those builds on the baseline. The old key is listed under `retired:` in
`config/feature-flags.yaml`, so the registry check refuses code that reads it again. The server half is unchanged apart from the
key.

## Not covered

The rule covers a phone whose owner switched uploading off. It does not cover a phone that should be
uploading and is not (a cooldown, repeated refusals, a stalled queue): there the audio stays in the
phone's files and arrives late, as it does today for any phone file. Watch for it during the ramp:
an admitted account with batch-only recording rows that got neither connection audio nor an upload.

[Admission contract](../../listen_pusher_pipeline.mdx#mobile-standard-batch-admission-default-off).
Regression coverage is in `one_capture_transport_test.dart` (group "Auto-Sync off" and the tagging
cases beside it). Earlier notes: [initial transport change](2026-11-30-one-capture-transport.md),
[Standard grant follow-up](2026-12-01-standard-grant-session-mode.md).
