# "Audio for this recording isn't available"

One quiet line in the audio player's place on a conversation's Transcript tab. Rule:
`lib/services/playback/audio_unavailable_line.dart`. Switch: `audio_unavailable_line` in the
[`mobile-retention-tuning`](retention-tuning.md) payload, 0 (off) by default; 1 shows it, with no app
release. The words are the l10n message `recordingAudioUnavailable`.

The line says that the sound cannot be played and that the transcript is safe. It never says the
sound is lost and never promises that it comes back. Any condition that is missing, unknown or
unreadable means no line: the bar looks as it did before.

## When it shows

All of these hold:

| Claim | Evidence |
|---|---|
| The words are complete | The lines are loaded from the conversation itself, not carried over from an older copy. The server's `capture_coverage` is `mapped`. No `record_audio_partial` mark. No stretch longer than 2 minutes without words, from `started_at` to `finished_at`. |
| Nothing is still running | Status `completed`; not discarded, deleted, merged away or locked; no deferred processing, transcription wait or allowance hold; no Home step other than `ready`; no tile state other than `done`; no recording pieces. |
| It is not recent | Both the end of the recording and `created_at` are at least 24 hours ago. |
| The person saves sound to the cloud | The conversation's `private_cloud_sync_enabled` is true and the account's setting is known and on. The recording was not made or processed on the phone. |
| This phone holds nothing | No row in the phone's recording ledger, older history included, or in the listed pendant files is stamped with this conversation, overlaps its time or has only an estimated time. A row whose upload is confirmed and whose file was removed afterwards does not count. |
| The server has no sound | The playback answer (`/v1/sync/audio/{id}/urls`) succeeds, lists no file or only `unavailable` ones, and prepares nothing. With listed files the line replaces the player only after Play got that answer. |

A cached conversation never qualifies: the cache keeps neither `audio_files` nor
`private_cloud_sync_enabled`, so the line waits for the server's copy.

## What `mapped` does and does not prove

`mapped` says that the stored words trace back to received audio and that the server saw no loss
there. It does not certify that every stretch of sound became words. The 2 minute rule narrows that
gap; a shorter missing stretch, or a part that only another phone still holds, is not visible to the
app. A server field that certifies a complete transcript would replace both checks.

## What stays without a line

- Conversations built from recordings (`v3_derived`), because the server sends no `capture_coverage` on them.
- Older conversations without `capture_coverage`, and `unknown` or `incomplete` ones.
- Offline, or when the server's answer fails.
- Failures that are not an answer about the sound: no connection, a load error, a timeout.
- The Summary tab, and a conversation still being recorded.
- Accounts with tracking consent off: they never read the payload.
