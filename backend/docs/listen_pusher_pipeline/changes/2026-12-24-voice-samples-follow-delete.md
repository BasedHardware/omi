# Voice samples follow their conversation's delete

When a person deletes a conversation, the voice samples cut from it now go too: the audio file, the words and the
voiceprint (`delete_voice_samples_taught_from` in `utils/speech_profile_deletion.py`, called by the shared delete step
in `utils/conversations/merge_conversations.py`). The files go first, so a failed delete can be retried while the person
still names them. A sample still being cut is dropped by the deletion marker read in the publishing transaction. A merge
keeps the samples. Deleting the merged row later also reaches what earlier merges absorbed: the row stores the sources'
own sources in `merge_metadata.earlier_source_ids` and what automatic merges had joined into them in
`merge_metadata.joined_source_ids` (at most 500). The second list is separate because only the first one decides what
apps may read.

The deletion marker must say it, in `erases_voice_samples`:

| Value | Written by | Voice samples |
| --- | --- | --- |
| `True` | A cascade delete that a person started | Go with the conversation |
| `False` | Any other delete that runs in Python, such as the developer API | Stay, until a person's delete of the same conversation |
| absent | A merge, Go, or a marker from before this change | Stay |

A person started it if the app is one in which only a tap deletes a conversation (iOS, Android, macOS, web), or if the
request says so with `X-Delete-Intent: person` (`delete_was_tapped` in `utils/client_device.py`). An app that also
deletes by itself, such as Windows, must send this header, and only for a tap. Later steps only read the field: the
runner adds nothing, a retry never turns `True` back, and an unreadable marker stops the delete before any sample is
touched.

If the row is already gone, the marker decides:

- It says `False`: a person's delete is accepted again and the erasure runner does it (the request itself does it where
  accepting is off). The conversations that had been
  joined to this one are no longer known then, so only the samples cut from this one go.
- It says anything else: the answer is `already_deleted`, as before.
- There is none: a merge by hand removes its sources without a marker. If a sample still names the conversation, the new
  marker leaves the field out, because the words and the voices live on in the merged conversation. The same goes for a
  source whose row a finished merge has not removed yet (`transcript_corrections_moved_to`).

An upload that arrives for a conversation that a person had deleted loses its samples too, before its row goes.

Under a legal hold the samples leave the person's visible fields when the delete is accepted, so nothing shows, plays or
matches them, and the account export leaves them out. The person's row keeps them whole in `held_voice_samples` and no
file is touched. The erasure after the hold takes both. The erasure runner hides them again at every check of the
hold (`hide` in `run_erasure_job`), so it covers a hold that is newer than the delete. A sample whose file only storage
holds is hidden and kept too, the delete goes on, and the log says `event=voice_sample_delete outcome=held`.
`GET /v3/speech-profile/expand` lists the samples that the person's row names instead of the folder.

Every delete of a person's sample file now retries a storage outage for about 30 seconds. If it still fails, it logs
`event=voice_sample_delete outcome=failed` and raises an error, both without the path. There is no flag or migration.
