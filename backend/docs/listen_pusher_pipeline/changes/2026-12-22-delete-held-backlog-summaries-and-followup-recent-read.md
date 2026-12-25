# Delete the held-backlog summary pilot and the follow-up read of recent commits

Two killed experiments leave the code (`omi-knowledge-base/KILLED-EXPERIMENTS.md`: K-066, K-067). Both rules
were inactive in the flag store when this was written: `held_backlog_summaries` (killed 2026-12-15, rule
version 271) and `batch_followup_recent_read` (rolled back 2026-12-07, version 232).

## What is gone

- `held_backlog_summaries`: `config/held_backlog.py`, `utils/enrichment/held_backlog.py`, the outbox marker
  `held_backlog_capture` and its claim-time charge, `ProcessingTrigger.HELD_BACKLOG_SUMMARY` with its
  context variable, the bounded-output branches of the notes and discard calls, and the
  `omi_held_backlog_summary_*` counters. A parked row now stays parked on every path.
- `batch_followup_recent_read`: `utils/batch_pipeline/projection_followup_recent.py`, the recent queue of
  `ProjectionFollowups`, `Serving.tick_followup_recent` and its supervisor loop, and the
  `omi_batch_pipeline_followup_recent_*` metrics. `source="recent"` no longer appears on the follow-up
  outcome and `text_to_closed` metrics.

## Kept on purpose

- The stored trigger string `held_backlog_summary` stays in `DECISION_TRIGGERS` and `REPROCESS_TRIGGERS`,
  because the pilot spent $19 of its $20 ceiling and those conversations carry it in `relevance_decision`.
- The Firestore documents `held_summary_credits/*` and any `held_backlog_capture` field already on an
  outbox row are untouched; nothing reads them now.

## Switches

None. Nothing is on. The two flag-store rules can be deleted from `omi_flags` by their writer after this
ships.
