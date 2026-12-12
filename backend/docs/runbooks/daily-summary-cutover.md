# Daily-summary cadence and recipient reads

`notifications-job` selects only owners whose `daily_summary_enabled == True`,
`daily_summary_hour_local == H`, and `time_zone IN chunk` match the local hour
computed from one UTC instant and tzdata. The composite is
`DAILY_SUMMARY_RECIPIENTS_QUERY` in `database/firestore_index_registry.py`.
No new index or user-data backfill is required for the cadence change.

The production Scheduler manifest previously declared `*/1 * * * *`, even
though the backend guide called the job hourly. The managed trigger now fires
at `*/15 * * * *`: **96 scheduled executions/day**. Quarter-hour ticks cover
local HH:00 in quarter-/half-hour-offset zones; hourly UTC ticks could be up
to 45 minutes late. Extra ticks also resume budget-deferred work. The minute
schedule was 1,440 nominal executions/day; the incident's Monitoring metric
reported 45,755 successes/30 days (1,525/day). That excess is not explained by
task retries and should be compared with Scheduler/audit execution counts.

## Delivery and bounded catch-up

- Recipient queries read due user documents without traversing FCM tokens.
  They retain the legacy token from that selected document; deferred lookup
  reads only the token subcollection, including when the legacy field is absent.
  Tokens are resolved only after the per-user/day lock, existing-record and
  usable-conversation guards succeed, before generation/persistence. Token
  lookup failure releases the lock and leaves no undeliverable stored record.
  Tokenless owners still get a recap and webhook.
- One expiring Redis value holds the last admitted UTC tick and an ordered
  queue of unfinished cohorts. Save both together before the first query.
  Cold starts admit the current local hours. Subsequent runs admit each
  timezone when its local hour changes, including missed quarter-hour ticks
  within the two-hour window. A preference change after selection takes
  effect at the next matching hour. Morning delivery still summarizes the
  previous local day, using the original due instant across retries.
- A cohort keeps its original UTC instant and unfinished indexed partitions
  (hour and up to 30 timezones). Each partition saves its next UID as an
  inclusive lower bound. If the UID disappears, resume with its successor.
  Successful partitions leave the queue. Failed reads stay pending. A
  legacy cursor gets one rotated walk because its completed prefix is unknown.
- A query failure propagates to the cohort coordinator and retains the cursor.
  Failed/timed-out recipients also retain the original cohort across local-hour
  boundaries, even after later batches checkpoint progress. Generation errors
  release the owned day lock. Failed pushes retain a delivery-retry marker:
  retry the stored recap without regenerating it, while ordinary repeat ticks
  still suppress the push. Zero successful FCM sends count as a failed push;
  any FCM-accepted device send completes it to avoid repushing that notification.
  Timeouts before confirmed push handling are uncertain delivery outcomes and
  retry the saved recap. An in-process acknowledgement and a metadata-only
  `notification_delivery_completed` receipt are recorded before backfill/webhook
  work. Later errors/timeouts clear the push-retry flag; a late abandoned worker's
  persisted receipt overrides even a stale cursor's true flag. Tokenless skips
  also complete push handling. This adds one receipt write per completed attempt.
  Delivery retries choose **at-least-once attempts for uncertain outcomes** over
  at-most-once attempts that could silently lose a recap. A crash or failed
  receipt write after FCM accepts the send can still cause a duplicate on retry.
  FCM acknowledgement does not prove device receipt; this is neither an
  exactly-once guarantee nor an unconditional retry queue through Redis outages.
  Each recipient has one retry. While new recipients remain, retries can
  use at most half a full batch unless the tail needs fewer slots.
  Successful timezone chunks still run. The run lock prevents concurrent
  notification sweeps; the per-user/day lock and durable existing-record check
  prevent repeat generation/push on subsequent ticks. Existing backfill creates
  historical records without sending historical pushes.
- All cohorts share the existing 480-second job budget and abandoned-worker
  cutoff. Each gets one query or eight-user batch per turn. The next turn is
  saved after every batch, including the last batch in a partition. The
  original two-hour age limit applies even when Redis renews the key.
  An unlocked sweep or failed checkpoint read can serve the current hour
  without consuming retries or writing the queue. Redis outages and
  persistent overload can still lose work. Check recap
  generation and delivery receipts independently of job exit status.
- Rollback to the previous image resumes current-hour selection immediately.
  Its cursor reader ignores the queue and admission fields. It clears or
  replaces the key on its first pass, losing historical tails and outstanding
  retries. Existing day locks and receipts still apply. Prefer fixing forward.
  Since-last recovery uses the normal capped window. Calendar-day recovery
  retains its existing backfill caps and sends no historical pushes.

## Deploy after review

1. Merge through a PR with a merge commit. Dispatch
   `.github/workflows/gcp_notifications_job.yml` with `environment=prod` and
   `branch=<reviewed immutable merge SHA>`. It verifies Firestore index
   readiness, builds/smokes/pushes the notifications image, deploys the exact
   seven-character source SHA tag, then applies and checks **only**
   `notifications-job-scheduler-trigger` from the checked-out manifest.
2. Verify the deployed image/source SHA and a scoped GET-only check:
   `backend/scripts/scheduler_reconcile.py --environment prod --project
   based-hardware --check --jobs notifications-job-scheduler-trigger`.
   The trigger is an existing managed resource, not `lifecycle: planned`.
   The owner workflow cannot reconcile unrelated Scheduler entries.
   The trigger's OAuth identity is the dedicated
   `notifications-job-scheduler@` account (`roles/run.invoker` on
   `notifications-job` only). The workflow identity `omi-gha-notif-job-prod@`
   holds `roles/iam.serviceAccountUser` on that account and the custom
   `omiCiSchedulerJobUpdater` role (get/list/update only); without both, the
   reconcile step's PATCH returns 403 (2026-10-03).
3. The existing `.github/workflows/gcp_scheduler_reconcile.yml` also checks
   the full main manifest; production reconciliation requires its approval
   and typed confirmation. It is unnecessary for the scoped job shipment.
   Its full check resolves secret headers; a secret-free agent tier cannot
   complete that check. Use the scoped check above for this trigger.

## Verify cost and delivery

Watch `run.googleapis.com/job/completed_execution_count` for this job over a
complete UTC day (target about 96, plus explicitly identified extra triggers),
Scheduler attempt counts, and `run.googleapis.com/job/completed_task_attempt_count`
by result/attempt. Scheduler is at-least-once; a lock prevents overlap work,
not creation of the Cloud Run execution.

Aggregate these content-free log lines by Cloud Run execution:

- `daily_summary_recipient_reads`: actual returned user-document count,
  query count, `token_docs_read=0` for selection, and partial-query completion.
- `daily_summary_job_summary`: selected recipients, attempted query chunks,
  owner sweeps, failures, timeouts, budget skips and cohort completion. A
  catch-up execution can emit several summaries; do not count lines as executions.
- `daily_summary_delivery_token_read`: owners needing a new recap and token
  count. Tokens are never logged. Token counts are not billed document reads.

For a stable schedule, each local-hour change selects its eligible owners
once. Add empty-query minimums and the cost of re-reading unfinished or
retrying partitions. Compare returned documents per attempt, generations,
timeouts, abandoned cohorts and delivery receipts across equivalent hours.
Token reads track delivery attempts. Generation, conversation, backfill
and webhook reads remain separate. Database-wide read metrics cannot
attribute billed reads to this job.

## Schedule fields

Timezone/preference writes atomically materialize absent enabled/hour defaults
(`True`, `22`), preserving explicit `False` and `0`. The historic one-time
`scripts/backfill_daily_summary_schedule_fields.py` provided the indexed-query
cutover; `DAILY_SUMMARY_SELECTION_MODE` and legacy/shadow selectors have since
been retired. This change requires no production user-document inspection or
mutation.

## Daily recap outage visibility

`071ff86cdc` abandons any saved cohort older than 7200 seconds, regardless of
its health (tradeoff: `FC-failed-resume-renews-its-own-staleness-ttl`). The Oct 3
outage resumed `cohort_utc=2026-10-03T20:03` for six days while one recipient
persistently failed. The underlying token/provider mechanism was not established.

The summary log retains its original fields and appends `cursor_age_seconds`
and `resumed`. Age is measured before age-out, so an abandonment tick retains
the diagnostic age even though its current-cohort pass has `resumed=False`.
The no-label age gauge records that same tick-start observation; a fresh tick
sets it to zero. Recipient counters use only bounded outcomes: selected,
generated, generated_retry, failed, timed_out, skipped_budget, suppressed_existing.
Generation counts current-day records, including generation during a retry;
existing-record suppression excludes backfill records. Generation and failure
can both occur for a recipient when persistence succeeds but delivery fails.
These counters describe cohort passes, not unique owners across multiple ticks.

The notifications production deploy idempotently provisions
`daily_summary_cohort_incomplete` (15-minute aligned rate > 0 for three hours)
and `daily_summary_job_heartbeat_missing` (summary absent for 60 minutes).
The heartbeat expects continuous operation of the 15-minute Scheduler; verify
at least one summary after provisioning. Investigate job errors and Scheduler
state when heartbeat is missing; investigate retry recipients, cohort age,
query errors and budget skips when cohorts stay incomplete. Inspect the
"Daily recaps — generation and delivery job health" row in the Core Features dashboard.
Dashboard ingestion setup and post-deploy checks:
[Cloud Run metrics ingestion](cloud-run-metrics-ingestion.md#notifications-job-metrics).

### Recap generation outcome (core feature signal)

The 2026-10-10 outage (every generation failed with `APIConnectionError` for two
days) was invisible on both existing paths. The `omi_daily_summary_*` Prometheus
counters never left the job: its runtime identity `backend-jobs-runtime` lacks
`roles/monitoring.metricWriter`, so every sidecar export is rejected with
`PermissionDenied` while the execution still succeeds. And
`daily_summary_cohort_incomplete` cannot tell an outage from a healthy day: one
persistently failing recipient keeps every pass `complete=False`, and its
900-second `ALIGN_RATE` window empties whenever two passes log more than 900
seconds apart (26 of 47 gaps on 2026-10-10), resetting the three-hour duration.
It opened one incident, on 2026-10-12 05:44 UTC, emailed to two addresses.

The outcome signal is now log-based and scrape-independent. The job logs
`daily_summary_generated uid=… retry=…` for each current-day recap it persists, beside
the existing `daily_summary_user_failed … reason=… error_type=…`. The production
deploy provisions the `daily_summary_recap_generated` (label `retry`) and
`daily_summary_user_failed` (labels `reason`, `error_type`) log metrics. Grafana reads them through the Cloud
Monitoring datasource as `logging_googleapis_com:user_<metric>`:

- Core Features, top row: generation success over 3 hours,
  `generated / (generated + failed)` without `DailySummaryDeliveryError` (red under 90%);
  recaps generated in 24 hours (red at zero); generation failures over 3 hours; job passes in the last hour (expect 4).
- Alert `omi-daily-recap-generation-failing` (Telegram, `for: 15m`): at least 10
  generation failures in an hour with under half succeeding, or at least 20
  failures in three hours with zero generated. Failures count per cohort pass,
  so one recipient retried every 15 minutes counts up to four per hour.

Grafana alert rules are not imported on merge. Import the committed rule after
the first production notifications deploy creates both metrics. To light the
Prometheus row panels, grant `backend-jobs-runtime` `roles/monitoring.metricWriter`
and confirm collector logs show no `PermissionDenied`.
