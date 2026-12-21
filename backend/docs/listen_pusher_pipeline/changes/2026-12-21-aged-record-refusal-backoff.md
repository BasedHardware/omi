# Back off aged not-ready record admissions

Under the [record settlement contract](../../../utils/batch_pipeline/CONTRACT.md#record-barrier-settlement-2026-11-07)
a `record_pending` row refused as not ready (tail or capture not durable,
inventory limit, serving off) now retries every 1 h once it is a day old and
every 6 h once it is a week old, instead of every 15 min. Each retry re-lists
the conversation and re-downloads every retained unit; captures older than
30 days are Coldline, billed per GB retrieved (SCA-6215).

Rows are never dead-lettered by this change and a seal wake still pulls a row
forward. `RECORD_DRAIN_AGED_FAILURE_BACKOFF` defaults on; false/off/0/no
restores the 15 min cap for new defers.
