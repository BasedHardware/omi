# Keep-source canary readback

SCA-10304 adds aggregate telemetry only. Revert the PR to stop it. Admission, custody, traffic and
existing claims stay unchanged. Each admitted bridge keep on a v3 custody conflict increments one
counter before log sampling. A retry that keeps the source again counts as another event.

## Why collection stays off

The bridge passes only the admission category to telemetry. It never supplies a conversation ID.
There is no capture, retry refresh, expiry task or retained copy for rollback to strand.

* Firestore [TTL is asynchronous](../../adr/0008-recurring-batch-voices.md).
  [Version retention on omi-uc1](2026-12-10-batch-cleanup-deletes-receipts.md) alone can last
  seven days after deletion. [Backups](../../runbooks/support-operator-cli.md) expire independently.
  A read cutoff cannot bound all copies to seven days from first capture.
* Redis `SET NX EX` protects a live key against refresh. After loss or expiry the next retry can
  create it again. There is no verified cleanup and retained-copy deadline for this deployment.
  The existing signup claims in `database/summary_ready_push_claims.py` also last 30 days and
  serve a different purpose. Do not write canary data into them.
* Any future collection needs a proven first-capture deadline that survives retries, restores and
  code removal. Only actual percentage-only keeps at the approved 5% would qualify. Do not infer
  eligibility from an aggregate label or reconstruct membership from user data.

## Coverage before counting

Use read-only production GMP. Record UTC start and end, the active revisions and aggregate counts.
Start at the latest time all four services ran the instrumented build and the same approved setting.
Confirm every traffic-bearing revision throughout both the measurement and comparison windows has
exactly the approved 25 fixed tags and only `pct:5`. Restart on a change. A wildcard, a different
percentage, extra entries or unknown history invalidates the comparison. Fixed tags win overlap.
`percent` can also occur under other settings, including a wildcard paired with a percentage.

The deploy action selects `cloud_run_gmp_sidecar.yaml` for backend, `cloud_run_gmp_backend_sync.yaml`
for sync, `cloud_run_gmp_sync.yaml` for backfill and `cloud_run_gmp_backend_integration.yaml` for
integration. All four allow the three families at 120 s intervals. Allowlisting alone cannot prove
a scrape. Check these across the entire window at each scrape, including the prior-day baseline.

```promql
sum by (namespace) (up{cluster="__run__",job="omi-cloud-run-application-metrics",namespace=~"backend|backend-sync|backend-sync-backfill|backend-integration"})
```

```promql
count by (namespace) (
  (up{cluster="__run__",job="omi-cloud-run-application-metrics",namespace=~"backend|backend-sync|backend-sync-backfill|backend-integration"} == 1)
  unless on (project_id, location, cluster, namespace, job, instance)
  (count by (project_id, location, cluster, namespace, job, instance) (
    {cluster="__run__",job="omi-cloud-run-application-metrics",__name__=~"omi_sync_(bridge_kept_source|custody_cohort_signals|custody_telemetry_errors)_total"}
  ) == 24)
)
```

Expect all active instances up and no unmatched targets (3 admissions + 4 cohorts × 5 signals +
1 loss counter). Cross-check traffic and instance history for targets missing from both sides,
scale-to-zero periods and short-lived workers. Check actual sample timestamps for gaps hidden by
lookback. Require zero loss on every target, including the first sample. If a counter was already
positive, use a fresh verified window on healthy targets. A registry failure can also emit the
static warning `event=sync_custody_telemetry outcome=unknown`. Any loss, unmatched target, unknown
emitter, incomplete interval or missing series means **UNKNOWN**. Never fill gaps with zero.

```promql
max by (namespace) (max_over_time(omi_sync_custody_telemetry_errors_total{cluster="__run__",namespace=~"backend|backend-sync|backend-sync-backfill|backend-integration"}[60m]))
```

## Volume and the clean hour

Use the exact `&keeps` expression in [the PromQL fixtures](../../../tests/promql/sync_custody_keep.test.yml).
Replace all three `[60m]` ranges with the verified duration since serve, evaluated at its end.
Require at least 500 observed increments. Per-target max minus min on reset-free counters gives a
lower bound. It drops reset series and misses events before first and after last samples. An
extrapolated `increase` crossing 500 cannot certify the threshold. For context repeat with
`fixed_tag` and `wildcard` separately. Never add those to the threshold.

For a continuous 60 minutes within that interval, compare `percent` with `other` and repeat at
the same UTC hour one day earlier (or append `offset 1d` after each range). Require the same
configuration and full coverage for the baseline. These are estimates of cohort activity.

```promql
sum by (cohort, signal) (increase(omi_sync_custody_cohort_signals_total{cluster="__run__",namespace=~"backend|backend-sync|backend-sync-backfill|backend-integration",cohort=~"percent|other"}[60m]))
```

| Check | Denominator and interpretation |
|---|---|
| Summaries | Divide rewrites by first writes plus rewrites. Late updates are legitimate. Duplicate publication per keep is unknown. |
| Settled Home | Use the fixture's `&hidden` query for hidden / (visible + hidden) at first manual-end settlement. Investigate any hidden event. Other settlements, duplicate cards and feed faults remain unknown. |
| Signup pushes | Only successful sends after conversation and slot claims increment `summary_ready_push_sent`. An `already_sent` pass can follow a failed delivery. The production `notifications-job` lacks this cohort setting and the four service scrapes do not cover that job. No valid cohort denominator or duplicate-delivery count exists. |
| Tasks and exports | Identity reuse and age skips cannot establish distinct task creations or successful exports. Both cohort denominators are missing. |
| Follow-ups | Outcome counts mix attempts and discovery skips. There is no attributed attempt or error series for kept sources. |

For fleet context only, repeat this breakdown at the comparison time. Check each family is actually
scraped. Compare like outcomes within each family. Task refresh skips and follow-up scheduling
pushes have different meanings from duplicate tasks and user notifications.

```promql
sum by (outcome, path, push) (increase(omi_batch_pipeline_projection_followup_outcomes_total{cluster="__run__"}[60m]))
```

Run separately with `omi_batch_pipeline_followup_push_total`, `omi_action_item_identity_total`,
`omi_action_item_refresh_total`, `omi_task_auto_export_skipped_total` and `omi_home_feed_requests_total`.

Report missing or zero denominators as **UNKNOWN**. Membership cannot attribute an event to a keep.
A clean hour requires positive coverage for every check, including duplicate outcomes, successful
exports, all settlements, Home faults and follow-up errors. These signals alone cannot pass it.
Pipeline owns acceptance.
