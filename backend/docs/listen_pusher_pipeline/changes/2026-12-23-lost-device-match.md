## Reopen uploads after unrelated deletions

[Lost device matches](../conversation-lifecycle.md#lost-device-matches) can publish
when every relevant deletion excludes the recording. The existing five-minute
clock allowance and 25-day retention cutoff still apply. An undated deletion
or more than 64 retained markers keeps the upload hidden. There is no new flag
or backfill. Older workers ignore the added timestamps.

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
