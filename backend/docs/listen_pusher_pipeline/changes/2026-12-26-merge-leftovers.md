# Copies of a merge that stopped are removed

A merge copies its sources' sound before it saves the merged recording. If it stops in between, the originals come
back, and the copies used to stay under an ID that never became a recording. Deletion and a data export start from a
recording, so neither found them.

Now the rolled-back job stays owed (`leftovers_owed`, no `expires_at`), and the finalization sweep removes them
(`utils/conversations/merge_leftovers.py`):

1. It starts 30 minutes after the rollback. A stopped worker's task ends after 25.
2. It lists the exact versions under the merged ID in `chunks/`, `raw-live/` and `audio-outbox/`, and in the playback
   folders `audio/`, `merged/` and `playback/`.
3. Then it checks what names that ID: a recording, a listen session, a deletion marker, an original's forward link or a
   regional route. Any of them keeps every copy. Listen saves its session or its row before it stores sound, so sound
   that was in the list always has one of them. Only a recording ends the job, because export and deletion find sound
   under it. Anything else is asked again the next day.
4. It deletes only the listed versions, and never one stored before the job was admitted.

A legal hold or a busy account is a wait. A failure repeats after 10 minutes, and daily after the fifth.
`omi_conversation_merge_leftover_objects_total` counts `removed`, `kept_older`, `kept_referenced`, `kept_changed` and
`failed`. `MERGE_LEFTOVER_CLEANUP_ENABLED=false` stops all deletes and keeps the jobs owed. Merges
stopped before this shipped are owed only by `scripts/merge_leftovers_owe.py --since --until --apply`, which needs an
approved window. It counts the others and never owes them.

**A merged row belongs to its job.** Listen accepts an ID the client names, and the merge endpoint returns the merged ID
before its row exists. So the row now carries `merge_target_job_id`, and a merge never writes over a row without its own
job's ID. A rollback removes only such a row, and only if no listen session names it. Otherwise it gives the originals
back, leaves the row and its sound alone, and closes the job as `merge_target_unproven`.

**The owner's delete of the merged card takes the originals too, as in #30689, but only with proof.** The deletion
marker, in Python and Go, now copies `merge_target_job_id` from the row it hides, so it still names the job once the row
is gone. A marker from an older version has no job ID, but it says `has_merged_sources`, which a recording that listen
started doesn't. Either one counts. With neither, with a row that isn't the marker's, or with a listen session under the
merged ID, the deleted recording may be another one. Then the originals are neither deleted nor brought back.

**Such a merge waits for a person.** Its job ends as `held` / `merge_deletion_unproven` without an expiry, and the
originals stay marked as merging: their cards keep the merging overlay and can't be deleted or merged from the list.
`omi_conversation_merge_needs_person_total{outcome="held"}` counts it, and again once a day, so the alert
`omi-merge-held-for-a-person` goes on until it is ended. `target_kept` counts a kept row whose originals are back.

A rollback no longer deletes the sound itself: a recording could take the ID between its check and the delete. It
removes the row in a transaction that checks the job's ID, and the job then owes the sound to the steps above.
