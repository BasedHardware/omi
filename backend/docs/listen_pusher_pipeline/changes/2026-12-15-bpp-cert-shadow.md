# Batch privacy certificate shadow readout, December 15–16 (SCA-3508)

Release owns activation. Merging can start automated deployment. Keep the live
decision at all five [batch pipeline](../batch-pipeline.md) sites. This change
reopens the existing `BPP_CERT_MODE=shadow` declarations until the December 16
readout. The registry's seven-day grace ends at 00:00 UTC December 23.
Stop after the readout. Expiry alone does not restore the backfill lever.

| Production role | Prior effective cert mode | Window | Prior → window checks shadow (%) | Negative lookup (%) |
|---|---|---|---|---|
| backend, backend-sync, backend-integration | off | shadow | 0 → 0 | 0 |
| backend-sync-backfill | off | shadow | 10 → 0 | 0 |
| Other roles | unchanged | unchanged | unchanged | 0 |

Any positive `privacy_checks_shadow` suppresses transactional certificate
evaluation for the entire service. Backfill retains `bpp_owner_memo_enforce=0`
and `bpp_decision_cache=0`. Its old comparison traffic cannot qualify.
The existing generation memo stays at 100. Clearing checks shadow also
allows `matches_live_privacy_version` for projection follow-ups. Check that
backfill does not serve that path before admission. If it does, hold backfill
and resolve that additional change before counting a window.
Record live env, revision, traffic and prior values per role before rollout.
Hold on drift. Verify the rendered settings on every serving revision.
Do not mix old and new revisions in the hour.

## Admission and stop conditions

Verify [epoch status](../../runbooks/bpp-cert-epoch.md), unfrozen, and
healthy Redis. Check mode and epoch per instance throughout the hour against
the serving census. Use production GMP, instant queries at a settled UTC end
time T at least five minutes in the past. Use range queries at scrape cadence
for gauges. A gap or a missing expected series invalidates the window.

```promql
bpp_cert_mode{project_id="based-hardware",service_name=~"backend|backend-sync|backend-sync-backfill|backend-integration",mode="shadow"} == 1
bpp_cert_global_epoch_state{project_id="based-hardware",service_name=~"backend|backend-sync|backend-sync-backfill|backend-integration",state="ok"} == 1
sum by (service_name,site) (increase(bpp_cert_hit_total{project_id="based-hardware",mode="shadow"}[1h]))
sum by (service_name,site,outcome) (increase(bpp_cert_decision_total{project_id="based-hardware",cohort="shadow"}[1h]))
sum by (service_name,site) (increase(bpp_cert_decision_total{project_id="based-hardware",outcome="cert_allow_full_deny"}[1h]))
sum by (service_name,site,reason) (increase(bpp_cert_fallback_total{project_id="based-hardware"}[1h]))
sum by (service_name,site,result) (increase(bpp_cert_mint_total{project_id="based-hardware"}[1h]))
sum by (service_name,site) (increase(bpp_check_total{project_id="based-hardware"}[1h]))
```

List active role/site pairs independently from traffic, caller census and
provider logs. Map callers to `store_intake`, `store_post_intake`,
`projection_session`, `stt_precall` and `summary_precall`. Census labels name
callers, not certificate sites. Include every active pair even if certificate
metrics are missing. Document idle pairs as unqualified. Require one continuous
hour with positive shadow hits **and** positive comparisons for each active
pair. Fallback-only agreements cannot qualify. Stop immediately on any
`cert_allow_full_deny`, missing coverage, new authority errors, commit-budget
aborts above baseline or a cost, completion, custody or erasure regression.
Save the affected UTC interval, revisions and per-site counts. No automatic
advance to serving.

## Matched production readback

Run each expression separately at T and T minus 24 hours (same UTC hour,
pre-change). If that baseline overlaps rollout use an earlier matching clean
day. Keep fleet scope and workload mix comparable. Report both values and
deltas, including the numerators and denominators. For longer windows sum
non-overlapping hourly counts before division. Reject missing data and zero
denominators. Shadow adds comparison work. Measure realized savings only
after separately authorized serving.

```promql
# Billed-equivalent privacy caller reads per completed audio second
sum(increase(omi_firestore_billed_reads_by_caller_total{project_id="based-hardware",caller="database.batch_pipeline_privacy:read"}[1h])) / sum(increase(omi_batch_pipeline_completed_audio_seconds_total{project_id="based-hardware"}[1h]))
# Reads per live check on services reporting both counters
sum by (service_name,job) (increase(omi_firestore_billed_reads_by_caller_total{project_id="based-hardware",caller="database.batch_pipeline_privacy:read"}[1h])) / sum by (service_name,job) (increase(privacy_check_calls_total{project_id="based-hardware",family="batch",mode="live"}[1h]))
# Total batch reads per fenced completion, including lifecycle and purge
sum(increase(omi_firestore_billed_reads_by_caller_total{project_id="based-hardware",caller=~"(database|utils)[.]batch.*|database[.]record_partial:(commit|read)|database[.]record_wal_duplicate:(_read|_file_receipts|_completed_status|read)|routers[.]batch_pipeline:read_recovery_job|utils[.]conversations[.]lifecycle:register|utils[.]sync[.]cap_hold_reservations:read|database[.]outbox_provider_stt:.*|database[.]lifecycle_metrics_queries:.*",caller!="database.batch_pipeline_store:packing_candidates"}[1h])) / sum(increase(omi_batch_pipeline_events_total{project_id="based-hardware",event="completed"}[1h]))
# Fleet reads per completion and batch breakdown for shifted costs
sum(increase(omi_firestore_billed_reads_total{project_id="based-hardware"}[1h])) / sum(increase(omi_batch_pipeline_events_total{project_id="based-hardware",event="completed"}[1h]))
sum by (service_name,collection,caller,kind) (increase(omi_firestore_billed_reads_by_caller_total{project_id="based-hardware",caller=~"(database|utils)[.]batch.*|database[.]record_partial:(commit|read)|database[.]record_wal_duplicate:(_read|_file_receipts|_completed_status|read)|routers[.]batch_pipeline:read_recovery_job|utils[.]conversations[.]lifecycle:register|utils[.]sync[.]cap_hold_reservations:read|database[.]outbox_provider_stt:.*|database[.]lifecycle_metrics_queries:.*|database[.]legal_holds:.*"}[1h]))
sum by (service_name,job) (increase(privacy_check_calls_total{project_id="based-hardware",family="batch",mode="live"}[1h]))
sum by (outcome) (increase(omi_batch_pipeline_completed_audio_seconds_total{project_id="based-hardware"}[1h]))
sum by (event) (increase(omi_batch_pipeline_events_total{project_id="based-hardware"}[1h]))
histogram_quantile(0.95, sum by (le) (rate(omi_batch_pipeline_commit_to_text_seconds_bucket{project_id="based-hardware"}[1h])))
sum by (reason) (increase(privacy_checks_total{project_id="based-hardware",family="batch",mode="live"}[1h]))
sum by (event,source) (increase(omi_batch_pipeline_correctness_transitions_total{project_id="based-hardware"}[1h]))
sum by (reason) (increase(omi_batch_pipeline_privacy_post_window_sweeps_total{project_id="based-hardware"}[1h]))
sum by (error) (increase(omi_batch_pipeline_privacy_post_window_dead_letters_total{project_id="based-hardware"}[1h]))
sum by (reason,sink) (increase(omi_batch_pipeline_privacy_post_window_operations_total{project_id="based-hardware"}[1h]))
omi_batch_pipeline_privacy_post_window_pending{project_id="based-hardware"} and (time() - omi_batch_pipeline_privacy_post_window_pending_observed_at_seconds{project_id="based-hardware"} < 300)
```

Use the [attribution contract](../../firestore-read-attribution.md) to reconcile
native billing. Report unmatched services separately. Never divide worker reads
by API checks. Include refresh, retry, legal-hold and sweep traffic in the fleet
total. The caller breakdown overlaps that total. Reconcile failed, held and
recovered units with durable custody records. Verify fresh pending counts by
phase, durable purge outcomes, no new dead letters and a positive completed
sweep delta before closure. A missing sweep series is unknown.

## Rollback and separate negative-cache window

Release restores prior traffic and reverts this change in source so redeploys
preserve rollback. Verify effective `BPP_CERT_MODE=off`, backfill
`privacy_checks_shadow=10`, the other three at 0, and
`privacy_negative_lookup_cache=0` everywhere. Keep legal holds transactional.

Only after restoring the certificate baseline, verify writer fences on every
plane. In a separate Release change use 100% checks shadow before any positive
negative-cache sampling. Require six consecutive clean hours, no gaps,
every plane represented, at least 10,000 compared hits in aggregate and zero
mismatches. Inspect hourly by job and service, mapping each to the deployment
inventory. Cold misses do not count.

```promql
sum by (service_name,job,collection,result) (increase(privacy_negative_lookup_total{project_id="based-hardware",mode="shadow",result=~"hit|mismatch"}[1h]))
```

Before the integration-only 10% canary, demonstrate automatic rollback on a
synthetic mismatch and missing telemetry, including readback of the restored
percentages. Verify the guard is armed on the target revision. Without this
proof hold at zero. Roll back negative lookups to zero before restoring each
role's recorded checks shadow. No canary is authorized by this change.
