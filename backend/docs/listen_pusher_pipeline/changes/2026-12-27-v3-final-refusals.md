# Last-attempt reconcile refusals

The authenticated reconcile handler counts retry responses and raised errors on the last configured
delivery in `omi_conversations_v3_reconcile_final_refusals_total`. Labels are the bounded delivery name
class (including outline_open and unknown) and retry reason or error category. An acknowledged outcome
does not count, even if it says busy or error. This adds no flag and changes no retry or queue behavior.

Check the queue settings before using this signal. The builder, summary and memory queues allow ten
attempts and the user queue allows 25, with no additional retry duration. Update the observation limits
when that policy changes. Unknown queues, failures before dispatch and missing samples are unmeasured.
The counter describes handler refusals, not unique tasks or proof of removal by Cloud Tasks.

Both sync scrape profiles keep the counter. Only the reconcile handler reports it. Deliveries to
`/memory` and cancellations before a response or exception are unmeasured. Label pairs appear on
first use, so `increase()` can miss the first refusal before a baseline is scraped.

Boundary and response tests live in `tests/unit/test_conversations_v3_tasks_retryable.py`.
