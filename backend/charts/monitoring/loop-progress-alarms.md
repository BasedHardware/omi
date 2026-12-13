# Loop progress alarms (SCA-7910)

Rules in [`alerts/loop-progress.json`](alerts/loop-progress.json), group `Loop progress`, all on the
`gmp-cloud-run` (Google Managed Prometheus) datasource. They exist because on 2026-12-09 the
GPU-to-vendor overflow pump moved nothing from 14:50Z to 23:13Z and no rule fired, and because
`event=batch_cleanup outcome=retry exception_type=KeyError` logged about 14 times an hour from
2026-12-02 with no rule reading it.

| UID | Fires when | Tier |
| --- | --- | --- |
| `omi-batch-overflow-pump-stalled` | No overflow move in 5m, at least 8 vendor slots free for all of those 5m, and the GPU ring holds 500+ deep or 300+ fresh admissible units; for 2m | page |
| `omi-scan-loop-no-progress` | A loop's rows stayed in its scan or errored in the last 10m and its last progress is older than 10m; for 5m | agent |
| `omi-scan-loop-pass-stale` | A pass timestamp is older than 30m or an expected Integration scan has no pass sample for 30m, pending 5m | agent |
| `omi-error-loop-repeating` | One `(namespace, job, event, exception_type)` pair appears in at least 11 of the last 12 five-minute buckets; for 5m | agent |

## Overflow pump stall

Inputs: `omi_batch_pipeline_vendor_overflow_diverted_total` and
`omi_batch_pipeline_vendor_in_flight{,_limit}` from Cloud Run `backend-integration` (where the
pump runs), and `omi_batch_pipeline_admissible_ready_units{priority}` from the GKE
`batch-pipeline-worker`. The age gauges are not used: they are pinned by month-old rows.

The diverted counter reaches GMP 5 to 8 minutes after the move, so a 5-minute window fires
about 13 minutes after the last real move. A 10-minute window fired at 18 minutes in the replay.
The counter's children are created at zero on import, so a new instance's first move counts.

Backtest (ro-prod GMP, one-minute replay of the committed expression, 2026-12-02 23:45Z to
2026-12-09 23:45Z): one episode, 12-09 15:03Z to 22:58Z. Nearest miss: 12-03 15:28Z for one
minute when the deep backlog threshold is 250 or the pending period is 1m.

Response: read `event=batch_vendor_overflow_pump` lines in backend-integration. Every pass at
`rows_scanned=100 moved=0 settled=0` is the stall; `event=batch_vendor_overflow_move outcome=error
exception_type=...` names why the head rows cannot move. `BATCH_VENDOR_OVERFLOW_ENABLED=false`
stops the pump; units then wait for the GPU.

## Scan-loop rules

Read the per-loop metrics from the shared guarded-scan helper (SCA-7909):
`omi_scan_loop_rows_total{loop,outcome=progressed|stayed|error}`,
`omi_scan_loop_last_progress_timestamp_seconds{loop}` and
`omi_scan_loop_last_pass_timestamp_seconds{loop}`. They ship with the helper; until a backend deploy
exports them the rules have no data and stay OK. They cannot be backtested, so they start at agent tier.
The helper also exports `omi_scan_loop_saturated_passes_total{loop}`: a paging pass that ended with due
rows it did not read. No rule reads it yet; it is the signal a page-tier no-progress rule needs.

### Missing pass samples

The stale rule keeps the age check for reporting loops. For missing samples it checks each of
`artifact_cleanup`, `staging_reaper`, `batch_lease_recovery` and `batch_retry_recovery` separately on
Cloud Run `backend-integration`. Each runs during periodic maintenance even with no rows. A pass
from another service or a different loop cannot satisfy that obligation. One fresh replica suffices.

The missing branch requires both of these signals from Integration.

- A recent `omi_batch_leader_lease_total{role="upload_coalescing_scan",outcome="attempt"}`
  sample. The serving supervisor starts this independent sibling only with
  `BATCH_PIPELINE_SERVING_ENABLED=true`. Even an empty upload scan attempts its strict lease.
- A last-progress gauge sample on a supervisor instance within 10 minutes, and one from
  Integration 30–40 minutes ago. GuardedScan initializes it before a first pass. This keeps
  earlier releases, a rollback, and the first 30 minutes of rollout quiet.

Each missing loop contributes 1801 to the existing >1800 threshold, preserving its `loop` label
and five-minute pending period. This value flags absence and does not measure elapsed time.
Check the revision, scrape and `event=scan_loop_pass` logs before restarting a driver. A loss of
the entire supervisor or scrape, including the independent signals, is covered by
`omi-scrape-backend-integration` (SCA-8627): a whole-namespace scrape outage is separate from a
missing pass, and this rule cannot see it.
Do not infer a schedule from imports or from past activity. The overflow pump can skip a scan
when disabled or out of slots, and optional workers and Scheduler jobs have separate controls.
The pump page still requires waiting work and spare capacity. Remove a loop from the query
and the test roster before making it optional. Add a loop only with a verified periodic driver,
an enablement signal and a replay at its slowest supported cadence.

Replay with `PROMTOOL_BIN=/path/to/promtool bash test.sh tests/unit/test_loop_progress_alerts.py`
from `backend/`. The fixture executes the exported query, threshold and pending period. After
#27993 serves, Release should verify both signals and the four pass labels before provisioning
through SCA-8568. Confirm the rule stays at agent tier with `omi-tier-silent` and check the
individual alert instances in Grafana. Roll back only this change by restoring the prior query
and annotations in both exports and reprovisioning.

### No progress

A replay of the no-progress condition on the pump's own pass log lines (stayed = scanned minus
moved minus settled) fires 39% of the week: rows of privacy-blocked owners stay in the scan
through every quiet night. Requiring 500 or more stayed rows in 10 minutes cut that to 4.6%,
almost all of it the 12-09 stall. Promotion to page needs 7 days of the real series and a
condition that separates a saturated scan from a few permanently stuck rows.

## Error loop

Input: `omi_log_exception_events_total{event,exception_type}`
(`backend/utils/observability/exception_events.py`), counted from every WARNING+ log record whose
format string has a literal `event=<name>` and an `exception_type=`. Processes that import
`utils.metrics` export it (Cloud Run backend, backend-sync, backend-sync-backfill,
backend-integration; GKE backend-listen and pusher). The GKE batch-pipeline-worker serves its own
registry; its health server installs the counter and registers it there (SCA-8084). A new series' first increment is not seen by `increase()`, which
does not matter for a loop.

The rule ships at agent tier. Its backtest on Cloud Logging is on SCA-7910 and lists every pair
it would have fired on; SCA-8084 triaged each standing pair. Expected waits live in
`charts/monitoring/error-loop-expected.json`, each with a one-line reason: `types` are excluded on
the selector (`exception_type!~"..."`), `pairs` by `unless on (event, exception_type)`. The
expression is derived from that file; `tests/unit/test_loop_progress_alerts.py` fails on drift and
prints the expression to paste into `alerts/loop-progress.json`, `alert-rules.json` and
`gmp-query-migration-inventory.json`. Every other standing pair has an open issue, recorded on
SCA-8084. Rollback for one entry: remove it and regenerate; the alarm covers that pair again.

The counter skips INFO lines, so INFO-level `exception_type=` lines (most of `batch_final_pass`,
`batch_projection_phase`, `sync_assignment_timing`) never reach the rule.

The scheduled `error-class-alerts-sweep` does not cover this case: it fires on a new class at
20 or more an hour, or a surge of 5 times its 7-day baseline, so a steady loop of 14 an hour never
fires.

## Deploy and rollback

Rules reach prod Grafana only when someone dispatches `grafana_dashboard_provisioning.yml` from
`main` with `environment=prod`, `alert_scope=all` and `scope=full`. The run needs prod
Environment approval. It runs `provision_monitoring_alerts.py --apply`, which backs up the live
rules (run artifact), upserts every rule in `alert-rules.json` by UID and reads them back. Run
`provision_monitoring_alerts.py` without `--apply` first to read drift.

Rollback: set `isPaused: true` on the rule in both `alerts/loop-progress.json` and
`alert-rules.json`, and dispatch again; or pause it in the Grafana UI and export it before the
next import. The importer never deletes a live rule. Removing the counter is a revert of its
module and the one `install()` call in `utils/metrics.py`.
