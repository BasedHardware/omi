# Batch vendor audio by language bucket

The vendor attempt recorder exports `omi_batch_pipeline_vendor_attempt_audio_seconds_by_bucket_total`
alongside the existing audio-seconds counter. The new counter groups audio by the vendor that
handled the attempt, the admitted language bucket, and the admitted provider reason. Only positive
audio durations contribute. The sync GMP profiles already retain the counter through the batch
metric prefix. This has no rollout flag.

The [vendor route contract](../../../utils/batch_pipeline/vendor_route_contracts.py) defines the
metric names. The provider-stage and route contract tests exercise settlement and label values.
