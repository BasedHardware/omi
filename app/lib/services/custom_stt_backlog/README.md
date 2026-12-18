# Saved recordings to your own STT server (fork feature)

Status: in the private fork `Wurby/omi-app`, branch `saved-recordings-to-own-stt`. Not upstream.
Design and the server side: `personal-context` repo, branch `offline-sync`,
`docs/offline-app-sync-design.md`.

## What it does

With a live (WebSocket) custom STT provider selected and **Settings > Device > Send saved
recordings to my STT server** on (Auto-Sync must be on too):

1. The pendant drains its stored audio to the phone automatically, as it already does for Omi's
   transcription and on-device STT (`SyncProvider._configureRingDrain`).
2. Drained chunks are stamped phone-only (`DrainedAudioCustody.phoneOnlyAtPersist`), so they never
   go to Omi's cloud. They are `WalProcessing.phoneDrain`.
3. `CustomSttBacklogRunner` streams each recording to the provider: one WebSocket per recording,
   PCM16 frames with real silence for gaps between chunks, then `{"type":"CloseStream"}`. The URL is
   the live provider's URL and params plus `source=offline`, `recording_id`, `recorded_at`.
4. The server answers `{"type":"Done","recording_id":...}` once the audio is archived. Only then is
   the recording committed through the ledger (`persistOnDeviceConversation`), shown as a
   conversation, and taken out of the queue. No `Done` means it stays pending and is retried.
5. The audio stays on the phone under the on-device retention rules. With **Also send their
   transcripts to Omi** on, the transcript (never the audio) is posted to `from-segments` and the
   chunks enter synced retention.

The on-device runner skips `phoneDrain` audio while this route applies.

## Limits

- Runs every 30 s while the app is alive (foreground, or background while iOS keeps it running for
  the pendant) and on resume. No iOS BGProcessingTask of its own yet.
- A provider without `Done` support (any stock STT service) never confirms, so recordings stay
  pending. Only turn this on with a server that implements the offline parameters.
- Settings strings are English only.
