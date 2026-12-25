# Meeting pictures follow a merge

A merge used to drop or hide a conversation and leave its meeting pictures behind: a manual merge deleted the row, and
the files stayed in `BUCKET_SCREEN_FRAMES` with nothing pointing to them.

`utils/screen_frames/merge.py` now settles them for the manual merge, the sync bridge and the smart merge. When the
account shows meeting pictures in notes, they are copied to the surviving conversation, its docs are committed in one
transaction, and then the old ones are deleted; a retry finishes an interrupted move. Otherwise they are deleted. The
survivor keeps the per-conversation cap, and it stops sharing pictures when either side did not share them. Nothing is
moved or deleted under a legal hold, to a conversation its owner deleted, or across environments' buckets.

Deleting the survivor, rolling back a failed merge and undoing a v3 live re-derive also delete the pictures of the rows
they remove. Pictures that earlier merges left behind are not touched.
