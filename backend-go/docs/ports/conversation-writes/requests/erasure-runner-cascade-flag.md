# Request: an erasure obligation that says whether to cascade

To: the coordinating thread (owner of the Python erasure runner; not a Go shared file).
From: `gp-22-conversations-write`. Blocks: slice 3 for `DELETE /v1/conversations/{id}?cascade=false`.

What: `conversation_erasure_jobs/{h}` documents (`backend/database/conversation_batch_purge_jobs.py:96-117`)
carry no cascade choice, and `erase_accepted_conversation` (`backend/routers/conversations.py:2355`)
always runs `_delete_conversation_under_gate(..., cascade=True, ...)`. Python's default delete is
`cascade=false` (`:2163`): row, screen frames, prompt-embedding cache and conversation vectors are
erased; memories, action items and audio are kept.

Why: the Go delete is always an accept (DESIGN "Delete", CW-3). Without a flag the runner would
erase memories and action items the user chose to keep.

Ask: `accept_fields` gains `cascade: bool` (absent = true, today's meaning); the runner passes it to
`_delete_conversation_under_gate`. A re-accept with `cascade=true` upgrades a pending `false`; never
the reverse. Go writes the field in the same commit as the tombstone.

Until answered: Go does not mount `DELETE /v1/conversations/{id}`; the route stays Python.
