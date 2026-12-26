# Routes for one conversation use the shared conversation check

`read_live_product` (`utils/conversations/layer.py`) is `read_product` plus the marker
`users/{uid}/deleted_conversations/{id}`, under the document id and the stored id, like the conversation list. A
[conversation](../conversation-lifecycle.md) with a marker is not found, also while its row still exists.

It now serves folders, the developer update, screenshots and photos, the follow-up question, the opened summary, agent
tools, review items and the speaker tag prompt. The title edit, chat edits and summary tasks read the same marker inside
their transaction. The earlier notes that a new summary may use leave such a conversation out.

When the marker cannot be read, the request answers `503` with `Retry-After` (`utils/other/account_gate_app.py`).
Review items and agent tools leave out only that item. The cost is one read per conversation, two when the ids differ.

`tests/unit/test_live_product_reads.py` lists the callers that may still read the row alone.
