# Pending audio detail reads have four seconds

SCA-9535 gives the [pending audio card](../conversations-v3.md#recording-derived-conversations-v3)
four seconds across all reads when the phone polls by ID. A 2.5 s lookup can now return the
Transcribing row. Failed reads return 503 with `Retry-After: 2` so the phone can keep the cached row.
Home keeps its 1.5 s timeout per read. The existing `pending_audio_card` flag controls rollout.

`test_reliability_experiment_pending_audio_card.py` covers slow polls, deadline failures and successful
empty lookups. SCA-9549 tracks the first 24 hours of serving.
