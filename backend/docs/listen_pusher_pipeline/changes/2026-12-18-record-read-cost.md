# Avoid reads for empty recordings and incomplete captures

DESIGN: SCA-6215. After a committed empty teardown, log retention without
enumerating object versions. For complete admission only, refuse a provably
short inventory before decoding when every reference selects a fixed sample
slice. Keep full discovery and validation on all potential successes. Empty
and short captures aged at least ten minutes use the existing 15-minute
ceiling. Leave seal wakes, overflow handling, partial polls, sweeps, staging
retention and cleanup authority unchanged.

Release backend-integration and lifecycle callers. Compare matched intake
hours and a full serving day. Expect fewer LIST and Coldline payload attempts
without lower admissions, higher pending age or playback regressions.
Rollback with RECORD_READ_CUT_ENABLED=off. Existing delays expire within 15 minutes.

```promql
sum by(caller,kind,storage_class)(increase(omi_private_sync_call_total[1h]))
sum by(stage,outcome,reason)(increase(omi_batch_record_admission_attempts_total[1h]))
sum by(bucket_name,method)(increase({"storage.googleapis.com/api/request_count",monitored_resource="gcs_bucket",bucket_name=~"omi-private-cloud-sync|omi-audio-derived-uc1",method=~"ListObjects|ReadObject|WriteObject"}[24h]))
```

## Staging drain through the existing leader

The [SCA-8001 leader](2026-12-15-batch-cleanup-own-loop-and-legal-holds.md)
delivered 3.444M deleted rows/day (39.87/s) at 40/s on Dec 18 around 05:12 UTC.
GCS daily samples for based-hardware-batch-pipeline-staging grew from
118,344,856 to 118,888,335 objects, reaching 38.64 TiB. Cleanup reported
65 failed vs 3,472,844 deleted objects and 24,737 held rows. Object stock
also includes unfinished work. Never treat the entire stock as eligible.

Release owns the existing `batch_cleanup_pace` rule. These instant queries
measure fleet reads including lease attempts and project the next step
assuming the observed cost per deletion. Recheck at each step.

```promql
(sum(increase(omi_batch_pipeline_cleanup_reads_total[24h])) + sum(increase(omi_batch_leader_lease_total{role="artifact_cleanup",outcome="transaction_attempt"}[24h]))) * 86400 * 100 / sum(increase(omi_batch_pipeline_cleanup_rows_total{outcome="deleted"}[24h]))
sum by(outcome)(increase(omi_batch_pipeline_cleanup_objects_total[24h]))
sum by(outcome)(increase(omi_batch_pipeline_cleanup_rows_total[24h]))
sum(last_over_time({"storage.googleapis.com/storage/object_count",monitored_resource="gcs_bucket",bucket_name="based-hardware-batch-pipeline-staging"}[2d]))
sum(last_over_time({"storage.googleapis.com/storage/total_bytes",monitored_resource="gcs_bucket",bucket_name="based-hardware-batch-pipeline-staging"}[2d])) / 1024^4
```

4.20M reads/day projects to 10.54M at 100/s, below the 26.4M budget.
At the same ratio 295/s projects to 31.1M, above budget. After confirming
one lease leader, overdue counts and database health per the
[flag registry](../../feature-flag-registry.md), the next step is 100/s
with a UTC expiry. Check again after at least one hour using 1h increases.
Stop on failed deletes at 1%, rising overflow/late counts, doubled write
p99 or contention, or a budget breach. Set rows_per_second to 0 to stop,
remove the override for 40/s. Verify falling overdue counts and object stock
before crediting savings. No second sweeper or lifecycle rule.
