## Bound held audio retries (SCA-9994)

Ship the [full-set acknowledgement](../sync-and-recovery.md#held-audio-replay-acknowledgement)
before the mobile client that relies on it. The response schema is unchanged.
A competing settlement can no longer silently acknowledge unlinked jobs.
The existing conversation write runs before the batch transaction. A retry
uses the same conversation identity and deduplicates its transcript.
The client keeps the released standalone session format and uses the complete
batch digest for local storage. Live rejoin offsets retain their group origin.
Standalone creation reads the raw deletion flag and checks the deletion
tombstone once per batch. A refused create leaves the jobs held. Rejoins
verify stored unit membership with one projected read before settlement.
See `backend/tests/unit/test_held_local_replay.py` for the settlement race.

The mobile queue retains prepared work across retries. The operational flag
`mobile-held-replay-backoff-disabled` restores download scheduling while
keeping outstanding claims, rate limits, receipts and frozen commits.
Automatic retries wait one hour and then 24 hours, each with positive jitter,
then 72 hours per attempt. Respect longer server delays even after restart.
Compare 24 hours of held-audio GET bytes and requests per job against aged
unresolved and lost audio.

The optional first-page manifest header `X-Omi-Held-Failures` reports four
comma-separated counts for empty, invalid, quarantined and interrupted attempts,
in that order. Each field accepts one to four ASCII digits. Missing and malformed
samples are ignored. Only the fixed `reason` labels reach
`omi_held_replay_failures_total`. These counts are best effort, subject to
consent and network loss. Use job records for custody and billing readback.
