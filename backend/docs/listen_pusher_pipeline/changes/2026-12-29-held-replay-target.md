# Held replay target checks

[Held audio replay](../sync-and-recovery.md#held-audio-replay-acknowledgement) requires an eligible target at
preparation and commit. Refuse malformed or foreign claims, excluded spans, backfill exclusions, transfer
and pending or completed erasure even if the recording flag changes. A pending builder pass alone is allowed.
The refusal leaves the conversation, receipts, allowance and held state intact.

## Retry and read budget

After a refusal, recheck the submitted jobs and privacy fences in a separate transaction. Patch only the
retry time on unchanged held jobs, once per window. A write failure can cause an earlier retry.
The manifest accepts numeric marks up to a minute ahead for clock skew. It uses the last owned row read
as the cursor. Only a full page with all owned jobs deferred can trigger another query. Stop at eight
raw pages per request. Older clients can stop there until marks expire, and repeated deferrals may delay
later work. No conversation lookups are added to listing.

At page size 100 the Go reader can scan up to 800 job rows per request. Python can read those rows twice
(query and transactional validation). The elected timeliness sampler runs one hourly single-field range
query on recent marks. It reads at most 513 job rows per attempt, or 12,312 per day with a stable leader.
Leadership changes can add attempts. The sampler writes nothing. A capped or failed sample suppresses
the count, oldest capture age and observation time. Expired marks are outside the sample even if still held.

## Rollout and verification

Deploy the reader to every apid pod before enabling the writer through the backend release. No new flag.
Verify the refusal counter by reason, sample freshness and scan limit after rollout. Investigate any
increase in the scan limit or capped sample counter the same day. The warning uses a rolling day of
refused requests including retries. For rollback, withdraw the writer first and keep readers through
the remaining retry window.
Go list metrics use `omi_held_replay_…` and Python uses `omi_sync_held_replay_…` for the same measures. Dashboards and checks must read both.

[Emulator tests](../../../tests/integration/test_held_rejoin_emulator.py) exercise concurrent writes,
receipt retries, the phone request sequence and complete sample publication.
[Manifest tests](../../../tests/unit/test_held_local_replay.py) share paging cases with apid.
