# Meeting pictures (screen frames)

A picture is a doc under `users/{uid}/conversations/{cid}/screen_frames` plus two files in `BUCKET_SCREEN_FRAMES`.
Only the doc names the files, so whatever removes a conversation must remove its pictures first.

- **Arriving:** `pipeline.py` judges each candidate (`canonicalize.py`, `judge.py`, `policy.py`, `palette.py`),
  `approval.py` mints the approval and `writer.py` stores it. `availability.py` says whether this host can.
- **Kept:** `enforcement.py` owns the cap, roles and the owner's moves. `store.py` removes doc, files and cached URLs
  together. `environment.py` tells this environment's pictures from another's in the shared Firestore.
- **Merged away:** `merge.py` moves pictures to the living conversation that now holds the words, never under a legal
  hold, also when pictures in notes are switched off (that only hides them). A picture leaves its source only once it
  is there, or when the owner's deletion record exists. Otherwise the source stays and the merge tries again. No merge
  deletes a picture for the cap: the note keeps its own, and the newest of the other's fill the free places. An
  automatic merge keeps the old row hidden, so the rest stay with it, marked `moved_to` without `moved_as`, and so do
  pictures in another environment's bucket. A merge by hand deletes the old row, so the rest move to the merged
  conversation too, marked `not_shown`: no reader shows them, they take no place, and they are deleted with it. A
  merge that keeps the old row as a hidden redirect goes on without its pictures: a short block leaves that row owed,
  anything else is counted and the pictures stay there.
- **Still to delete:** `screen_frame_cleanup` lists files that must go: a delete storage refused, another environment's
  file, or a merge's copy that no doc names. The screenshots route drains what is due (`store.py`). Each failed try
  counts in `omi_fallback_total`, `to_mode=screen_frame_cleanup_pending`.

## How a merge moves pictures

- The files are copied to the living conversation, one transaction reads both sides and commits the docs, and then the
  old ones are deleted. Every attempt copies to file names of its own and writes a `screen_frame_cleanup` record first.
  The commit that names a copy removes the record, so no worker can delete a file another one needs, and a copy nobody
  committed is always on record. A source goes only after its copy is seen in the bucket.
- If the living conversation is itself merged away meanwhile, the move is repeated where its words went: a redirect, a
  manual merge's receipt, or its job once the row is gone. A picture that reaches the source meanwhile is moved too, and
  a source with a merge receipt takes no new ones. The deletion record a merge writes for an earlier donor carries
  `sync_merged_into`, the next conversation ID. Follow each link inside the same account, starting at the original
  donor even if the worker still names an older destination. Only a final owner deletion removes the donor's
  pictures without a copy. Missing, invalid, cyclic or overlong redirects leave the pictures in place.
- Which pictures are shown is final: no retry and no later merge puts one where the owner has since deleted another.
  Pictures an earlier automatic merge left with its hidden row move along with a later merge by hand, marked `not_shown`.
- The merged conversation stops sharing pictures when either side did not share them.
- Another environment's pictures are never copied. A merge by hand records their files for clean-up before the row goes.
- A file storage refuses to delete never stops a merge or its undo: it is recorded and the drain retries it.
- When the copy itself fails, a merge by hand keeps the old row and is retried. After a short block (a busy account gate,
  a storage outage) the smart merge's job tries again by itself, a sync bridge with the next upload to that conversation.
  Anything else (a legal hold, no right to write the bucket) counts in `omi_fallback_total`,
  `to_mode=screen_frames_left_with_donor`. `pusher` may only read the bucket, so it always ends there.
- After a merge the Mac can offer the same pictures again. An upload discards new files matching a hidden picture
  in this bucket before applying the cap. A repeated visible picture keeps its stored copy and counts at the later time.
  A manual merge reuses an identical picture already in the destination, even if hidden. The source receipt names
  that copy so the file check runs before source deletion. Deleting a shown picture then leaves no hidden duplicate.
- Roll out readers and upload handling for `not_shown` before enabling manual merges that write it. An older server
  can expose hidden pictures or permanently evict them on upload, including after a rollback.
- Deleting the merged conversation, rolling back a failed merge and undoing a v3 live re-derive delete the pictures of
  the rows they remove. Files no doc names are not searched for.
