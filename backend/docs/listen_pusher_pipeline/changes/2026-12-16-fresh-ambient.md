# Fresh ambient speech

[Scheduling contract](../batch-pipeline.md#fresh-ambient-scheduling) · SCA-9361

## Admission and recovery

Measure age from trusted capture end to admission, using recording end
for native siblings. Queue residence never changes this cohort. The
existing ten-minute bar for FRESH promotion and the fifteen-minute cutoff
for idle work serve different purposes. At exactly 900 seconds a unit
still qualifies for foreground service. Above it, ordinary GPU work joins
DEEP, including on retry. Previously queued late work moves when visited
without consuming a lease. The original admission priority is immutable.
Closed-month funding remains with the allowance controller.

DEEP can use backfill slots on an idle pull only, after FRESH and RECENT
clear. No protected-share quota or busy-shard borrowing can advance it.
Late uploads cannot overflow to paid ASR. A shared provider reservation
admits one late call when empty. Adoption of an older overflow reservation
requires no other live slots. Active leases can renew. Disabling vendor
health or removing the slot limit restores slot-free calls for both cohorts.
Provider idleness cannot be enforced in that rollback mode. Go claims
separate age cohorts while retaining existing route and pack limits.
No paid capacity changes. SCA-9011 still owns Go publication selection
and revision acknowledgement.

The SCA-2015 gate checks the uncached admissible FRESH count capped at
one on each eligible attempt. A positive or unavailable count pauses the
release before spending even a prepaid token. An idle sample still requires
an open, current heartbeat, policy eligibility, projection room and budget.
The count is a snapshot. A fresh arrival after the read can race that
one attempt. The next attempt reads again. Watch backlog refusals by
reason (`fresh` for pressure, `error` for failed reads).

A bound fresh result waits up to ten seconds to become eligible behind
an unrelated gap. Native siblings keep their order. The skipped head stays
pending and can append as `late_capture` to the same log. A zero head wait
still enforces strict order. The wait cap does not bound ASR or publication.

## Conversation storage

Python projection supplies an optional internal `batch_ambient_clock` map.
Sync assignment persists the latest surviving capture clock on the canonical
conversation. The v3 planner copies the tail source clock to the summary
card. Both `end` (trusted capture end) and `admitted` (first enqueue) are
Unix seconds. Summary telemetry reads these values to classify freshness
and measure latency. The Conversation model excludes the map from client
serialization. Older documents need no backfill. Readers can use existing
recording or Go timestamps when available and skip missing clocks.

## Rollback controls

These switches default on. Set the relevant value to `false` on the workers.

- `BATCH_PIPELINE_FRESH_GPU_PRIORITY_ENABLED` restores the capped promotion
  experiment and retry demotion, and stops new GPU age demotions.
- `BATCH_PIPELINE_AMBIENT_IDLE_ONLY_ENABLED` restores normal DEEP service,
  Go lane-based claims, vendor admission and legacy meter behavior.
- `BATCH_PIPELINE_BACKLOG_RELEASE_PAUSE_ON_FRESH` disables just the fresh
  demand check. The operator's hourly budget and close switch still apply.
- `BATCH_PIPELINE_AMBIENT_FAST_MERGE_ENABLED` restores the configured head
  wait (default 60 s) and the original wake policy.

## Post-rollout readback

Use ro-prod GMP at the end of a full 24 hours with every serving revision and
scraper live. Evaluate both quantiles for each histogram separately, also
split by job to check source coverage. Both medians must be below 60 seconds
and both p95s below 180 seconds. An empty cohort or a missing source cannot pass.

These histograms pool both arms of the mobile silence trial. The app evaluates
`mobile-batch-silence-release` while holding WALs. `X-Omi-Upload-Hold` describes
the foreground or background policy. Both arms can send the same value and
release early. Neither that header nor hold duration identifies exposure.
An arm comparison needs the decision at release and its reason bound to the
uploaded audio, preserved on retry, and joined to the admitted Python segment
or Go chunk and the tail source of the first summary. Keep mixed and unknown
exposures separate. The current aggregate buckets cannot recover this split.

```promql
histogram_quantile(0.50, sum by (le) (increase(omi_batch_pipeline_fresh_ambient_admitted_to_text_seconds_bucket[24h])))
histogram_quantile(0.95, sum by (le) (increase(omi_batch_pipeline_fresh_ambient_admitted_to_text_seconds_bucket[24h])))
histogram_quantile(0.50, sum by (le) (increase(omi_batch_pipeline_fresh_ambient_end_to_summary_seconds_bucket[24h])))
histogram_quantile(0.95, sum by (le) (increase(omi_batch_pipeline_fresh_ambient_end_to_summary_seconds_bucket[24h])))
sum by (job, le) (increase(omi_batch_pipeline_fresh_ambient_admitted_to_text_seconds_bucket{le=~"60(\\.0)?|180(\\.0)?|[+]Inf"}[24h]))
sum by (job, le) (increase(omi_batch_pipeline_fresh_ambient_end_to_summary_seconds_bucket{le=~"60(\\.0)?|180(\\.0)?|[+]Inf"}[24h]))
histogram_quantile(0.95, sum by (le) (increase(omi_batch_pipeline_fresh_ambient_ready_to_commit_seconds_bucket[24h])))
```

Text counts the first committed speech assignment per admitted unit. Go
compares speech scopes against the previous revision. Summary counts the
first durable usable notes per conversation. The tail source's admission
selects the cohort. Elapsed time starts at speech end, so upload, ASR,
grouping and generation remain visible. Exclude known Finish markers and
unusable clocks. Text cannot anticipate a Finish requested after publication.
Ready-to-commit diagnoses Python ordered merge. Compare completed counts
against admission and outstanding work because unserved units have no latency.

## Stop conditions

Check each arm from its actual start and compare five-minute rates with the
pre-rollout baseline through recovery. Stop for any custody regression, a
lost-unit arm trip above 0.2%, or a 5xx spike that fails to recover.

```promql
sum by (stage, reason) (increase(omi_audio_custody_failures_total[5m]))
sum by (reason) (increase(omi_go_batch_custody_failures_total[5m]))
sum by (phase) (increase(omi_go_batch_session_steps_total{outcome="error"}[5m]))
sum by (service_name) (rate(run_googleapis_com:request_count{monitored_resource="cloud_run_revision",response_code_class="5xx"}[5m]))
  / sum by (service_name) (rate(run_googleapis_com:request_count{monitored_resource="cloud_run_revision"}[5m]))
sum(increase(omi_batch_pipeline_backlog_committed_total[1h]))
sum by (reason) (increase(omi_batch_pipeline_backlog_refused_total[5m]))
```

Run the existing read-only quality observer per arm with the installed sampler.
The authoritative T1 custody check catches missing or mismatched receipts.
T2 trips on a measured lost unit of at least 120 seconds or, after 3,600
seconds of evidence, a lost speech fraction above 0.002. That fraction is
(terminal unrecovered VAD seconds + measured held VAD seconds) divided by
(terminal speech denominator seconds + measured held VAD seconds). Check the
arm's lost-unit counter against admitted units separately. Missing, unknown
or fallback-only evidence cannot establish safety.

```sh
python scripts/rollout/batch_quality_observer.py --sampler "$PAGED_SAMPLE" \
  --since "$ROLLOUT_UTC" --percent "$ARM_PERCENT" --out "$ARM_REPORT"
```
