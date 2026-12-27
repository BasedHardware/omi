# People in the refused-upload sample

After a bundle passes deduplication and the daily budget check, the
[measurement worker](2026-12-24-refused-speech.md) offers one count before decoding.
It continues measuring without waiting for the result. All refusal reasons share one
expiring Redis set. An account contributes at most once while its membership survives,
even across phone changes, regrouped files and multiple reasons.

`refused_speech_sample_totals` reports the surviving membership at the time of the
count. Read the latest line once, without adding snapshots or the separate per-phone
statistics. It reports `unknown_accounts` and leaves
`proven_missing_accounts` null because the worker cannot prove loss of every copy.
It never reports an account as complete. Manifest times establish neither ownership
nor matching bytes nor durable storage. Existing speech seconds, including uncertain
clock edges, describe the sampled uploads only. The same file in another bundle can
contribute seconds again. Those seconds never decide the status of an account.

Only a newly admitted sample can trigger a report, starting at ten members and at most once
per ten minutes while the report lock survives. The latest line can stay stale after
the daily cap, a reporting failure or a pause. Losing the set can make a later count
smaller. Expiry ends the count on January 9, 2027 at 00:00 UTC. There is no backfill.

Sampling, unusable clocks, busy workers, deduplication, the shared daily cap and
write failures all leave gaps. A successful bundle claim can suppress retries for
14 days even if membership was skipped or lost. A failed decode leaves membership
intact. Neither the count nor the durations establish audio loss or support a
population estimate. Selection depends on the reason and on upload frequency.

Each process gives the counter one worker without a queue and one private Redis
connection. A busy counter skips the sample. The 100 ms timeouts apply separately to
connection setup and socket operations. A slow or full Redis can prevent a bundle
claim, leave a write unconfirmed or suppress a report after membership was recorded.
The counter uses neither the upload pool nor a sync worker for Redis calls.
The server, its memory and connection limits, and the existing bundle and daily
checks are still shared. The measurement switch is unchanged.

The set stores full account digests. Treat them as pseudonymous because they can
be linked to a known account and to the existing per-phone statistics.
Retention relies on the fixed expiry. This change adds no per-account deletion
step. The report contains only totals, with no identifiers, hashes, file names
or speech. Counting adds no recording, Firestore or object reads.
