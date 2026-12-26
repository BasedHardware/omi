# A merge keeps raw audio that only its time says is stored twice

Playback lists a raw pack only where no file has the same time. Two connections of one recording can overlap in time
and hold different sound, so the file can cover a pack that it doesn't contain. A merge copied what was listed and
deleted the rest.

A merge now copies every such pack into the merged recording before it deletes the sources
(`utils/conversations/merge_carried_audio.py`). It never compares the sound: a second copy is better than a missing
one. If a copy fails, the merge stops and every source stays.

- **Where it goes:** `audio-outbox/{uid}/{conversation}/set-aside/`, under its old name, with its manifest. The copy is
  exact and made inside storage. Audio no reader could open before the merge goes there too.
- **Why not in `raw-live/`:** the copied files already cover its time, so no reader needs it there. A strict reader
  refuses a whole recording over one pack it can't open, or two manifests in one folder.
- **Who finds it:** deletion, an export and the next merge. Playback, transcription and repair never read it, so the
  sound is kept but not played. The manifest still names the recording and the version it was written for.
- **A merge still stops** when stored audio has no valid time, has an estimated clock without an exact copy, or has
  a time that no file covers.

`omi_conversation_merge_unlisted_audio_total` and `_seconds_total` count it: `hidden`, `proven`, `carried`, `stopped`.
