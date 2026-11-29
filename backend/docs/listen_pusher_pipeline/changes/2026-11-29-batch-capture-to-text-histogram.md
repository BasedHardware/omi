# 2026-11-29: capture-to-text histogram, split by rollout cohort

## What changed

New histogram `omi_batch_pipeline_capture_to_text_seconds{rollout}`: the end of a batch unit's captured audio
to the commit of its transcript into a conversation. One call after the committed speech assignment in
`utils/batch_pipeline/projection.py`; the logic is in `utils/batch_pipeline/capture_latency.py`. Buckets run
from 5 s to 24 h. Contract: [Conversations v3](../../listen_pusher_pipeline.mdx).

`rollout` is `all`, `some` or `none`: how many of the registered recording-reliability rollouts are on for the
unit's owner, read from the flag store answers the process already holds.

## Why

The wait between speaking and seeing the text had no series: its stamps are on batch job rows only, read by
hand. It is the number the rollouts are meant to move, and nothing could compare it between admitted accounts
and the rest.

## Cost and rollback

No reads or writes are added: the flag answers come from the in-process snapshot. 45 series per instance
(3 label sets times 12 buckets, +Inf, count and sum), exported by the existing `batch_pipeline_.*` keep rule.
Observation is wrapped so it cannot fail the write it follows. Rollback: revert the commit.
