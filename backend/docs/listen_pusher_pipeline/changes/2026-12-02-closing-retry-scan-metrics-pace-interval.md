# 2026-12-02: a failed closing attempt is retried in process; two scan metrics; the scan pace's interval on its rule

Three changes that prepare rule `batch_scan_pace` ([pacing note](2026-12-01-projection-stock-discovery-pacing.md))
for being switched on. No new rule: what can be switched per account is under `commit_wake`, what switches
for every account is under `batch_scan_pace`, and the metrics have no switch. With both rules as they are
today nothing changes except the two metrics.

## 1. Closing retry (rule `commit_wake`, per account, default off)

A batch result row's follow-up attempt finishes the row's parts and then closes the upload
(`ProjectionStore.complete`). That step also publishes the End checkpoint's batch receipt and stamps
`record_units_landed_seal_at`, which the conversations v3 builder's successor hold waits on, so a late
closing delays a user-ended conversation's summary.

Almost every upload is closed by an attempt the writing process starts itself: `owed` (the row a sweep or
drain walk just wrote) or `targeted` (a wake's walk). When such an attempt ended `retry` (an error,
usually a contended transaction), `claim_busy` (another process held the row's follow-up claim) or
`timeout`, nothing in the process tried again: the row waited for a follow-up discovery read. Measured over
one day in production, that happened about once for every eighty uploads those attempts closed, roughly
two thirds `retry` and one third `claim_busy`. The discovery read is what `batch_scan_pace` makes rarer,
so those uploads would close later under it.

With `commit_wake` on for the row's owner, the scheduler (`ProjectionFollowups`) tries the row again itself
(`utils/batch_pipeline/projection_closing_retry.py`):

- after 2 s, then 6 s, then 15 s (`RETRY_DELAYS`), each stretched by a random share of itself up to one
  half (`RETRY_JITTER`), so rows that failed together do not return in the same instant;
- a `timeout` gets one further try only, after the longest delay: the step the attempt gave up on may
  still be running on its worker thread (the deadline cancels the wait, not the thread), and the receipt
  transactions fence that overlap, as they do when a discovery read repeats such a row;
- through the scheduler's ordinary queue, as source `retried`: the same follow-up slots, the same segment
  claim, the same receipt and privacy fences, the same 120 s attempt deadline as any attempt;
- at most 256 rows wait per process (`MAX_RETRY_ROWS`); a row refused by a full table is left alone;
- a copy of the row already queued or running owns it: the retry gives way (`superseded`), and that
  copy's result continues the series (a further failure takes the next delay) or ends it;
- a retry that fails again leaves the row's per-process discovery backoff as the first failure set it;
- nothing starts after the scheduler has closed, and a sleeping retry is a tracked background task, so
  process shutdown cancels it like a follow-up.

Not retried:

- `blocked`: a fence (privacy, assignment, lineage) that refuses again until something else changes;
- `incomplete`: other units of the upload are outstanding, and the last unit's own attempt closes it (see
  below);
- a `discovered` row: the discovery read repeats its own rows, as before. On a normal day those failures
  are dozens of times more numerous than the owed and targeted ones and are mostly the same old rows.

**The owner without a read.** The gate needs the row's owner, and `claim_busy` ends before the attempt
has read anything. The walk that hands a row to the scheduler names its owner in memory
(`Projector.followup_owners`, at most 4,096 rows, dropped when the attempt ends); an attempt that got as
far as its own read knows the owner from the row. No read is made for the gate. A failed row whose owner
neither told (a walk's rare error exits, a full hint table) is not retried and is counted
(`owner_unknown`).

The rule is read by the retry's own timer before it sleeps, off the event loop and for at most 2 s
(`ADMIT_TIMEOUT_SECONDS`; slower reads as off), never by the attempt: a failed attempt ends and frees its
slot exactly as before, whatever the rule says. A fault while setting a retry never changes the
attempt's own outcome.

**When the retry is lost.** The retry is memory only. A restart, a full table, the last try failing, a
flag store that cannot be read: in each case the row is still `persisted` in the result log and the
follow-up discovery read finds it, exactly as it does today for every such row.

**`incomplete`, and two sibling units written at the same moment.** Checked in the code: two units of one
upload whose attempts run at the same time in two processes cannot each find the other missing. An attempt
makes its own receipt `ready` in a committed transaction (`ready`, or `mark_enrichment`, which loops until
the receipt is ready) before it reads its siblings (`prepare_accounting`, then inside the completion
transaction). Firestore reads are strongly consistent, so of two attempts the one whose `ready` write
commits later reads the other's receipt as ready and closes the upload. What can happen is that this later
attempt fails after its own `ready` write: then the earlier one has already answered `incomplete` and the
upload waited for the discovery read. That failure is a `retry` or `timeout` of an owed or targeted
attempt, which is what this change retries.

Counter `omi_batch_pipeline_projection_closing_retry_total{outcome}`: `scheduled`, `fired`, `superseded`,
`exhausted`, `dropped_full`, `owner_unknown`, and `rule_off` (a retryable failure of an owner the rule does
not admit: the volume the retry would take at 100 %). A retried attempt's own result is on the existing
`omi_batch_pipeline_projection_followup_outcomes_by_source_total{outcome, source="retried"}`.

## 2. Two metrics (no switch)

Both keep to the `omi_batch_pipeline_` prefix the Cloud Run metrics filter already passes, and neither has
an account label.

**`omi_batch_pipeline_sweep_writes_total{read, step}`**: rows whose text the projection sweep wrote, by
the read that found them. `read` is `newest` (the newest-commits read, which is never paced), `main` (the
main cursor over every pending row) or `finish` (the finish page). `step` is `page` for a row the read
offered and `chain` for a row the sweep's own walk of that row's owner wrote (the rows behind it, and the
row itself where the walk had to write its predecessors first).

How to read it: `sum(rate(...{read=~"main|finish"}[1d])) / sum(rate(...[1d]))` is the share of the sweep's
writes that would wait for a paced read. Two limits. Silence, replays, holds and quarantines are not
counted, like the commit-to-text series beside it. And where the owner drain is on, the sweep hands the rest of an owner's
chain to the drain: those rows are on `omi_batch_pipeline_commit_to_text_seconds{path="drain"}`, not here,
and follow the page rows that handed their owner over.

**`omi_batch_pipeline_text_to_closed_seconds{source}`**: seconds from a row's text being written (the
receipt's `persisted_at`, the latest of its parts) to the follow-up attempt that closed its upload, by what
started that attempt: `owed`, `targeted`, `discovered` (a requeued sibling of a discovered page counts
here), `retried`, and `other` (a delivery of the projection outbox, where that is on). Buckets from 1 s
to 3,600 s.

How to read it: the count share of `source="discovered"` is the share of uploads the follow-up discovery
read still closes, which is what the pace slows; its upper percentiles show how long they wait.
`source="retried"` is what the in-process retry closed in its place. An attempt that finds the upload
already closed by another attempt is counted too, with the later time.

## 3. The scan pace's interval on its rule (rule `batch_scan_pace`)

The pace was a constant, 300 s. The rule's payload may now carry it:

```json
{"interval_seconds": 120}
```

- Bounds: 10 to 900 s (`SCAN_PACE_MIN_SECONDS`, `SCAN_PACE_MAX_SECONDS`). Below 10 s a pace skips no pass
  (the serving tick itself is never shorter); 900 s is the ceiling the follow-up setting has always had.
- No payload, a payload that is not that JSON object, a value that is not a number, or a number outside the
  bounds keeps 300 s. A mistake in the payload can neither switch the pace off nor stretch it. The rule's
  off switch stays the rule itself.
- The payload is read with the rule through the same "admits everyone" read
  (`reliability_flags.everyone_payload`, `reliability_experiments.payload_for_everyone`): directly on a
  worker thread, from what was last learned on an event loop, refreshed every 15 s. A rule that is not on
  for everyone carries no payload. An edit reaches a process without a deploy.
- A process logs `event=batch_scan_pace outcome=payload interval_seconds=N` once per payload edit,
  `outcome=payload_ignored interval_seconds=300` (a warning) when it keeps the default, and
  `outcome=default interval_seconds=300` when a payload is removed. The payload text is not logged.
- The local development override (`OMI_RELIABILITY_EXPERIMENTS`) switches the pace on at the default
  interval and never takes a payload, whatever a reachable flag store holds.
- `BATCH_PIPELINE_PROJECTION_FOLLOWUP_DISCOVERY_INTERVAL_SECONDS` keeps its precedence for the follow-up
  scan where it is set, `0` included. The sweep has no setting and follows the rule alone.

## Verification

- `tests/unit/test_batch_pipeline_closing_retry.py`: the retry table alone (which outcomes and sources,
  delays and jitter, the bounds, close and shutdown, a superseded or stale timer) and the real scheduler
  with the rule off and on for the owner (retry through the ordinary queue and slots, the owner from the
  walk's hint for `claim_busy` and from the attempt's own read otherwise, no read for the gate, discovered
  rows untouched, backoff not escalated); the text-to-closed histogram by source.
- `tests/unit/test_batch_pipeline_projection_stock_pace.py`: the payload's interval and its bounds, the
  setting's precedence, a sweep paced at the payload's interval and following an edit; the sweep-read
  counter on the real sweep (page rows, chain rows, a paced pass).
- `tests/unit/test_reliability_experiments_switch.py`: the payload read on a thread and on an event loop,
  only from a rule that admits everyone.
- Whole-chain emulator suite (`tests/integration/test_batch_push_wakes_whole_chain_firestore.py`), scenario
  7: every upload's closing step fails once while both scans are paced, on one writing instance. The
  uploads of accounts the rule admits close through the retry within seconds; the others still close,
  through the paced discovery read, within the scan's first backoff step plus one pace interval. In that
  suite every paced world now carries its interval on the rule's payload.

## Rollback

Closing retry: deactivate `commit_wake` or take the account off it; sleeping retries of other accounts run
out within about half a minute and nothing durable was written. Pace interval: remove or edit the payload;
a process follows within the store's refresh. The metrics have no switch.
