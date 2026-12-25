# Lists decide from the row they already read

A deleted conversation carries `deleted: true`, set in the same transaction as its tombstone, so a reader that has the
row needs no second read. The tombstone lookup is gone from the conversation lists, search, reads by ID, MCP cards,
the developer item and account export, with the budget reserves and timeout modes that only served it.

`conversation_markers.deleted_ids` stays for callers that hold a conversation ID without its row: tasks, memories,
recaps, chat links, webhooks, photos and cached response bodies. The share email still checks once, just before it is
sent.

A page of N rows now costs N document reads. It used to cost one more read when the owner had no deletions, and
otherwise one probe plus a query for every 30 rows, with a second read charged to the page budget for every row.

Ship this only after `scripts/hide_deleted_conversations.py` reports `to_hide` and `too_large` as 0. See
`2026-12-25-delete-hides-the-row.md` for the order.
