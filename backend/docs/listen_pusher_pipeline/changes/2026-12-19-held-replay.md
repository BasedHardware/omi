## Bound held audio retries (SCA-9994)

Ship the [full-set acknowledgement](../sync-and-recovery.md#held-audio-replay-acknowledgement)
before the mobile client that relies on it. The response schema is unchanged.
A competing settlement can no longer silently acknowledge unlinked jobs.
The existing conversation write runs before the batch transaction. A retry
uses the same conversation identity and deduplicates its transcript.
See `backend/tests/unit/test_held_local_replay.py` for the settlement race.

The mobile queue retains prepared work across retries. The operational flag
`mobile-held-replay-backoff-disabled` restores download scheduling while
keeping outstanding claims, rate limits, receipts and frozen commits.
Require the Activity recovery path before release. Compare 24 hours of
held-audio GET bytes and requests per job against unresolved and lost audio.
