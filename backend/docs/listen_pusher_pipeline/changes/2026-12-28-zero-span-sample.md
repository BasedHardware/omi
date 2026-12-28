# Measure live transcript coverage on uploads with no detected speech

The Go upload edge samples 5% of ordinary platform-funded vendor pieces with zero
speech spans. Positive spans below the sending minimum stay out. This observation
cannot change the skip, add a transcription request or keep audio. It submits
only the owner, optional conversation, language bucket and capture interval to a
background worker with no waiting queue. No identifiers or text enter the counters.

The Omi flag `batch_zero_span_sample` defaults to sampling. Make the rule inactive
to stop new reads. Ordinary sync traffic refreshes the flag cache. The observer never
refreshes it. A failed refresh retains the last known rule. A cold or absent rule
uses the open default. A read already started can finish. No lookup is retried.
Quota uses one shared daily Redis key, never an
owner key. 10,000 slots per UTC day at five documents each cap reads at 50,000.
Each slot covers the owner, account deletion, legal hold, one conversation and
its tombstone in a read-only snapshot. Named uploads read the target directly.
Otherwise, use the latest conversation starting before the piece ends on the
owner's existing descending started_at index. This can miss an earlier overlap.
Unreadable and offloaded transcripts cannot contribute. There are no part reads.

Sum daily increases across processes for each language. For a fully observed
5% sample, multiply `omi_batch_pipeline_zero_span_sample_total{outcome="matched"}` by 20
to estimate pieces. Multiply `omi_batch_pipeline_zero_span_sample_seconds_total` by 20
and divide by 60 for minutes. The `matched` kind measures entire matching pieces.
The `uncovered` kind subtracts the union of genuine live line intervals clipped
to each piece. Gaps can include silence. Overlapping uploads and retries can count
the same time twice. Check quota, unavailable, disabled, busy, invalid and
excluded outcomes before extrapolating. Missing samples may be systematically
different. Increasing SAMPLE_RATE does not raise the shared read limit.
