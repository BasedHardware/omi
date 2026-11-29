# 2026-11-29: end-to-summary histogram is usable and exported

## What changed

`omi_conversations_v3_end_to_summary_seconds` now has buckets from 5 s to 6 h and an `end` label
(`manual` for a pressed End, `auto` for a silence close). It observes a conversation's first stored
summary only; rewrites and backfilled rows are skipped. It is added to the backend-sync scrape rule
(30 series per instance). Contract: [Conversations v3](../../listen_pusher_pipeline.mdx).

## Why

The histogram had the client library's default buckets, which stop at 10 s, and was not in the scrape
rule, so nothing could read the time from the end of a conversation to its summary. A pressed End and a
silence close are different waits (the second includes the silence itself) and were one series; late
rewrites, hours after the end, were observed into it too.

## Cost and rollback

No behaviour change and no new reads or writes. Rollback: revert the commit; no reader depends on the
old series, which was never exported.
