# Meeting pictures follow a merge

A merge used to drop or hide a conversation and leave its meeting pictures behind: a manual merge deleted the row, and
the files stayed in `BUCKET_SCREEN_FRAMES` with nothing pointing to them.

`utils/screen_frames/merge.py` now settles them for the manual merge, the sync bridge and the smart merge. One rule
holds: a picture leaves its source only when it is at a living conversation, or when the owner's deletion record
exists. In every other case the source stays and the merge tries again.

The files are copied to the living conversation, one transaction reads both sides and commits the docs, and then the
old ones are deleted. A merge deletes no picture for the per-conversation cap. The survivor keeps all of its own, the
newest of the source's fill the places that are free. An automatic merge keeps the old row hidden, so the rest stay
with it, doc and files, as before this change. A merge by hand deletes the old row, so the rest move to the merged
conversation as well, marked `not_shown`, and so does one an earlier automatic merge had left with its hidden row. No
reader shows those (`own_frames`, and the Go screenshot adapter), they take no place under the cap, and deleting the
conversation or all its pictures deletes them. Either way the decision is final: no retry and no later merge puts one
where the owner has since deleted another. If the survivor is itself merged away meanwhile, the move is repeated where
its words went: a redirect, a manual merge's receipt, or its job once the row is gone. A picture that reaches the
source meanwhile is moved too, and a source with a merge receipt takes no new ones. The deletion record a merge writes
for an earlier donor now carries `merged_into`, so it is not taken for the owner's.

Pictures in notes switched off only hides them, so they move as well. The survivor stops sharing pictures when either
side did not share them. Nothing is moved or deleted under a legal hold. Another environment's pictures are never
copied: they stay with a hidden row, and a merge by hand records their files for clean-up before the row goes.

Every attempt copies to file names of its own and writes a `screen_frame_cleanup` record before it copies. The commit
that names a copy removes the record, so no worker can delete a file another one needs, and a copy nobody committed is
always on record. A source goes only after its copy is seen in the bucket.

A file storage refuses to delete never stops a merge or its undo: it is recorded, the conversation goes on, and the
existing drain on the screenshots route retries it and counts every failure (`omi_fallback_total`,
`to_mode=screen_frame_cleanup_pending`). The drain leaves files of an account under a legal hold.

When the copy itself fails, a manual merge keeps the old row and is retried. A bridge or a smart merge keeps the old
row as a hidden redirect. A short block (a busy account gate, a storage outage) leaves that row owed, as for its other
cleanup: the smart merge's job tries again by itself, a sync bridge with the next upload to that conversation.
Anything else (a legal hold, no right to write the bucket) is counted (`omi_fallback_total`,
`to_mode=screen_frames_left_with_donor`) and leaves the pictures with that row. `pusher` may only read the bucket, so
it always ends there. `backend-integration` now gets `BUCKET_SCREEN_FRAMES` like the other hosts that bridge; notes
written there can use a meeting's pictures too.

A picture whose bytes the note already has is not stored again: a merge widens the content window, so the Mac selects
and offers the same pictures once more. Such a repeat keeps the stored copy from being the oldest one the upload's cap
drops. In a merge the source's copy of a picture the survivor has is treated like one that does not fit.

Deleting the survivor, rolling back a failed merge and undoing a v3 live re-derive also delete the pictures of the
rows they remove. Pictures that earlier merges left with a hidden conversation follow the same rule when the
conversation they point to is merged again by hand. Files no doc names are not searched for.
