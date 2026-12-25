# Home rows for Go Batch uploads

Go Batch stores a conversation before it transcribes, and it keeps its quiet wait in Postgres. Three Home
readers assumed the row Python stores.

- A processing row's wait starts at the later of the capture end and `arrival_at`. A recording a phone kept
  offline for more than six hours no longer shows as failed while it is transcribed. Go keeps the first
  `arrival_at`.
- A first text for a trusted capture older than 72 hours is stored `processing_tier: historical`, as
  `historical_batch.stamp_batch` stores it: titled from the speech, with the summary offered on open.
- Legacy Home keeps Go's own row (`sync_batch_session_id` equal to its id) while it owes its first summary,
  for at most two hours after the capture end.

`backend/tests/unit/test_conversation_row_writers.py` checks every function that builds a conversation row.
No flag. Rollback is a revert of the change that carries this note.
