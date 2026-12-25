# Retry inventory-limit recordings daily

SCA-6215. A recording whose admission listing exceeds a fixed object count (`inventory_limit`) cannot be cleared
by more audio, yet it retried every 15 minutes: 769 recordings, about 61k attempts a day. Past age 1h it now
retries every 24h; the 60s and 5m steps for young rows stay, `tail not durable` keeps its 15m cap, and a seal wake
still pulls a row forward. The row stays `record_pending` and no audio is dropped.

The contract is in [record seal and scheduling](../record-seal-and-scheduling.md). Rows already deferred stay up to
24h out after `RECORD_DRAIN_INVENTORY_BACKOFF=off` or a rollback. To requeue one, set its job `available_at` to 0
and `record_intake_retry_at` to null.
