# 2026-11-30: lately refused units get a recovery dispatch pass of their own

## What changed

A second loop on the maintenance leader of `backend-integration` hands the batch units a GPU worker refused
lately to the paid recovery recognizer, beside the quarantine recovery sweep. Everything is off by default, and
the sweep (`QuarantineRecovery.sweep`, document order, one unit at a time) is not changed: it gains one counter
call and nothing else.

- `BATCH_PIPELINE_RECOVERY_FRESH_WINDOW_SECONDS` (60..21600, default off). While set, a window pass runs every
  5 s (`Serving.dispatch_fresh_recovery`, `QuarantineRecovery.plan_windows`): it reads the units refused inside
  the window whose state is `quarantined` and whose `recovery_state` is still `held`, oldest refusal first
  (`fresh_recovery_candidates`, using state / recovery_state / quarantined_at), and hands
  them to the same `dispatch` the sweep uses, four at a time. A unit leaves the page when `prepare` moves it to
  `prepared`.
- `BATCH_PIPELINE_RECOVERY_CATCHUP_WINDOW_SECONDS` (longer than the active fresh window, through held expiry at 7 days, default off).
  A second page of the window pass ordered by admission time over a longer window, an eighth of a pass at a time, to
  drain older stock in age order.
- Rule `recovery_fresh_dispatch` in the Omi flag store: both pages act only on owners the rule admits. Rows of
  other owners are read past (at most four pages a pass) and stay with the sweep.
- A window unit that could not be handed over (recovery off for the unit, fenced, an error) is left to the sweep
  for 30 minutes instead of being tried on every pass (in-memory, at most 4,096 ids).
- Cloud Tasks queue `batch-quarantine-recovery`: 16 to 64 concurrent dispatches in production (rate cap unchanged).

No fence changes: `RecoveryStore.prepare`, the wake lease and `RecoveryStore.start` are called exactly as before.
The window pass and the sweep may reach the same unit; `prepare` and the wake claim's compare-and-set already
keep two dispatchers of one unit apart (two instances run the sweep today). A failed window page logs
`action=<lane>_page outcome=retry` and resets that cursor. Candidates from previous pages and the other lane
can still dispatch.

Contract: [batch pipeline](../../listen_pusher_pipeline.mdx).

## Why

Measured in production on 2026-11-30 (job rows, time and state fields only; request logs; Prometheus):

- From 2026-11-29 about 22:00 UTC, the hourly count of units GPU workers refused for a language Parakeet cannot
  serve (`omi_batch_pipeline_events_total{event="quarantined"}`) rose four- to ninefold: 2.3-3.3% of leased units
  on 11-23..29, 10% on 11-30. Share of units admitted 05-13 UTC on 11-30 that a worker refused: 18%.
- The sweep visited candidates more slowly than workers refused units that morning
  (`event=batch_quarantine_recovery` lines), and a fifth of what it visits can never be handed over again. Its
  cursor is process memory, so it restarts at the first document id on every leader change and release. At
  22:03 UTC three quarters of its candidate set had never been prepared, median 14 h after the refusal. By
  document-id position: the first quarter of the id space held under 1% of the waiting units (median age under
  40 min), the upper half 93% (median age 14-15 h).
- Recovered speech units of that morning: refusal to `recovery.prepared_at` p50 51 min, p90 7.8 h; prepared to
  vendor call 3 s; vendor call to settled 3 s. 86% of speech units that took over 5 minutes from admission to
  text were waiting for the sweep.
- The recovery queue's tasks took a mean of 10-15 s; its 16 slots cap it at about 60-70% of the refusal rate
  of that morning.
- Text recovered hours late lands in conversations that are already summarised: notes rewrites
  (`omi_conversations_v3_summary_writes_total{kind="rewrite"}`) at 10:00 UTC on 11-30 were about five times
  those of the same hour on 11-29, and thirteen times at 21:00.

## Rollout and readout

1. Deploy the refusal-time index and wait for the index readiness gate to report READY before shipping this
   reader, including when the fresh lane is already active.
2. For a first rollout, begin with the window unset. Check the planned queue capacity (64 slots), then set
   `BATCH_PIPELINE_RECOVERY_FRESH_WINDOW_SECONDS=900` on `backend-integration`. Admit an allowlist, then
   5%, 25%, 100%. During a partial rollout, keep the window short because rows outside the rule stay in it.
   A new worker refusal enters the fresh page even after a long GPU wait. Older refusals and rows missing a
   refusal stamp remain eligible for the ordinary sweep.
3. Set the catch-up window (up to 7 days) while the recovery queue and the builder queues have room, and unset
   it when the stock is gone.

To reconcile the recovery queue on its own, dispatch **Config Train (ops file)** for prod with
`queue=batch-quarantine-recovery` and `mode=plan`. Inspect the queue diff, then dispatch
`mode=apply` with the same queue and reviewed source SHA. The train verifies the serving queue against the
ops file. Production declares 64 concurrent dispatches at 8/s. Account enrollment is a separate operation.

For a trial account, confirm its affected job rows reached `recovery.prepared_at` and compare that timestamp
with `quarantined_at` for the refusal delay and `enqueued_at` for the full admission-to-recovery delay. The
histogram aggregates by cohort across the fleet and the gauge reports the active leader’s page across owners.

Series added (prefix `omi_batch_pipeline_`, already kept by the sync-fleet scrape rule):

- `omi_batch_pipeline_recovery_refused_to_dispatch_seconds{fresh=on|off}`: worker refusal to the unit's first
  recovery task. Expect seconds for `on`. `off` only counts units the sweep reached.
- `omi_batch_pipeline_recovery_window_oldest_wait_seconds{lane}`: admission age of the oldest waiting unit the
  last window pass found (leader only, read with `max`). This includes time spent waiting for the GPU before
  refusal. Use the refusal-to-dispatch histogram above to assess the fresh lane's wait.
- `omi_batch_pipeline_recovery_dispatch_total{lane=fresh|catchup|walk, outcome}`.

Existing series that should move: refusals against recovery answers per hour
(`omi_batch_pipeline_events_total{event="quarantined"}` and `omi_batch_pipeline_recovery_recognizer_outcomes_total`;
answers were 44% of refusals on 11-30), `omi_batch_pipeline_admitted_to_text_seconds{arrival="on_time"}` p90
(1,144 s at 10:00 UTC on 11-30), the queue's dispatch delay, and the rewrite share of
`omi_conversations_v3_summary_writes_total`.

## Cost and rollback

One extra query a pass while the window is on (two with the catch-up window, up to four pages each while rows of
other owners fill them); at most 64 rows a page. Vendor calls are not added: every unit handed over here would
have been handed over by the sweep. Rollback, fastest first: deactivate the rule (the next pass hands nothing
over; no release), unset the window (the loop idles), revert. Nothing is migrated and no unit is left in a new
state: a unit the window pass prepared is an ordinary prepared unit. Queue: set 16.
