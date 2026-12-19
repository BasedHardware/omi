# Staging reaper observations (SCA-9743)

## PHYSICS

A create sets a 30-minute deadline. The reaper queries deadlines at least two hours old.
Shift creates by 2.5 hours for potential arrivals only. Intake, attachment and cleanup
can intervene. Re-creation after deletion counts again. Reuse, provenance changes,
a new deadline on an existing receipt, aborted attempts and unacknowledged commits
do not count. Only the final acknowledged registration callback can count a create.
The disabled result candidate counters count attempts and have different semantics.

At two pages of 100, 355 hypothetical daily passes allow at most 71,000 visits.
The progress budget is checked between pages, so 99 followed by 100 can progress.
The 60-second deadline can interrupt either page. A visit is one handler invocation
even across transaction retries. Repeated stays may represent the same receipt.
Scheduling orphan cleanup says nothing about object deletion.

## Readout

Scope every selector to the same production fleet and deduplicate scrapes first.
Apply increase before aggregating so resets stay local to each series.

```promql
sum by (kind) (increase(omi_batch_pipeline_staging_reservations_total[6h]))
sum by (kind,reason) (increase(omi_batch_pipeline_staging_visits_total{reason=~"absent_deadline|invalid_deadline|future_deadline|grace|erasure|accepted_source|active_lease|go_custody"}[6h]))
sum by (kind,reason) (increase(omi_batch_pipeline_staging_visits_total{reason=~"matched|missing_uri|orphan_scheduled|error"}[6h]))
sum by (kind) (increase(omi_batch_pipeline_staging_skipped_total[6h]))
sum by (outcome) (increase(omi_batch_pipeline_staging_passes_total[6h]))
(sum(increase(omi_batch_pipeline_staging_passes_total{outcome=~"short|short_with_row_error"}[6h]))
  / (sum(increase(omi_batch_pipeline_staging_passes_total[6h])) > 0))
and (min(count without(outcome) (increase(omi_batch_pipeline_staging_passes_total[6h]))) == 6)
```

A future deadline on a previously due page means the transaction saw a newer
deadline. Grace covers deadlines already reached but less than two hours old.
An absent deadline includes vanished receipts. Use the transaction kind, falling
back to the page kind if the receipt vanished or its read failed. Malformed kinds
map to other. Go custody includes an invalid engine pin.

Only a fully consumed short page (including empty) qualifies. Report row errors
alongside the fraction. A full page at a budget limit is saturated even at exact EOF.
A failed fetch counts once as error. A deadline leaves fetched rows unhandled.
Partial reserves the remaining incomplete case. Paced no-ops never fetch.
Compare visit totals to omi_scan_loop_rows_total by outcome for loop staging_reaper,
skips to read minus scanned, and all non-short endings to omi_scan_loop_saturated_passes_total.
Allow for scrape boundaries and failed exports.

In scan_loop_pass logs, start_head or start_resume identifies the first fetch.
Each pass also logs one movement flag. In guarded mode, wrapped=1 marks a
completed short page, including an empty page at the head. Otherwise advanced=1
means the cursor moved past handled rows, including stays and caught errors.
Unchanged cursors log unchanged=1, including a deadline before the first handler.
Legacy always logs start_head=1 and unchanged=1. A retained first page can
therefore hide the tail indefinitely.
Check repeated head starts, no wraps, errors, restarts, leader changes and
omi_scan_loop_last_pass_timestamp_seconds freshness. These are clues, not evidence
of distinct row counts or unseen depth.

## Coverage, cost and rollback

The fraction suppresses zero denominators and incomplete observed outcome sets.
An absent target can still disappear from the query entirely. Require independent
writer and reaper inventories, expected labels per process and revision, raw scrape
cadence, baseline and terminal samples, gap and reset checks. Unseen scripts, restores,
other revisions, exits between scrapes and losses before export leave coverage unknown.
Never zero-fill or claim fleet completeness on that evidence.

Default registry maximum per target is 4 creates + 5 kinds × 12 visit reasons +
5 skips + 6 pass outcomes = 75 counters, or 54,000 samples/day at 120 seconds.
The private worker registry adds only four creates, 23,040 samples/day per child
at 15 seconds. Double for companion creation timestamps if enabled. Multiply by
active targets and account for churn. No additional database or object operations,
indexes or changes to retention flags. Revert the instrumentation to roll back.
