# Voice samples follow their conversation's delete

Deleting a conversation now removes the voice samples cut from it: the audio file, the words and the voiceprint
(`delete_voice_samples_taught_from` in `utils/speech_profile_deletion.py`, called by the shared delete step in
`utils/conversations/merge_conversations.py`). The files go first, so a failed delete can be retried while the person
still names them. A sample still being cut is dropped by the deletion marker read in the publishing transaction. A
merge keeps the samples, and the merged row stores `merge_metadata.ancestor_conversation_ids` (at most 500) so that
deleting it later also reaches conversations absorbed by earlier merges.

Under a legal hold the samples leave the person's visible fields when the delete is accepted, so nothing shows, plays or
matches them, and the account export leaves them out. The person's row keeps them whole in `held_voice_samples` and no
file is touched. The erasure after the hold takes both. If the hold is newer than the accepted delete, the erasure
runner hides them (`hide` in `run_erasure_job`). A sample file that only storage holds is hidden too, and its delete
stays owed. `GET /v3/speech-profile/expand` lists the samples that the person's row names instead of the folder.

Every delete of a person's sample file now retries a storage outage for about 30 seconds. If it still fails, it logs
`event=voice_sample_delete outcome=failed` and raises an error, both without the path. There is no flag or migration.
