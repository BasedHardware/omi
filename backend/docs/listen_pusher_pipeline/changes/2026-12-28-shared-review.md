# Shared archive review progress

[Archive link cleanup](../sync-and-recovery.md#archive-link-cleanup) gives background lookups
30 seconds per review. Owner lookups retain their ten-second budget. Neither gate durations
nor rollout settings change. The dispatcher reports an incomplete review until a full scan
replaces its minimum count and oldest observation. The existing overdue alert keeps its filter.

See `tests/integration/test_shared_review_emulator.py` for shared ownership and dispatcher checks.
