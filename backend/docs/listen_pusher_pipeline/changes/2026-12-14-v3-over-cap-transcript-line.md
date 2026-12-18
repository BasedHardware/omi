## SCA-9098 · Oversized transcript lines in v3 reconcile

Reconcile keeps a stored transcript line that spans more than two hours in its own
part and continues planning the remaining lines. Published locked cuts retain
their existing ownership.

Batch validates grouped segments against the unit’s decoded audio clock before
admission or storage rebasing. A failed validation uses the existing held
receipt and keeps the source audio available for recovery. The receipt and
`omi_batch_pipeline_projection_timing_holds_total` use `segment_over_cap` or
`transcript_clock` as the reason.

After rollout, check the v3 reconcile error rate and verify that the incident's
error group stays clear for two health ticks.
