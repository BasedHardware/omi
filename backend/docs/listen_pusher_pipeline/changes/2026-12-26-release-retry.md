# Held speech retries stay transcript-only

With the historical-only switch on, a metered release that repeats every
word on a live target acknowledges its own piece silently. It leaves the
target's tier and any ordinary notes obligation alone. Replay uses the
result marker even for receipts written before this change. Record completion
can still schedule notes for ordinary sibling outputs.

The [release policy](../sync-and-recovery.md#release-of-held-provider-speech)
and gate settings are unchanged. Regression coverage lives in
`test_batch_backlog_historical_only.py` and `test_record_complete_notes.py`.
