# Meeting pictures follow a merge

A merge used to drop or hide a conversation and leave its meeting pictures behind: a manual merge deleted the row, and
the files stayed in `BUCKET_SCREEN_FRAMES` with nothing pointing to them.

`utils/screen_frames/merge.py` now settles them for the manual merge, the sync bridge and the smart merge. When the
account shows meeting pictures in notes, their files are copied to the surviving conversation, one transaction reads both
sides, applies the per-conversation cap and commits the docs, and then the old ones are deleted. Otherwise they are
deleted. The survivor stops sharing pictures when either side did not share them. Nothing is moved or deleted under a
legal hold, to a conversation its owner deleted, or across environments' buckets.

A failure removes the copies no doc names. A manual merge then keeps the old row and is retried. A bridge or a smart
merge keeps the old row as a hidden redirect, so it finishes, counts the failure (`omi_fallback_total`,
`to_mode=screen_frames_left_with_donor`) and leaves the pictures with that row. `pusher` may only read the bucket, so it
always ends there. `backend-integration` now gets `BUCKET_SCREEN_FRAMES` like the other hosts that bridge; notes written
there can use a meeting's pictures too.

A picture whose bytes the note already has is not stored again: a merge widens the content window, so the Mac selects
and offers the same pictures once more.

Deleting the survivor, rolling back a failed merge and undoing a v3 live re-derive also delete the pictures of the rows
they remove. Pictures that earlier merges left with a hidden conversation follow the same rule when the conversation they
point to is merged again by hand. Files no doc names are not searched for.
