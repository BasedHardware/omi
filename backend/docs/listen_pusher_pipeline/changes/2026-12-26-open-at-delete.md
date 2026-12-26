# Record whether a conversation was open when deleted

For a first deletion of an in-progress conversation outside a manual merge, the
transaction can include `open_at_delete` on the deletion record. It records up to
16 recording IDs, their claim ends and any reason the timing cannot be used. An
empty list means the conversation was open but no recording was read. Use an end
only when its reason is null.
This preserves the timing available before claims change, using the same reads
and commit. Existing records stay unchanged. No flag or client contract changes.

See [transaction tests](../../../tests/unit/test_open_at_delete.py) and
[deletion feed tests](../../../tests/unit/test_mcp_conversation_deletions.py).
