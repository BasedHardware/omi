# Accept audio the server never received from a phone whose id changed (SCA-9435)

A phone's device id can change on an app re-sign or OS update. Files of its older recordings were then refused with
409 `owner_context_mismatch` on every retry, even when the server had nothing for that time.

**Now such a file is accepted as a conversation of its own at its recorded time,** exactly like a file sent without a
recording. The original recording is never changed. It is transcribed once, and the phone drops its copy only after
the usual job finishes. Every other upload keeps today's 409, and the phone keeps its copy.

## When a refused upload is accepted

`utils/sync/missing_audio.py` decides. All of these must hold for every file in the upload:

- **Only the phone id differs:** same account, source and platform. The recording is a closed Python live recording
  that ended at least 6 hours ago and isn't deleted or merged.
- **Cloud sync** is on for the account, and the recording says it was on then. An account that never set the choice
  passes whatever the recording says, because an old writer could store a wrong "off".
- **The audio lies outside the recording's own times.** Audio inside them would be written into its transcript.
- **No other recording** of the account touches the time, in any state and under any session id.
- **No deleted recording** may have held it. A deletion keeps no end time, so one that began in the day before the
  audio ended refuses it.
- **Nothing is stored** for the time under `raw-live/` or `chunks/`, under any recording, including one whose row is
  gone. An object that doesn't state its time counts as held.

Partly held uploads are refused. So is anything that can't be checked. A retry whose first answer was lost reaches the
receipt of the first attempt.

## Deletion

The checks run at upload. The original's deletion is then checked again inside the transaction that writes:

- **Python** checks `capture_source_conversation_id` when it commits the job, before each provider call and when it
  publishes.
- **Go** gets the original as the audio's `conversation_id`. Go already gives audio outside the recording it names a
  conversation of its own, and none if that recording was deleted, also after a merge. The same check runs in the
  transaction that creates the conversation (`session_named_outside_test.go`).

After publication the audio is an ordinary conversation, which its owner sees and can delete.

## Rollout

`MISSING_AUDIO_ACCEPT_PERCENT` is on in code and 5 on every production sync service. Go needs no change, only a workerd
that includes `outsideNative` (on `main` since 2026-12-22). At most 150 audio
hours a day are accepted service-wide, about $12.

**Don't deploy while playback saving is off** (`GO_BATCH_SAVE_SESSION_AUDIO=off` on workerd, SCA-10741). The phone drops
its copy when the job finishes, and the staged copy is deleted after 14 days.

Watch `omi_sync_missing_audio_total{result}` and `omi_sync_missing_audio_seconds_total`. Set the percent to 0 to stop. Audio
already accepted stays.
