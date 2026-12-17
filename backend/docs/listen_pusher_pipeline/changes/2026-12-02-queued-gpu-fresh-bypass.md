# Fresh native recordings during a GPU backlog

Native GPU intake uses a 30-minute fresh service window from the verified
recording finish. Newly admitted, fully sealed, canonical single-unit
recordings also get fresh merge membership in that window. Multi-unit and
partial recordings retain their existing merge-membership rollout.
`RECORD_INTAKE_EXTENDED_FRESH_ENABLED=false` restores the prior intake window.

When a due GPU head is still queued and the normal after-wait attempt hits the
projection depth cap, the transactional fresh gate can commit a later ready
fresh result. The gate checks the head and projection depth inside the same
transaction. If the projection watermark advances below the cap, the next
drain resumes the normal order. The default-on
`BATCH_PIPELINE_MERGE_QUEUED_GPU_FRESH_BYPASS_ENABLED` controls this retry.

[Ordering contract](../../batch-pipeline-serving.md#fresh-first-merge-and-gpu-priority) ·
[SCA-6173](https://multica.ai/issues/SCA-6173)
