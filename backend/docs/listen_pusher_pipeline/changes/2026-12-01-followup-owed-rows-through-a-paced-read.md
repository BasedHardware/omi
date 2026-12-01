# 2026-12-01: a paced follow-up discovery read no longer holds the rows a walk just wrote

## What changed

`BATCH_PIPELINE_PROJECTION_FOLLOWUP_DISCOVERY_INTERVAL_SECONDS`
([pacing note](2026-11-26-followup-discovery-pacing.md), default `0`, not set anywhere) spaces one serving
process's periodic follow-up discovery reads. The rows a projection walk has just written ("owed" rows) are
handed to the follow-up scheduler in memory, but they were launched only together with the next discovery
page. With the interval at `0` that is the next serving pass. With a positive interval it is the next paced
read, so the upload of every healthy unit would close up to one interval later.

A paced pass (interval above zero, read not yet due) now launches the owed rows it holds without the read:
they are already known to the process, so no read is needed to find them. Two things keep the periodic read
what it was:

- A queue that holds only owed or targeted rows no longer postpones a read that is due. Discovered rows
  still queued postpone it, as before, so a slow page is never overrun by the next one.
- Owed rows keep their place behind whatever is queued, their `owed` source label, and the 256-row bound
  (past it the read rediscovers them).

The per-owner drain writes rows between serving passes and owes their follow-ups to the next pass. With the
interval at `0` another process's read of the same pass usually finds such a row first. With a positive
interval nothing would, so the drain now starts the follow-ups it owes at once (the targeted path a settled
walk already uses: same slots, same segment claims, same receipt fences). Only where the interval is above
zero.

With the interval at `0` (every environment today) nothing changes: every pass reads, and owed rows join
behind that page.

## Why

Production, one weekday: the in-process hand-over (owed and targeted rows) carried nearly all upload
closings, and the periodic read itself well under one percent of them. Each serving process read about one
discovery page a minute, so an interval of 60 s removes about a quarter of the pages. The larger saving is
at several minutes, where four pages in five go. That value was not usable while owed rows waited for the
read: closings would have slipped by minutes and the "follow-up and completion p90 latency" guard of the
pacing note would have tripped. With this change the interval only spaces the safety-net read.

## Failure cases

| Case | What happens |
|---|---|
| Process restart with owed rows in memory | The rows are durable; the next paced read finds them. This is the one cost of a long interval: rows written just before a restart close up to one interval later. |
| Owed rows arrive faster than the slots clear them | They queue (bounded by the existing 256-row hold); a due read still runs because owed rows do not postpone it. |
| Interval set back to `0` | The previous behaviour exactly; nothing durable was changed. |

## Verification

- `tests/unit/test_batch_pipeline_followup_desync.py`: a paced pass launches owed rows without a read; with
  the interval at zero owed rows still join behind the discovered page; queued owed rows do not postpone a
  due read; queued discovered rows still do.
- `tests/unit/test_batch_pipeline_owner_drain.py`: with the interval above zero a drain starts the follow-ups
  it owes without a serving pass; unset or zero, they wait for the next pass as before.
- Whole-chain emulator suite (see the PR): baseline against paced, upload closing per account class.
- Existing follow-up suites unchanged.

## Rollback

Set the interval to `'0'` explicitly (see the pacing note: deleting the key leaves the old value serving).
