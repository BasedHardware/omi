# Meeting pictures follow a merge

A merge used to drop or hide a conversation and leave its meeting pictures behind: a manual merge deleted the row, and
the files stayed in `BUCKET_SCREEN_FRAMES` with nothing pointing to them.

`utils/screen_frames/merge.py` now settles them for the manual merge, the sync bridge and the smart merge. When the
account shows meeting pictures in notes, their files are copied to the surviving conversation, one transaction reads both
sides, applies the per-conversation cap and commits the docs, and then the old ones are deleted. Otherwise they are
deleted. The survivor stops sharing pictures when either side did not share them. Nothing is moved or deleted under a
legal hold, to a conversation its owner deleted, or across environments' buckets.

Every attempt copies to file names of its own and writes a `screen_frame_cleanup` record before it copies. The commit
that names a copy removes the record, so no worker can delete a file another one needs, and a copy nobody committed is
always on record. A source goes only after its copy is seen in the bucket.

A file storage refuses to delete never stops a merge or its undo: it is recorded, the conversation goes on, and the
existing drain on the screenshots route retries it and counts every failure (`omi_fallback_total`,
`to_mode=screen_frame_cleanup_pending`). The drain leaves files of an account under a legal hold.

When the copy itself fails, a manual merge keeps the old row and is retried. A bridge or a smart merge keeps the old row as a hidden redirect, so it finishes, counts the failure (`omi_fallback_total`,
`to_mode=screen_frames_left_with_donor`) and leaves the pictures with that row. `pusher` may only read the bucket, so it
always ends there. `backend-integration` now gets `BUCKET_SCREEN_FRAMES` like the other hosts that bridge; notes written
there can use a meeting's pictures too.

A picture whose bytes the note already has is not stored again: a merge widens the content window, so the Mac selects
and offers the same pictures once more.

Deleting the survivor, rolling back a failed merge and undoing a v3 live re-derive also delete the pictures of the rows
they remove. Pictures that earlier merges left with a hidden conversation follow the same rule when the conversation they
point to is merged again by hand. Files no doc names are not searched for.
