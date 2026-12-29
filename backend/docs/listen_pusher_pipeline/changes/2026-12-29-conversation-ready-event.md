# Wake agents when a conversation is ready to read

An agent that gets a pendant prompt can now be woken when the conversation around it has finished processing. Before,
it had to poll `get_conversations`.

`announce_conversation_ready` (`utils/webhooks.py`) starts beside the developer created webhook: after a new
conversation is permanent, and when a synced one goes from discarded to visible. A v3 conversation is announced by
`v3/created.py` instead: once, after its notes are settled and visible, whichever path wrote them. It never delays or fails
processing. Discarded, locked, quietly repaired and historical conversations are not announced, and the stored
conversation is read again right before the event goes out.

The payload is the conversation ID, `started_at`, `finished_at` and `created_at`. Delivery is best effort and only for
MCP keys that asked for it: three webhook tries, or a wake for a running listener. Nothing is stored. An agent finds
missed conversations with `ingested_since`. The contract is in [chat-system.md](../../chat-system.md), "Pendant Lead
Agent". No flag and no app update are needed. The listen and pusher sockets do not change.

Tests: `tests/unit/test_voice_inbox.py` and `tests/unit/test_process_conversation_usage_context.py`.
