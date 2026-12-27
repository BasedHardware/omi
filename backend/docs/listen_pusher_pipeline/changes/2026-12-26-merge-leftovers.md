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
   under it. If the job records that the owner deleted its own card and the row is marked deleted with that same
   job ID, keep every copy and check daily until erasure removes the row. Otherwise a late copy can outlive erasure.
   A deleted row with a different or missing job ID still ends cleanup. A forward link still blocks cleanup.
   One marker keeps nothing: that of the owner's delete of this merge's own card, once the job says so
   (`card_deleted_by_owner` is `true`) and no other merge took the card in. An earlier version of this change kept copies
   for it too. A copy that landed after the card's erasure then stayed for good, because the marker never goes away and
   the later erasures take only `chunks/`. Such a delete can't be undone: nothing clears the flag or removes the marker,
   except the wipe of the whole account. "Undo" in the app comes before the request, and "restore" is for discarded
   recordings only. The card's own erasure takes the same sound at once, so nothing is deleted here that the owner hadn't
   already deleted.
4. It deletes only the listed versions, and never one stored before the job was admitted.

The server assigns a new UUID to each merge. Shipped clients generate their own recording IDs for listen.
A custom client that deliberately reuses the returned merge ID during copying could mix sound within that
account. Reopen the admission review if any Omi client starts sending
a server-returned merge ID to listen.

A merge copies framed audio to private storage and reserves no route for it, so those copies are removed like the others.
Only a merge that a worker stopped between #30752 and that change can have a route under its merged ID. The route keeps
its copies, and `kept_referenced` counts them daily.

A legal hold or a busy account is a wait. A failure repeats after 10 minutes, and daily after the fifth.
`omi_conversation_merge_leftover_objects_total` counts `removed`, `kept_older`, `kept_referenced`, `kept_changed` and
`failed`. `MERGE_LEFTOVER_CLEANUP_ENABLED=false` stops all deletes and keeps the jobs owed. Merges
stopped before this shipped are owed only by `scripts/merge_leftovers_owe.py --since --until --apply`, which needs an
approved window. It counts the others and never owes them.

**A merged row belongs to its job.** Listen accepts an ID the client names, and the merge endpoint returns the merged ID
before its row exists. So the row now carries `merge_target_job_id`, and a merge never writes over a row without its own
job's ID. Before retracting anything, rollback checks the recovery lease, row ownership, sync binding and revision, listen
session and deletion marker in one transaction. If another writer got there first, rollback gives the originals back,
leaves the row and its sound alone, and closes the job as `merge_target_unproven`.

The transaction marks only the row this rollback will remove with `deleted` and `merge_rollback`. It writes no owner
deletion marker. Listen rolls over and sync cannot attach to that row. A retry recognizes both flags and the same
job ID, even if listen has since created a session while rolling over. The memory deletion gate stays held through
the row delete so a concurrent erasure cannot free the ID during cleanup.

**The owner's delete of the merged card takes the originals too, as in #30689, but only with proof.** The deletion
marker, in Python and Go, now copies `merge_target_job_id` from the row it hides, so it still names the job once the row
is gone. The job then records the answer (`card_deleted_by_owner`), so a retry still has it. Without the job's ID, with a
row that isn't the marker's, or with a listen session under the merged ID, the deleted recording may be another one.
Then the originals are neither deleted nor brought back. That includes a marker from an older version, which has no job
ID: nothing else in it names the job. The owner can delete the card at any moment of a rollback, so the transaction that
gives the originals back reads the marker too. If there is one it hasn't judged, it stops, and the next sweep decides.

**Such a merge waits for a person.** Its job ends as `held` / `merge_deletion_unproven` without an expiry, and the
originals stay marked as merging: their cards keep the merging overlay and can't be deleted or merged from the list.
`omi_conversation_merge_needs_person_total{outcome="held"}` counts it, and again once a day, so the alert
`omi-merge-held-for-a-person` goes on until it is ended. `target_kept` counts a kept row whose originals are back.

A rollback no longer deletes the sound itself: a recording could take the ID between its check and the delete. It
removes the row in a transaction that checks the job's ID, and the job then owes the sound to the steps above.

## End a held merge

For the owner of SCA-9435. No IDs or conversation text in a ticket or a chat.

1. At `ro-prod`, read the job row (`conversation_finalization_jobs`, `phase` `held`), and under its merged ID the deletion
   marker, the listen session and the recording.
2. Check that the originals are safe: both rows are there with `status` `merging` and without `deleted`, and their folders
   still list sound. Read fields and listings only. Don't open text or sound.
3. Find out which recording the owner deleted. If the records don't say, the owner has to be asked, and David decides
   that.
4. With approval for the outcome, make one update to the job row: `card_deleted_by_owner` `true` (the merged recording:
   its originals are deleted too) or `false` (another one: the originals come back), `status` `leased`, `phase`
   `recovering` and `reconcile_after_at` now. The next sweep does the rest. Never edit the originals.
5. The alert ends within 6 hours of the last count. Check that the row says `rolled_back`.
