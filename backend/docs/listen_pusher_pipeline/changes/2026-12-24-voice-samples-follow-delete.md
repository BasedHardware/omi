# Voice samples follow their conversation's delete

Deleting a conversation now removes the voice samples cut from it: the audio file, the words and the voiceprint
(`delete_voice_samples_taught_from` in `utils/speech_profile_deletion.py`, called by the shared delete step in
`utils/conversations/merge_conversations.py`). The files go first, so a failed delete can be retried while the person
still names them. A sample still being cut is dropped by the deletion marker read in the publishing transaction. A
merge keeps the samples, and the merged row stores `merge_metadata.ancestor_conversation_ids` (at most 500) so that
deleting it later also reaches conversations absorbed by earlier merges.

Every delete of a person's sample file now retries a storage outage for about 30 seconds. If it still fails, it logs
`event=voice_sample_delete outcome=failed` and raises an error, both without the path. There is no flag or migration.
