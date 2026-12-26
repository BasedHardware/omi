# Conversation deletion after a memory merge

A cascade withdraws combined wording and restores the original facts from
other conversations in the source replacement transaction. It keeps the
person's own wording and schedules search updates for restored facts.
The existing deletion gate, retry receipt and HTTP contract are unchanged.
No rollout flag or migration is required.

[Route and transaction tests](../../../tests/unit/test_merged_memory_retraction.py)
