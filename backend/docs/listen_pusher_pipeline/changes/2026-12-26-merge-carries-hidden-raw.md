# A merge keeps raw audio that only its time says is stored twice

Playback lists a raw pack only where no file has the same time. Two connections of one recording can overlap in time
and hold different sound, so the file can cover a pack that it doesn't contain. A merge copied what was listed and
deleted the rest.

A merge now moves every such pack into the merged recording before it deletes the sources
(`utils/conversations/merge_carried_audio.py`). It never compares the sound: a second copy is better than a missing
one. The pack stays unlisted there, because the copied files cover the same time. If a move fails, the merge stops
and every source stays.

- **Packs with a frame table or a gap** are committed again under the merged recording with a manifest of their own.
  Other packs are copied inside storage.
- **Audio no reader could open before the merge** goes to `audio-outbox/{uid}/{conversation}/set-aside/`. One such
  pack makes a strict reader refuse a whole recording. Deletion, an export and the next merge find it there.
- **A merge still stops** when stored audio has no valid time, has an estimated clock without an exact copy, or has
  a time that no file covers.

`omi_conversation_merge_unlisted_audio_total` and `_seconds_total` count it: `hidden`, `proven`, `carried`, `stopped`.
