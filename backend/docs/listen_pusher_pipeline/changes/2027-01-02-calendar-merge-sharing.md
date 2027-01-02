# Conversation sharing across calendar, merge and delete

Calendar writes require a shared or public conversation. Unlink schedules best-effort removal of its standalone URL.
A merge preserves the first occurrence of each transcript segment ID and assigns fresh IDs on collisions.
After sealing, shared and public targets enter the share cache. Source cleanup and accepted owner deletes evict old entries.
No flag or backfill. Existing calendar descriptions change only on unlink.

See [calendar tests](../../../tests/unit/test_calendar_link_privacy.py) and
[merge and deletion tests](../../../tests/unit/test_merge_transcript_ids_and_share_keys.py).
