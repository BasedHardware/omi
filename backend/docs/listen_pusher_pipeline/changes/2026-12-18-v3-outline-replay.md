# Reuse an exact paid outline after eviction

An intervening pass can drop a timing preview or run out of space for older outlines. The
[replay switch](../sync-and-recovery.md#v3-paid-outline-replay) keeps a bounded set for exact
matches only. The builder still owns all admission, lease and projection fences. No transcript or
prompt is stored. Read incremental hits and misses from `omi_conversations_v3_outline_replay_total`
by result and estimated avoided input from `omi_conversations_v3_outline_replay_estimated_input_tokens_total`.
The latter divides prompt characters by four and excludes output and message framing.
Synthetic coverage lives in `tests/unit/test_conversations_v3_outline_replay.py`.
