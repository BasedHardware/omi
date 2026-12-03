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

Each session has one transport, chosen by what already carries its audio:

| Session and phone | Transport |
| --- | --- |
| The server recognises the session live | the connection |
| The server only keeps the audio for batch, and the phone uploads by itself | the upload |
| The server only keeps the audio for batch, and the phone does not upload by itself | the connection |

The third row is the change. The app half of the experiment acts only while
`SharedPreferencesUtil.uploadsHeldAudioUnasked` is true (Auto-Sync on and Omi's transcription), the
same switch the upload queue reads (`SyncProvider`, `autoUploadEnabled`). With it false the phone
behaves exactly as with the experiment off: no hold for the connection's first answer, every packet
sent on the connection, safety copies tagged with the server's recording row. It is read per packet,
so turning Auto-Sync off or on takes effect with the next packet. A conversation window in which some
audio was kept off the connection before the setting changed still closes with untagged safety
copies, as any window with a mode change does.

Accepted limit: audio kept off the connection just before the owner turns Auto-Sync off, and not
uploaded yet, stays in the phone's safety copies and is uploaded by a manual sync or when Auto-Sync
is turned on again. Normally that is the last file or two, more on a phone with a waiting queue. It
is what the setting means for any audio the phone holds, and uploading it regardless would mean
overriding the setting.

Auto-Sync itself is unchanged: it still decides only whether audio the phone holds is uploaded
without being asked. A phone with it off never had a second copy in flight, so there was nothing for
the experiment to remove there.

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
