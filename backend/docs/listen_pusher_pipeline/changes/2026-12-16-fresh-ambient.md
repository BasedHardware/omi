# Fresh ambient speech

[Scheduling contract](../batch-pipeline.md#fresh-ambient-scheduling) · SCA-9361

## Admission and recovery

Age is measured at admission from trusted capture end (recording end for native
siblings). Above 900 seconds, ordinary ambient GPU work joins the existing
idle ring, including at retry. The original priority still identifies the
admission. Only the allowance controller can attach a closed-month funding
marker. A disabled allowance release cannot stop ordinary late uploads.
Provider calls for these uploads require an empty vendor slot set. Go compute
claims prefer foreground chunks and keep older chunks out of reserved slots.

A bound fresh ambient result waits at most five seconds for an unrelated
unready head before becoming eligible. A zero head wait still forces strict
order. The recording sibling check, projection depth, provider backlog meter,
privacy fences and append-only recovery still apply. This shorter wait also
arms the existing wake independently of the per-account timer.

Queue residence never changes the cohort. On Python GPU workers the existing fresh GPU priority switch controls
classification. Previously queued late units move on the first scheduler
visit without consuming an attempt. An idle pull still requires a backfill
slot and no foreground leases or busy higher-priority shard. A late upload
cannot overflow to paid ASR. The shared vendor slot check admits at most one
late request when empty and lets an active request renew. Go claims retain
their existing route, entitlement, attempt and pack limits.

This changes no paid capacity or funding period. SCA-2015 still owns the
stored provider merge class, fleet release gate and token budget. SCA-9011
still selects Go publication targets and acknowledges revisions. A skipped
head stays pending. Recovery appends to the same log without rewriting an
earlier receipt. The five-second cap applies to eligibility only. Scheduling, sibling
work and publication can add latency.

## Post-rollout readback

Use ro-prod GMP at the end of a full 24 hours with every serving revision and
scraper live. Evaluate both quantiles for each histogram separately, also
split by job to check source coverage. Both medians must be below 60 seconds
and both p95s below 180 seconds. An empty cohort or a missing source cannot pass.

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
