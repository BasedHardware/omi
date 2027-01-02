# Observe late batch upload decisions

[Batch projection](../../../utils/batch_pipeline/projection.py) marks a non-record
upload when its result is late by the merge watermark and has a single projection
part. This includes desktop and mobile uploads. Under live dedupe, count an
acknowledged decision for a single speech line against a batch-live recording.
The observation never controls assignment, the post-commit wake or completion.

The Prometheus counter omi_sync_late_upload_decisions_total is local to each
reporting worker. Its only label is result. repeat means no speech survived
existing filters. A lost commit response, process exit or missed scrape can
leave a decision unobserved. A receipt can contain multiple units.

For kept speech, require an exact token prefix or suffix of a single known
landed scope. Case and punctuation matter. Skip more than 64 stored lines or
three matching lines. Each side is limited to 4096 characters and 256 tokens.
The first applicable observation wins. The filler check strips ASCII punctuation
only, so a Unicode ellipsis can make a filler count as a substantive token.

- kept_no_link means neither bound nor stamp_overridden proved the chosen target.
- kept_multiple_speakers means several known live speakers.
- kept_too_short means fewer than eight words or four distinct non-fillers.
- kept_clock means a missing or mismatched outer edge (over 100 ms).
- kept_no_proof means the fresh assignment frame check did not cover the line.
- kept_other means that check found coverage but the speech still survived.

Neither kept_no_link nor kept_no_proof explains why speech was retained.
Other target selection or receipt checks may have succeeded. The repeat and
kept_* groups have different inclusion rules and cannot yield a repeat rate.
The watermark and projection revision do not establish completion, so this
counter is not a census of finished recordings.
No extra database reads or persistent fields. See the [counter tests](../../../tests/unit/test_batch_pipeline_late_upload_counter.py).
