# Conversation deletion after a memory merge

A cascade withdraws combined wording and restores the original facts from
other conversations in the source replacement transaction. It keeps the
person's own wording and schedules search updates for restored facts.
The existing deletion gate, retry receipt and HTTP contract are unchanged.
No rollout flag or offline migration is required. New recap writes index their
learning IDs. The first relevant cascade indexes older cards in pages of 100
and saves its progress. Later cascades query matching references.

[Route and transaction tests](../../../tests/unit/test_merged_memory_retraction.py)

A cascade checks both Review journal formats and deletion receipts before
restoring originals. It retries when an original cannot be accounted for.
A second cascade cannot consume pending search deletes. Generated profiles
that cite a withdrawn memory and cached chat summaries are invalidated.
Earlier assistant replies remain in chat history and exports.
