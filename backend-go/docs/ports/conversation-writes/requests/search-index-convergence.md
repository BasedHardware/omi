# Request: search-index convergence after an edit

To: the coordinating thread (owner of the Typesense projection, `utils/conversations/typesense_index.py`).
From: `gp-22-conversations-write`. Blocks: R1, R4 (overview path), R5 in slice 1, and R13-R15 in slice 4.

What: Python calls `_sync_conversation_search_index` after title, summary-overview and indexed-root
edits, in the request and fail-open (`backend/database/conversations.py:958-978`). The call sites are
`:3846`, `:3907-3908`, and `:3613-3614` via `_SEARCH_INDEXED_FIELD_ROOTS` (`:173`). A failure
leaves the edit unsearchable, and nothing repairs it.

Decision (DESIGN "Slice 1 prerequisites"): Go writes a durable intent in the edit's commit. It does
not repeat Python's fail-open call after commit, which would need a second Go implementation of the
projection and could still lose the update.

Go writes, in the edit's `Fenced` transaction, a merge-set of
`conversation_search_index_jobs/{sha256("search-index\0"+uid+"\0"+conversation_id)[:40]}` with these
fields:
- `uid`, `conversation_id`;
- `requested_revision`, a fresh UUID hex for each edit;
- `requested_at`, a server timestamp;
- `due_at`, the request time.

Ask, a Python consumer that:
1. claims due jobs under a lease;
2. calls `sync_conversation_index_after_write(uid, conversation_id)`, which reads the current
   durable row, so repeated or out-of-order runs converge, including for a deleted row;
3. deletes the job in a transaction only when `requested_revision` equals the claimed value, and
   otherwise leaves it due;
4. holds p99 time from commit to sync at 60 s or less, and exports the age of the oldest due job.

Deploy fact: `CONVERSATION_SEARCH_INDEX_INTENTS` is set for `apid` only once the consumer serves. Go
mounts the gated routes only when the fact is set.

Rollback: switch the routes back to Python, which resumes the in-request sync. Leftover intents drain
idempotently.
