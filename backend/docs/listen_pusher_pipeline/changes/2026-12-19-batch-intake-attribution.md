# Distinguishing Python intake after the Go cohort check

SCA-9678 adds observations to the existing [batch intake and handoff](2026-12-09-go-batch-external-ramp.md).
No flag, routing decision, retry, ownership fence, or response changes.

- `omi_batch_pipeline_go_native_record_ineligible_total{reason}` counts the first gate for
  each `ineligible` outcome. Profile distrust takes precedence over a server-batch marker.
  Otherwise `server_batch_only_auto` identifies an auto, multi or blank snapshot language and
  `server_batch_only_declared` identifies the remaining declarations. The marker alone cannot
  establish that a profile was distrusted or that audio was classified.
- `omi_batch_pipeline_go_native_record_skipped_total{stage}` counts sealed attempts that miss
  the cohort at the caller (`caller`) or on entry to the route (`recheck`). Neither reaches the
  native outcome counter. These are attempts before staging, so a retry may count again.
- `omi_batch_rollout_intake_total` retains engine, outcome, reason and serving revision.
  Only Python `ok` with reason `other` has a nonempty `refusal_cause`. The values are
  `readiness`, `grant_expired` (cohort recheck failed), `transport`, `prior_custody`,
  `pin_state`, `coalescing_receipt`, `account_policy` (including owner settings, funding,
  legacy mode or authority writer), and `other` (no typed cause). The original reason
  takes precedence. An unsuccessful handoff alone never counts as a Python receipt.

After rollout, compare 30-minute increases on revisions serving the change. Group native
declines by reason and skips by stage on backend-integration. On backend-sync, group Python
`ok/other` by refusal_cause. Old revisions lack the label. Summing by engine and outcome
still counts each receipt once, including replays.
