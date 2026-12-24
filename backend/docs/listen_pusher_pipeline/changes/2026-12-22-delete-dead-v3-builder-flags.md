# Delete four dead v3 builder flags

`stage_queues`, `manual_end_landing_wake`, `outline_keep_stored` and `outline_context_on_demand` leave the code
(SCA-3682; `omi-knowledge-base/KILLED-EXPERIMENTS.md`: K-065, K-068). Read in the production flag store on
2026-12-22: the first two rules are inactive. The two outline rules are active, but the code reads them only under
`OMI_V3_OUTLINE_POLICY=off`, and production sets `key_np`.

## What is gone

- `stage_queues`: the hand-off table, the background summary and memory hand-offs, the sweep's summary task and
  `omi_conversations_v3_stage_handoffs_total`. A builder task writes the summaries it owes with their memories.
- `manual_end_landing_wake`: `finish_landing.py`, its Redis hint, the `finish_landed_at` payload field and the
  `omi_conversations_v3_finish_landing_*` metrics. A held End waits for its timed wake (`self_hold`) or the
  ordinary wake of the text that lands.
- `outline_keep_stored` and `outline_context_on_demand`: their branches of the `OMI_V3_OUTLINE_POLICY=off` path.
  Under that kill switch the background is read on every pass and only visited stretches are stored.
  The served `key` policies already keep stored outlines and look them up by what was said.

## Kept on purpose

- `conversations-v3-user` and its fallback to the builder queue: every user End uses it, flag or not.
- `enqueue_summary` (a deferred conversation a person opened) and `enqueue_memory` (a speaker relabel), the
  summary and memory task routes, the memory sweep and all four Cloud Tasks queues.
- The four flag store documents: an earlier revision still reads them after a rollback.
