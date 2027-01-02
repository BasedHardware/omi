# Bounded retries for unavailable speech evidence

When a dispatch recheck raises `ConversationMarkersUnavailable`, both [v3 task routes](../conversations-v3.md#recording-derived-conversations-v3)
return HTTP 409 with `{"status":"retry","reason":"dependency_warming"}`. The failed check still stops dispatch.

Refunding each refusal kept the same summary pending indefinitely. A live refusal now consumes one of two
attempts for unchanged content. After both fail, the next claim marks the summary failed and retryable.
Memory keeps its five-attempt limit. Backfill keeps its separate budget. Setting the default-on
`CONVERSATIONS_V3_RECONCILE_RETRY_RESPONSE` to `off` restores the previous error handling and live refunds.

The [stage tests](../../../tests/unit/test_conversations_v3_stage_queues.py) cover exhaustion and rollback.
