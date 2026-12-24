## Reopen uploads after unrelated deletions

[Lost device matches](../conversation-lifecycle.md#lost-device-matches) can publish
when every relevant deletion excludes the recording. The existing five-minute
clock allowance and 25-day retention cutoff still apply. An undated deletion
or more than 64 retained markers keeps the upload hidden. There is no new flag
or backfill. Older workers ignore the added timestamps.

Go Batch checks deletion records inside the transaction that would publish a
reopened upload. New conversation tombstones include `started_at` and mark
`has_merged_sources` when the survivor may hide an earlier donor, including the
result of a manual merge. A null start
keeps the text hidden. Only a legacy record without that field can use
`created_at` more than one hour after capture end. With an exact start, both
it and `created_at` must be strictly later than capture end, because the first
server audio can move a live start later. Both paths require a valid creation time.
For older records the same transaction also checks for a conversation with
`sync_merged_into` pointing to the deleted ID. Such a redirect blocks recovery
until cleanup writes the donor's own deletion record and removes the redirect.

`TestLostMatchDeletionWindow` exercises publication and refusal on retries.
`TestLostMatchRequiresCompleteDeletionPage` checks the read limit.

The December 23, 2026 sample used 25 daily windows of 1,000 conversation
records each. Of 14,080 records with `recording=true`, creation trailed
start by 121.22 seconds at p99 and 1,649.94 seconds at most. One hour leaves
more than twice the largest observed delay. This is an empirical margin.
`TestLostMatchMergedThenDeleted` also checks the interval before the donor
receives its deletion marker.

`TestLostMatchLegacySurvivorDuringCleanup` covers an older survivor with no
merge flag. The worker checks retained redirects in groups of 30 deleted IDs,
at most three additional lookups for 64 legacy records.
