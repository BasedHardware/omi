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
  deletes a picture for the cap: the note keeps its own, the newest of the other's fill the free places, and the rest
  stay with the old row, doc and files, marked `moved_to` without `moved_as`. A merge that keeps the old row as a
  hidden redirect goes on without its pictures: a short block leaves that row owed, anything else is counted and the
  pictures stay there.
- **Still to delete:** `screen_frame_cleanup` lists files that must go: a delete storage refused, another environment's
  file, or a merge's copy that no doc names. The screenshots route drains what is due (`store.py`). Each failed try
  counts in `omi_fallback_total`, `to_mode=screen_frame_cleanup_pending`.
