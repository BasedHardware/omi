# Keep memory search current

Disabled by default. There is no scheduler or deployment. This replaces the canary procedure. Leave the old drain and other projection senders stopped during maintenance. Use a single trusted backend job on the customer Firestore plane. Verify the data plane, the existing collection-group index on event type, status and document name, the Typesense target, schema and write permissions before activation. Never log source data or identifiers.

## Measure first

From the backend directory run `python -m jobs.memory_search_refresh --sample --population "$MEMORY_COUNT"` with the approved private population estimate. Use `--dry-run` instead to inspect the start of the queue. Both modes only read Firestore. They do no recovery, take no lease, send nothing and have a local read ceiling. Budget these diagnostics separately before launch. The output contains aggregate counts only.

Sampling seeks from 40 distributed name pivots, reads at most 4,000 discovery rows and counts up to 10,001 items for each of at most 800 candidates. It takes the largest 20 observed and up to 60 from each remaining size third. Check candidates, accounts (target 200), largest, ties and failures. Pivots can overlap, large outboxes bias discovery, and capped ties can conceal the global largest. Discard incomplete estimates. The projection divides total modeled cost by sampled memories, then scales by population. It allows for two scans, outbox reads, retirement, notes, imports and export. Stale removals, interruptions, repeated passes, metering overhead and selection are extra.

## Run and resume

After approval run `python -m jobs.memory_search_refresh --apply` for backlog. Repeat until a full pass has no eligible work. For ongoing maintenance run `python -m jobs.memory_search_refresh --regular --apply` hourly. Stop scheduling to pause. Without `--apply`, a non-preview invocation only recovers uncertain attempts. Keep running recovery until notes are gone. Never manually clear notes, release an active lease or rewind counters.

Both modes share one conditional launch lease (22 minutes). A pass stops after 1,000 owners, 20 minutes, a timeout, three provider errors or a limit. Resume after the last completed owner using the per-mode cursor on `memory_search_refresh/control`. At end of queue it wraps. Failed owners retain work for a future pass. Alert on two consecutive passes with waiting work and no successful refresh, any exhausted limit, or recurring repair failures. Inspect aggregate reasons and check the provider before resuming. A successful import is insufficient for retirement. Compare owner IDs, repeat the authoritative read, remove obsolete entries, and delete only unchanged eligible row versions strictly older than the scan. A concurrent edit or creation after the last read is covered by its newer row.

Each send renews `memory_search_attempts/{uid}` outside the user tree with an attempt and server timestamp. The wipe never waits for this note. Typesense has a ten-second timeout and no retries. **Ten minutes from the last recorded send is the accepted bound on late provider writes.** This is an operational assumption. The wipe's later index recheck is a second safeguard. Each launch handles up to 100 notes first. After the bound, refresh live accounts from scratch. For an absent or deleting account, purge only its owner filter and verify emptiness. On failure retain the note. Use the same target for recovery.

## Allowances

The model charges 6, 18 and 10 tenths of a microdollar per read, write (including delete) and provider request respectively. Verify rates before use. The job reserves chunks of reads and cost durably before use. Unknown outcomes and unused reservations stay spent. Both runs have separate limits of 10 million reads and USD 15 per UTC day. Only backlog has a USD 60 lifetime limit. Ordinary work leaves 100,000 daily reads and USD 1 of headroom for bounded recovery. If recovery exhausts that too, stop and escalate. The initial lease lookup is a control read even for refused launches.

For planning, let A be accounts refreshed per day, M their total memories, S source reads over both scans, B import batches, Q scanned queue rows and D retired rows. Allow roughly 2M + S + Q + 7A + 2B reads, D + 2A + B writes and A + B requests, plus empty pages, repair, removal and rounding. Use the measured queue mix and refresh frequency in the private operating estimate. Persistent barriers also cost reads on each pass.
