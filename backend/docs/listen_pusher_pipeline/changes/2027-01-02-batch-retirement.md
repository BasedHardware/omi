# Retire historical Python batch retries

Ordered merge still prioritizes fresh results. Non-fresh provider rows remain held without a meter, heartbeat or account lookup. The old paid speech command and scheduled projection retries are removed. Targeted restoration, partial progress and normal projection keep their existing transactions.

## Archive the closed cohort

After both serving roles have rolled, run from the backend directory in the production operator environment. Start with a read-only sample for each state.

```sh
python -m scripts.archive_legacy_batch_jobs --state result_ready
python -m scripts.archive_legacy_batch_jobs --state record_pending
```

The cutoff is 14 days before January 2, 2027 at 18:20:27 UTC. Use server acceptance time, never device capture time. Recent result, settlement or lease clocks exclude the row. Review the counts before repeating with `--apply`. Each invocation examines at most `--limit` documents (default 100, maximum 10000). Updated and deleted documents fail the write precondition.

Each archived job retains its payload, records its prior state in `archived_from` and leaves active queues as a dead letter with reason `legacy_batch_archived`. The command has no storage client. Recheck the queue and stuck-owner census after the pass. Stop on any reduction in recent merge or projection completion. Do not reopen the paid lane on rollback.
