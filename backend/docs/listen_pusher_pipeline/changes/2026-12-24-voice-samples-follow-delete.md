# Voice samples follow their conversation's delete

When a person deletes a conversation, the voice samples cut from it now go too: the audio file, the words and the
voiceprint (`delete_voice_samples_taught_from` in `utils/speech_profile_deletion.py`, called by the shared delete step
in `utils/conversations/merge_conversations.py`). The files go first, so a failed delete can be retried while the person
still names them. A sample still being cut is dropped by the deletion marker read in the publishing transaction. A merge
keeps the samples, and the merged row stores `merge_metadata.ancestor_conversation_ids` (at most 500) so that deleting
it later also reaches conversations absorbed by earlier merges.

The deletion marker must say it: `erases_voice_samples: True`. The delete route writes it for a cascade delete sent by
an app in which only a tap deletes a conversation (`delete_was_tapped` in `utils/client_device.py`: iOS, Android, macOS,
web). Every other delete, also from Windows and the developer API, leaves the field out and the samples stay. Later
steps only read the field: the runner adds nothing, a retry never removes it, and an unreadable marker stops the delete
before any sample is touched.

Under a legal hold the samples leave the person's visible fields when the delete is accepted, so nothing shows, plays or
matches them, and the account export leaves them out. The person's row keeps them whole in `held_voice_samples` and no
file is touched. The erasure after the hold takes both. The erasure runner hides them again at every check of the
hold (`hide` in `run_erasure_job`), so it covers a hold that is newer than the delete. A sample whose file only storage
holds is hidden and kept too, the delete goes on, and the log says `event=voice_sample_delete outcome=held`.
`GET /v3/speech-profile/expand` lists the samples that the person's row names instead of the folder.

Every delete of a person's sample file now retries a storage outage for about 30 seconds. If it still fails, it logs
`event=voice_sample_delete outcome=failed` and raises an error, both without the path. There is no flag or migration.
