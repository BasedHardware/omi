# A delete erases its audio again an hour and a day later (2026-12-23)

Update — [source listings](2026-12-27-source-listings.md) supersedes the retry and final-pass rules below. Undecided sources stay owed separately and later passes continue for pending ids.

An upload or a merge copy that was allowed before a delete can land after the delete erased its prefix. No
check on the writer closes that gap, so the delete does. In the commit that authorizes the first erase it
writes one row to `session_audio_purge_jobs` with every conversation it erases, merged sources first and the
deleted conversation last:

- Every deleted conversation, v3 cards included: `record_deletion`, next to the tombstone. A deleted merge
  source adds no row, because it is on its survivor's list.
- v3 also: `claim_audio_purge`, when a recording loses its last card. This row replaces the ones of the
  recording's deleted cards when it is first written and covers them just before the recording, so a v3 delete ends
  with one row. A card with merged sources keeps its own row, and so do cards past the newest 20.
- A manual merge: `delete_document`, in the commit that removes a source or leaves it as a redirect, and in the one
  that removes the target of a merge that was rolled back. It writes the row a delete of the same conversation
  would. A cleanup that is tried again after that commit does not start the runs again.

A listed source whose pointers break off (no row and no mark, no pointer, a dead end or a loop) is not on the row until
`database/merged_sources.py` has decided what becomes of it. In the same commit a delete adds its id to
`unresolved_source_ids` on its own deletion mark and never clears it. A manual merge adds it to the same field of the
merged conversation, in the commit that moves the words. If the merge is undone, only the first list names the source.
Merges done before this change keep the lists they have.

The source goes with the conversation that lists it, unless a conversation that lives on lists it too. One transaction
reads the lists, writes the source's deletion mark and owes its later erasures, an hour and a day after that decision.
While a merge of the source is queued or running, or a list cannot be read, nothing is decided and the delete is
repeated: the app's cascade delete is accepted, and other routes answer 503. A held merge can resume and keeps its sources claimed. Cleanup waits until it completes or rolls back. A legal hold keeps the source. A later erasure passes over the source once a living conversation lists it.
`omi_sync_merged_sources_total{outcome,reason}` counts the answers.

A card's row is never skipped. A manual merge can store audio under a v3 card, and a save can follow a redirect
to one, so the delete cannot tell that its prefix is empty.

All write it only where purge tasks are dispatched, as the batch purge does. The row runs 1 hour and 24 hours
after it was written. Its age decides which runs are left, not how often it ran, so a task delivered twice
cannot use up the last one. A repeated delete, or a recording's purge that is tried again, keeps the original times
and can only add conversations to the row. An added one gets the runs that are left. The repeat may find the deleted
rows gone, and starting the times again would let repeated tries put the runs off for ever.

The first erase of a v3 recording also takes the sources first and the recording last, because a copy needs its
source.

The conversation purge dispatcher sends due rows to the existing
`/v1/conversations/deletion-batch-purges/run` route as `kind=session_audio`, after the other kinds and at most
120 a pass: twice the busiest hour measured (1,641 deletes, two runs each, 55 a minute). Each run
([`session_audio_purge_jobs.py`](../../../database/session_audio_purge_jobs.py)) reads the owner of each
conversation again, then erases under the account gate:

| Conversation when it runs | Result |
| --- | --- |
| No row, or a tombstone on a row that is not a redirect | Erase `chunks/{uid}/{conversation}/` |
| A redirect marked `v3_audio_erased` that leads to no live conversation | The same |
| A card, unplaced speech, a backfill or another recording's custody on the row | Keep |
| A row without a tombstone, or any other redirect left by a merge | Keep |

| Run | Result |
| --- | --- |
| Legal hold | Erase nothing; try again hourly |
| Another erasure holds the account gate | Retry in 30 seconds |
| Account wipe running, or any error | Fail; the queue and the dispatcher retry |

It erases audio chunks only. Memories, tasks, the row and original recordings belong to the delete path.
`conversation_erasure_jobs` still belongs to accepted deletes and always runs their whole cascade.

**Saves.** A playable-audio save of a Go Batch session writes the same kind of row for its target before its
first upload, under an id only that save knows. It removes the row after its last upload if the target is
still the same live conversation. An account wipe needs it, because no delete of the target owes anything then. A
save starts no new piece after about 45 seconds once one is settled for good, but a single write has no such limit.

**Merged recordings.** When a v3 recording's last card is deleted, its purge also erases the saved chunks of
each Go recording merged into it. A session's audio is saved under the conversation that was live at the time, so
this includes a recording Go never published to if a Go recording had merged into it (its own `sync_merged_from`
still names that one). Go Batch is not asked to close such a recording. Other merged recordings are left alone.

The claim transaction follows each source's redirects. It lists (`v3_audio_purge_go_source_ids`) and marks
(`v3_audio_erased`) only those that end at this recording and have no claims, backfill or record-WAL custody of
their own. A retry proves the list again. A source that is live or leads to another live conversation is left
alone, and Go Batch is not told to close it. Retained record-WAL donors get the same mark.

The first commit lists every source. One commit writes to at most 100 of them, which keeps it under 500 writes;
more commits mark the rest, each proving all of them again, and nothing is erased until every one is marked. A
claim that stops in between leaves the purge pending and starts over. The number of sources has no limit of its
own, only the recording's 1 MiB document, which already holds their ids in `sync_merged_from`. A list that did not
fit would fail the claim, erase nothing and leave the purge pending.

**Only the session's own conversation proves a deletion.** A tombstone further along a merge chain
answers `redirect_unresolved`, and workerd asks again.

**Mixed versions.** An older dispatcher does not read the collection and an older consumer drops the
unknown kind without touching anything, so a row waits for the newer one. A delete by older code writes no
row. Account deletion leaves the rows (an owner id and conversation ids) for the runner, because a write can
land after the wipe. The retention registry and the Go deletion inventory (`retained`) record this.

**Accepted risk.** A write that lands after the 24-hour run stays until the account is deleted. How often a
write takes that long has not been measured.

**Metrics.** `omi_go_session_audio_purge_passes_total{result=clear|incomplete|overdue|error}` counts dispatcher
passes. `incomplete` tracks shared review progress outside the alert. `overdue` means a row got no answer within an hour of its due time.
`omi_go_batch_session_audio_tasks_total{outcome="overdue"}` covers sessions left without saved audio
for a day for any owed reason. Both have an alert in `go-batch.json`.
