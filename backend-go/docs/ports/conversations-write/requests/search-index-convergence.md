# Request: search-index convergence after an edit

To: the coordinating thread. From: `gp-22-conversations-write`.

What: Python calls `_sync_conversation_search_index` (Typesense) in the request after title, summary
and indexed-field edits, fail-open (`backend/database/conversations.py:958-978`). A failure today
leaves the index stale until the next write.

Why: Go makes no external call a request does not need (CW-5).

Ask: a keyed convergence job (`conversation_id` + committed version), or a statement that an existing
Typesense reconciler covers edits. Go writes nothing for it until answered; the cost is index lag.
