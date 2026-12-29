# Clear correction history when a conversation is deleted

A cascade clears Review history owned by the deleted conversation and its confirmed merged sources under the
same account gate. A merge transfers a correction's ownership to the destination. A conversation-only delete
keeps the existing scope. No flag or wire change.

See [the emulator cases](../../../tests/integration/test_correction_history_emulator.py) for split cards,
merges, retries, account deletion, and legal holds.
