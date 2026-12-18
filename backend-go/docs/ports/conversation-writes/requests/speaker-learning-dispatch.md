# Request: dispatch for committed speaker-learning jobs

To: the coordinating thread. From: `gp-22-conversations-write`. Blocks: slice 2 (R8-R11).

What: a manual speaker assignment commits its learning jobs in
`users/{uid}/speaker_learning_jobs/{conversation_id}` in the assignment transaction
(`backend/database/speaker_learning_jobs.py:1-10`), then starts one pass in `BackgroundTasks`
(`backend/utils/speaker_assignment_teaching.py:84-108`) and deletes superseded sample blobs the same
way. Nothing else claims those jobs until the next finalization, sync, upload or reprocess of that
conversation (`backend/utils/speaker_learning_jobs.py:1-8`).

Why: Go runs no work after the response (D2) and cannot run the extractor (Python ML).

Ask, one of:
1. A Python sweeper that claims due, unleased ledger jobs (the ledger already has leases and
   deterministic ids, so duplicate delivery is a no-op) and also the blob deletes, recorded in the
   same ledger document.
2. A queue kind the Python side consumes.

Go writes the ledger rows and blob-delete records in the assignment transaction either way.
