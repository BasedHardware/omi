# Remove Review history for items deleted by their owner

The Python backend writes a notice before deleting a memory, task or person. This includes
tasks and memories removed by [conversation erasure](../conversation-lifecycle.md#accepted-conversation-erasure).
Merge compensation, suggestion rejection and retained items keep their history. There is no backfill.

One pending notice per owner in `review_erasure_jobs` gathers target hashes, up to
1,000 per write. Item jobs use `review_due_at`, separate from conversation jobs with `due_at`. The worker
atomically freezes the pending set before starting a scan. It allows the foreground
delete the same 30 minutes as conversation erasure, measured from the pending write.
This reduces the risk of scanning an empty journal before the delete commits. A deletion
that arrives after the freeze starts a new scan with a fresh retry budget. An oversized
write goes into a separate notice. Up to 8,000 targets enter each active scan to leave room for cursor
updates. Remaining targets stay pending. A failed checkpoint for one owner does not stop
other owners. The worker verifies the hold and the target's absence or tombstone
in the transaction that removes the history. It removes a compound undo
entry as a unit without writing to neighboring items. It also clears the text of related
questions and answers while preserving terminal receipts. Holds block erasure without
consuming the retry limit.

A tick reads up to 20 due notices and one additional document per freeze. A pass takes
up to 1,000 rows per notice in pages of 100. The dispatcher stops starting
work after 20 seconds. The next pass resumes by collection and document key, even if the
previous row was deleted. Review writers use the server request timestamp. A final indexed
read of each collection catches new rows behind the cursor, ordered by timestamp and key.
The query starts five minutes before the first read. Its cursor only moves past writes
older than five minutes, beyond the 270-second Firestore transaction limit. Newer writes
defer completion without consuming a retry.
The last three reads and job removal share a transaction.
A failed read does not clear the obligation. After five failed
passes the notice stays blocked with the earliest unfinished position for investigation.

Monitor `omi_review_item_erasure_total` by outcome. A missing task lookup or failed notice
write must not block the owner's delete and can leave an untracked gap. The
[log metric](../../../deploy/monitoring/review-item-erasure.metric.json) and
[alert](../../../deploy/monitoring/review-item-erasure.alert.json) cover those gaps and blocked
jobs. A failure to save even the retry state emits a critical event. Bind notification
channels before applying them. Never release a hold or replay old deletions as part
of this rollout.

See the [Firestore tests](../../../tests/integration/test_review_item_erasure_emulator.py)
and [interrupted delete tests](../../../tests/unit/test_interrupted_delete.py).
