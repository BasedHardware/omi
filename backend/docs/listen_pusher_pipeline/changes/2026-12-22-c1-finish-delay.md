## C1 scheduled wake to first lock (SCA-10135)

The [v3 builder](../conversations-v3.md#recording-derived-conversations-v3) can lock speech
days after it was recorded. The existing finish histogram still measures that age. To measure
lateness separately, use the scheduled Unix second at the end of a `settle` or `backoff` task
name. The producer rounds up to this second and supplies it to Cloud Tasks. It already includes
the intended settlement wait or the backoff plus its five-second buffer. Retries keep that clock.

At the first committed lock of each eligible live window, backend-sync records two counters
by source `c1_cohort` and actual `delivery_class`. Mixed cohorts, replayed locks and backfills
stay outside the sample. No new reads, writes, payload fields or scheduling changes are needed.

- `omi_conversations_v3_c1_finish_events_total` counts every `eligible` lock. Its `delayed` event
  counts locks strictly after the scheduled second. A zero or future deadline counts as
  `unmeasured` and invalidates the comparison.
- `omi_conversations_v3_c1_finish_delay_seconds_total` adds elapsed seconds after the scheduled
  time, including queue, retry and builder latency. The counter has no histogram ceiling.

A positive interval is normal even for a healthy dispatch. Compare the mean seconds per eligible
lock between arms to look for **additional** latency. This comparison cannot isolate causation,
measure work that never locks, or show how long a window waited before the scheduled wake.

### Read-only queries

From `backend/`, run `python tests/promql/wake_coalesce_finish.py --print-queries` for the two
inline PromQL expressions. Omit the option to replay synthetic fixtures with promtool on PATH.
These queries leave the deployed rules and controller unchanged.

Initializing a counter at request entry does not guarantee GMP scraped its zero. A first
lock can precede the first 120-second scrape. In that case `increase()` misses the event.
Both queries check each contributing series separately, including revision and instance.
A series without an observed zero in the preceding 27 hours or with a reset in the three-hour
window invalidates the affected result, even when other instances have valid samples.
The 27 hours cover a three-hour window plus a day of replay. If the zero ages out, hold
the result or extend the baseline lookback to include a verified zero for that series.

1. Read eligible, delayed and unmeasured event counts separately for each cohort and class.
   A single late backoff remains visible even without a control sample. Prometheus extrapolates
   increases between scrapes, so displayed counts can be fractional.
2. Read the three-hour mean difference in seconds, `on` minus `passes`, for each class.
   A positive value in either class trips the comparison. Require **both** class results before
   calling the comparison clean. Missing counters, unmeasured events or zero eligible locks in
   either cohort leave that class absent. Hold on absent data. Never substitute zero.

This is a diagnostic for a stable, concurrent control. Sparse backoff traffic may still prevent
a comparison. One event cannot establish a percentile. At full exposure a separately verified
control window would be necessary. No rollout authorization follows from these fixtures.
