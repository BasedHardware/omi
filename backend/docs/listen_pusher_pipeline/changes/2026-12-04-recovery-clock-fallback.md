# Recovery admits stale sessions that never recorded a speech clock

About 1.39M `in_progress` conversations (run-2026-12-03-backend-queues §7) are permanently refused
by `recovery_admission_refusal`: they carry no `finished_at`, `last_speech_at`, or `recorded_end`,
so every sweep and every `stuck_backfill` plan classified them `refused_no_finished_at`. The same
sessions' document revisions keep refreshing only while a writer is alive — an abandoned row's
`update_time` stops moving, which is exactly the staleness evidence the refusal was missing.

Changed, with no flag and the one-attempt policy (`has_job` refuses on any `finalization_job_id`)
unchanged:

- New `recovery_stale_clock(uid, conversation)` returns the speech clock when the session recorded
  one, else the freshest durable stamp the row carries (`updated_at`, then `created_at`). This is
  the freshest-clock rule SCA-6640 applied to pending-bridge target staleness.
- `recovery_admission_refusal`, the quiet-check deadline inside the admission transaction, and the
  self-heal sweep's per-row staleness call all use it. A session that is still being written is
  fresh because `updated_at` is the document revision on reader-built dicts.
- Reader-built dicts now reach every admission path: the intent transaction, the self-heal scan,
  and `stuck_backfill` snapshots all build rows through `document_data_with_revision`, and the
  backfill field select covers the full timing set so plan classification matches the fence.
- `scripts/selfheal_census.py` (ro-prod, REST, aggregates only) samples `in_progress` rows and
  buckets them by first refusal reason, and reports the deployed selfheal Cloud Run Job's
  `SELFHEAL_*` env. It is the pre-rollout verification the drain plan in SCA-6701 gates on.

The 1.39M-row backlog does not drain through `SELFHEAL_MODE=heal` alone — at 10 admissions per tick
that is a years-long rotation. The drain plan lives on the issue: census first, then a bounded,
budget-capped `stuck_backfill` run for the no-content cohort and paced admission for the rest.

Evidence: `tests/unit/test_selfheal_recovery.py` (admit on stale `updated_at`, refuse while fresh,
`created_at` fallback, still `no_finished_at` with no clock at all).
