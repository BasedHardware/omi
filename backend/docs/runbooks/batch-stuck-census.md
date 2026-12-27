# Batch stuck-state census

The census answers one question for every stock the batch pipeline can strand a
unit in: **how many rows are there, and how old is the oldest one?** It exists
because a registry entry and a CI check do not measure production, and because
several stocks (outboxes, over-cap holds, live admission, committed-but-hidden,
deep backlog, allowance holds) had no age reading at all.

Owner: batch pipeline. Scheduled endpoint: `POST /v2/batch-census/run`
(`backend/deploy/scheduler/jobs.yaml`, job `batch-stock-census`, every 10
minutes on `backend-sync`). Dashboard: `omi-batch-stuck-census`. Alarms:
`backend/charts/monitoring/alerts/batch-census.json`, rendered from the registry
by `backend/scripts/generate_batch_census_alerts.py`.

## Signal

| series | meaning |
|---|---|
| `omi_batch_pipeline_census_state_units{machine,state}` | exact count of the stock |
| `omi_batch_pipeline_census_state_oldest_age_seconds{machine,state}` | age of the oldest row from the stock's declared clock; `-1` = rows exist but none carries an ageable clock; `0` = the stock is empty |
| `omi_batch_pipeline_census_state_observed_at_seconds{machine,state}` | when this state was last sampled successfully |
| `omi_batch_pipeline_census_snapshot_timestamp_seconds` | when the whole pass last completed |
| `omi_batch_pipeline_census_registered_stocks` | stocks declared by this build |
| `omi_batch_pipeline_census_sample_failures_total{machine,state}` | per-stock sample failures; the previous reading is retained and its observation is not refreshed |

Labels are the registry's fixed `(machine, state)` vocabulary. Nothing reads
document content: one `count()` aggregation plus, when the stock has a clock, one
oldest-row projection of that clock field. No transcript, audio reference, uid,
email or conversation id is read or exported.

## Reading it correctly

- **Read the replica whose snapshot timestamp is newest.** Series exist only on
  the process that ran the pass; other replicas export nothing for these
  families. Do not `sum()` or `max()` a gauge across replicas without first
  selecting the newest snapshot.
- **`-1` is not an age.** The stock has rows, but the oldest-row projection
  returned nothing: the entry declares no clock, the only rows miss the clock
  field, or the clock is not orderable. `0` is the only healthy zero.
- **A missing state is unmeasured, not empty.** The blind alarms
  (`omi-census-snapshot-blind`, `omi-census-stocks-blind`) fire when a pass does
  not complete or a registered stock has no fresh observation.
- **An age alarm reads one source, and only the newest one.** Each per-state
  rule keeps the age series whose own `observed_at` equals the fleet maximum and
  is younger than 30 minutes; the freshness and the age come from that same
  series. A replica that sampled once and then idled therefore cannot hold a
  page open with its last reading.
- **Age is dwell from acceptance, never from a stamped deadline or a retry
  clock.** The age clock is `enqueued_at` for job states and `committed_at` for
  result projections. A deadline (`record_dead_letter_deadline_at`,
  `held_deadline_at`, `lease_until`) is in the future for the whole legitimate
  wait, and a retry/wake clock (`available_at`, `due_at`, `repair_after`) moves
  forward on every attempt; aging from either reads `0` and hides the stock.
  Deadlines stay in the entry's `Custody`, which is a horizon guarantee, not a
  measurement.
- **A stock with no immutable acceptance clock publishes `-1`, not an age.**
  The memory outbox (`MemoryOutboxEvent`) and the speaker final-pass outbox
  carry only retry/wake clocks today, so these stocks publish their count
  with the undated sentinel and deliberately have **no dwell alarm**: an unknown
  age cannot have a threshold. Stamping an acceptance timestamp at those writers
  is the follow-up that turns them into dwell stocks; until then their counts
  are the reading and `-1` is honest.
- **Production only, one collection per stock.** Every stage-scoped stock reads
  its production collection (`batch_pipeline_prod_*`, `memory_outbox`,
  `sync_reprocess_outbox`, `stt_cap_holds`, `pipeline_ledger`,
  `batch_privacy_late_sweeps`). Dev-stage
  collections are excluded from production totals, so each registered
  `(machine, state)` costs exactly one count aggregation and at most one
  clock-only oldest-row read.
- **Age is not lateness for every stock.** `provider_pending` may legitimately be
  days old while the provider backlog drains; `cap_hold:held` can be months old
  because it waits on credits. Those stocks are measured (and the deep-backlog
  stock is banded at 7 days) but not paged.
- **A few stocks are visibility-only.** `batch:deep_backlog`, `batch:allowance_held`,
  `batch:allowance_refused`,
  `batch:leased`, `batch:dead`, `batch:partial_retired`, `cap_hold:held` /
  `retained` / `batch_admitted` and the terminal projection states have a count
  and an age but no rule: they are terminal, actively owned, or durable by
  design. The complete thresholds are in the generated alert export.

## Stocks and thresholds

Census queries are defined in `backend/config/batch_census.py`. Queue owners,
drain windows and hold review dates are defined in `backend/config/queue_flow.py`.

| machine | stocks |
|---|---|
| `batch` | every job state (`record_pending` … `dead`, provider trio, `record_recovery_waiting`, `allowance_held`) plus `committed_hidden`, `ready_parked`, `allowance_refused`, `deep_backlog` |
| `batch_projection` | result projection states (`pending`, `persisted`, `ready`, `quarantine_held`, `completed`, `erased`, `claimed`) |
| `batch_recovery` | recovery intents (`held`, `prepared`, `running`, `failed_held`, `recovered`, `cancelled`) |
| `provider_outbox` | `open` |
| `privacy_late_erasure` | `account_deleted` |
| `record_projection_rebuild` | all outstanding playback repair markers |
| `frame_deletion_outbox` | all outstanding frame deletion receipts |
| `dream_due` | owner rows whose scheduled time has arrived |
| `vector_repair_outbox` | pending or in-progress vector repair events |
| `memory_outbox` | `pending`, `processing`, `retryable_failure`, `dead_letter` (count + `-1`, no acceptance clock) |
| `enrichment_outbox` | `pending`, `parked`, `sync_hold` (`sync_reprocess_outbox`) |
| `speaker_outbox` | `open`, `terminal_pending` (`batch_pipeline_prod_speaker_final_pass_outbox`, count + `-1`) |
| `cap_hold` | over-cap holds: `held`, `staging`, `sealing`, `retained`, `batch_admitted` (`stt_cap_holds`) |
| `pipeline_ledger` | live admission and later stages: `capturing`, `sealed`, `transcribed`, `noted` |

`batch:ready` counts every row in the state, including parked holds, because a
single Firestore query cannot exclude a field and still order by the acceptance
clock. The split is published beside it: `batch:ready_runnable` is the
admissible stock (`compute_decision.outcome` unattempted or allowed),
`batch:ready_parked` is the policy/capacity-refused stock aged from its refusal
clock. `batch:allowance_refused` counts spend-gate refusals across job states
from `compute_decision.at`, preserving visibility of allowance/budget refusals
that have not been parked. `batch:allowance_held` counts the explicit job state
introduced by allowance parking, from `enqueued_at`. Both are durable until
the plan changes, so measured and not paged; they overlap and must not be summed.
The census response's `units` field sums the runnable stocks listed in
`RUNNABLE_STOCKS`. Individual gauges also expose terminal outcomes, held
populations and overlapping predicates for diagnosis. Both `batch:committed_hidden`
and `batch:allowance_refused` overlap other stocks and are excluded from the
total. Enrichment pending counts explicit `dormant == false` records.
The census omits closed provider receipts and delivered memory events.

Queue alerts check admissions, completions, visits without progress, and
telemetry silence. Staged transcript loss and account erasure have separate
deadlines. The account erasure census uses the original `changed_at` for
unresolved `account_deleted` late-sweep rows, including retained dead letters.

`omi-flow-cap-paid-hold-age` reads `omi_held_content_paid_oldest_age_seconds`:
the oldest held item the redrive examined for an eligible **paid** owner in its
latest sweep, and 0 when that sweep examined none. It is a rotating sample over
the owners the redrive can serve, never the parked or free stock, so read it with
`max_over_time` and gate it on `omi_held_content_paid_observed_at_seconds`; a
replica that stopped sweeping must not page for a hold it has since drained. The queue
pager routes a paid sample above 24 hours for ten minutes to `cap_hold`.
Check the release decision and the paid redrive before intervening. Preserve
the owner's processing choice. The fleet-wide `omi_held_content_oldest_age_seconds`
is a different number: it includes parked earlier-month stock and Free holds, so
it is not evidence of a paid owner waiting. A release that waits for intake
(`python_intake_refused`) is left out of the paid age, because the redrive cannot move it. Its oldest
item is `omi_held_content_intake_waiting_oldest_age_seconds`.

## Hourly waiting-age distribution

`batch-stock-census-ages` runs at minute five UTC. Its authenticated request
sets `age_distribution=true` on the census endpoint. A fleet-wide Redis
reservation admits one attempt per UTC hour. Redis failure prevents the range
queries. Set `BATCH_CENSUS_EXPORT_ENABLED=false` on backend-sync to stop both
censuses. The ten-minute job continues to publish the total population when
enabled.

`omi_batch_pipeline_census_state_units_older_than{machine,state,age}` counts
rows strictly older than `1d`, `7d` and `30d`. All three use the same cutoff
instant and stock predicate. A missing or nonpositive timestamp contributes
only to the ten-minute total. Each stock's last valid bucket set and
`omi_batch_pipeline_census_state_age_observed_at_seconds` survive partial
failures on that process. Choose the latest observed timestamp per stock
across scraped instances. An observation older than 75 minutes is stale.

| Waiting population | Clock origin |
|---|---|
| Batch jobs, ready splits, allowance refusals, deep backlog and nonterminal recovery | `enqueued_at` records reservation for record-pending work and admission for compute jobs. Promotion of a recording reservation starts a new compute obligation. After admission, time spent in earlier stages contributes to each stock's age, including `result_ready`. |
| Pending, persisted, ready or quarantined projection slots, including the committed-hidden view | `committed_at` on the original ordered result slot, preserved by re-drives. |
| Open provider outbox | `created_at` of the current open obligation, preserved on coalescing, lease and retry. |
| Pipeline ledger in capturing, sealed, transcribed or noted | First `admitted_at` of the item, including its lifetime before a later revision reopens it. |
| Account-deletion late erasure | Server-stamped `changed_at` on the original privacy event. |

All six physical cap-hold states omit age buckets because the rows mix free
and paid accounts. Separate stocks for the allowance, provider and quarantine
holds have review dates. The memory and speaker outboxes, Dream, playback
markers, frame deletion, vector repair and conversation purge lack a stable
queryable enqueue clock. Enrichment re-stamps `first_pending_at` on
supersession or transfer. Terminal job, recovery and projection outcomes and
the undated legacy claimed projection have no waiting-age buckets.

## People with stuck recordings

The stocks above count rows. `omi_stuck_people{symptom,cause,age}` counts distinct
people, so judge a fix by this number. The hourly request measures it after the
waiting ages (`backend/utils/sync/stuck_people.py`); panel "People with stuck
recordings", alert `omi-stuck-people-rising`.
[Why it exists](../listen_pusher_pipeline/changes/2026-12-22-stuck-people-count.md).

| symptom | a person counts when |
|---|---|
| `refused_upload` | a file was first refused over a day ago, was never accepted, and was refused again in the last day |
| `held_upload` | a server job accepted over a day ago has no final status |
| `either` | one or both; the distinct union, so less than the sum |

A person counts once per symptom, under the cause and age of their oldest stuck item.
Plan holds, rate limits and day caps are excluded. Refusal causes come from the bounded
answer attribution of `POST` and `PUT /v2/sync-local-files` and
`POST /v2/capture-receipts/upload`. Held causes group job states in `HELD_CAUSES`.

- **Read the newest observation per symptom**, as the panel does. A failed measurement
  leaves the old observation to go stale; it never publishes zero.
- **`refused_upload` is absent for the first 24 hours** after the recorder ships, and ages
  start at that moment, so the 30-day bucket fills only after 30 days.
- **Held age is a lower bound** outside `awaiting_recording`: it is the acceptance time of the
  owner's first-captured job in the state, not a scan for the oldest acceptance.
- **Not counted:** committed results that are not yet visible (`batch:committed_hidden`,
  whose collection has no owner index), Go batch sessions, refusals produced outside the
  application, and phones that made no attempt in the last day.

Refusals live in Redis as `file hash -> first:last:cause` under a hashed owner, at most
256 files per person, dropped three days after the last retry. No uid or filename is
stored, logged or exported. The held count reads one job per person and state, two for
`awaiting_recording`: about 11,500 reads a pass at the 2026-12-22 stock, or 276,000 a day. A
person's limit-held jobs are skipped up to 50 deep. A pass stops at 20,000 reads and
publishes nothing, so the ceiling is 480,000 a day.

## Cost

At the ten-minute schedule, each count costs
`144 × max(1, ceil(matching index entries / 1000))` reads per day.

`batch:committed` and `batch_projection:completed` are terminal stocks of about
56 million and 55 million rows (Query Explain, December 21). One exact count
of each scans every row in eight hex-ID ranges at one read time, about 11 s
and 7,000 reads per range. A fleet-wide Redis reservation
(`batch-census:exact-count:<hour>`) admits that count on the first ten-minute
pass of each UTC hour, so they cost about 111,000 reads per hour or
2.7 million per day. The pass that claims the hour issues 81 counts; the other
passes issue 65. Those passes republish the stored exact count
(`batch-census:exact-count-value:<key>`, logged as `count_age_s`) with a fresh
oldest-row age. If a terminal stock has no valid count for the current UTC
hour, the first later scheduler pass at least ten minutes after the hourly
reservation may claim one full-count recovery for that stock. Redis admits at
most one recovery claim per stock and hour, so concurrent workers cannot
duplicate it. The count restarts all eight disjoint ranges at one new read
time; partial ranges from the failed attempt are never combined. A valid
current-hour cache skips the recovery. If the initial count and its one retry
both fail, that stock stays closed for the rest of the hour and its observation
timestamp goes stale. A count from an earlier UTC hour, a malformed value or a
Redis outage is never published.

On December 23, terminal count RPCs returned `DEADLINE_EXCEEDED` after
17.6–18.3 seconds with a 20-second client timeout. Failures included the
first range and later ranges pinned to the first response's read time.
The two terminal stocks now each share their original 160 seconds across
eight ranges per attempt. Each range gets the smallest of 30 seconds, the
configured RPC timeout and the remaining monotonic budget. A configured
timeout below 20 seconds also reduces the budget to eight times that timeout.
An expired budget discards the entire attempt. If the pass finishes in a
different UTC hour, it withholds both terminal readings. Compare `timeout_ms` with
`elapsed_ms` in `batch_census_range` to check for earlier service deadlines.
Reverting the SCA-10846 change restores the individual 20-second caps.

The normal hourly allocation remains 81 count RPCs on the claiming pass and 65
on each ordinary pass. A recovery pass can add up to eight RPCs per failed
terminal stock, so the two stocks can add at most 16 RPCs in an hour. The
six-pass hourly ceiling is therefore 422 RPCs (81 initial + four ordinary
passes at 65 + one 65-RPC pass with up to 16 recovery RPCs). Each terminal
stock can issue at most 16 range requests per UTC hour: eight for the initial
attempt and eight for its one retry. Conservatively treating a failed full
attempt as if all its ranges were billed, the terminal pair costs at most
about 222,000 reads per hour or 5.4 million per day with a recovery every hour,
compared with the current 111,000 per hour or 2.7 million per day without
retries. This is an additional upper bound of 2.7 million reads per day and
was approved by the Pipeline batch-custody owner in SCA-10341 comment
`01a29c92-bbcc-7ea8-a59c-a639d70827e4` for PR #29557 at head
`64350439ea35eeceb82846c996b292d6bda76aaa`. The owner extended that approval
to this documentation-only successor; the runtime and test files are
unchanged. The approved ceiling is one recovery attempt per missing terminal
stock per UTC hour after ten minutes, at most 16 extra count RPCs/hour across
both stocks and about 5.4 million terminal reads/day at current volumes. Revert
PR #29557 to restore the prior budget.

A stock with a clock adds 144 single-row lookups. The frame, vector, playback
marker, and Dream stocks use only COUNT. At two million playback markers the
marker stock costs approximately 288,000 reads per day. Closed provider
receipts and delivered memory events incur zero census reads. The
account-deletion cohort costs 288 reads/day while at or below 1,000 matching
rows.

The hourly scan adds 89 range COUNTs over 30 waiting stocks. The deep-backlog
predicate already requires age over seven days, so its one-day and seven-day
buckets use one COUNT. The estimated daily read cost is
`24 × Σ max(1, ceil(matching rows / 1000))` over those 89 queries, with
2,136 reads/day at empty stock. The December 3 inventory accounts for about
8.42 million memberships across measured eligible stocks, including overlaps.
Those memberships would cost at most about 607,000 reads/day at the reported
depths if every row exceeded all three thresholds. Unreported stocks add at
most about 72,000 reads/day per million memberships, or 48,000 for deep
backlog. Actual billing depends on the age mix and index entries scanned.

## Responding to a breach

For `omi-census-snapshot-blind`, Pipeline owns the Multica recording step when the
silent Telegram info receiver delivers a firing. This is owner-invoked; Grafana does
not write to Multica. From the repository root in an authenticated Multica workspace,
run `backend/scripts/record_census_snapshot_incident.py` with `--state missing` or
`--state stale`, `--window-start` from the alert's `startsAt`, and `--window-end` from
its firing `endsAt` (use `ongoing` while active). Supply `--age-seconds` only when the
age is known. For example:

```bash
python3 backend/scripts/record_census_snapshot_incident.py \
  --state stale \
  --age-seconds 901 \
  --window-start 2026-12-17T06:15:00Z \
  --window-end ongoing
```

The recorder always posts to SCA-2119, so `--parent` must identify a comment on SCA-2119.
When running from a comment-triggered task on SCA-2119, pass that task's triggering
comment ID. A trigger comment on SCA-9464 or another issue cannot parent a comment on
SCA-2119; from another issue, run the recorder from an SCA-2119 task or use a standalone
shell or untriggered run without `--parent`. Omitting `--parent` posts top-level. Agent
runs use the runtime-provided `MULTICA_CLI_PATH`; standalone shells can use `multica` on
`PATH`. Invalid-parent errors explain the SCA-2119 requirement; other rejections include
the final CLI error line, with credential-like values redacted.

```bash
# Set TRIGGER_COMMENT_ID to a triggering comment ID on SCA-2119.
python3 backend/scripts/record_census_snapshot_incident.py \
  --state stale \
  --age-seconds 901 \
  --window-start 2026-12-17T06:15:00Z \
  --window-end ongoing \
  --parent "$TRIGGER_COMMENT_ID"
```

The record contains only the rule UID, missing/stale state, age or `unknown`, and
incident window. Reuse the original `startsAt` on repeat notifications: the script
passes a stable Multica idempotency key, so retries and repeated firings for that
incident create one comment. A later firing with a new start time creates a new
record. Never include user IDs, transcript text, alert labels, or payload data.

1. Confirm the sample is fresh: `omi_batch_pipeline_census_state_observed_at_seconds`
   for that state must be newer than 30 minutes. If it is not, fix the census
   first; do not count by hand and do not widen the alarm.
2. Read the exact count on the dashboard next to the age. One ancient undated
   row and ten thousand fresh ones need different responses.
3. Follow the state's owning runbook. Batch job and projection states:
   `backend/docs/runbooks/batch-projection-repair.md`,
   `batch-held-dead-letter.md`, `batch-language-recovery.md`. Provider stock:
   `batch-vendor-routing-capacity.md`. Held audio: `cap-hold-durability.md`.
   Memory outbox: `enrichment-age-gate.md`.
4. Never delete staged audio, held content or a lease to silence a stock. A
   stuck row is evidence, not garbage.

## Deploying a change

Code in this repository never creates a Firestore index and never applies an
alert or dashboard to production.

1. Merge the index declarations. The release owner applies
   `firestore.indexes.json` (regenerated from `database/firestore_index_registry.py`
   through `backend/database/batch_pipeline_indexes.py`). The exporter's count
   queries need no composite; each oldest-age query needs the
   `(state, clock)` composite for its stock, and `stt_cap_holds` /
   `pipeline_ledger` / `memory_outbox` need their collection-group twins.
2. Apply the scheduler jobs `batch-stock-census` (every ten minutes) and
   `batch-stock-census-ages` (hourly) after the reviewed indexes and backend-sync
   revision are serving. Select the planned hourly job explicitly with
   `--jobs batch-stock-census-ages` in scheduler reconciliation.
3. Apply the Grafana alert export and the `omi-batch-stuck-census` dashboard
   through the normal monitoring workflow. A full production dispatch also
   applies unrelated boards and rules, so the census is provisioned with the
   reviewed `census` scope instead: dispatch
   `grafana_dashboard_provisioning.yml` with `environment=prod` and
   `scope=census`. That scope resolves from
   `backend/charts/monitoring/provisioning-scopes.json` to this dashboard and
   to the rules in `alerts/batch-census.json`. After all replacement definitions
   pass readback, the dispatch pauses the 27 historical age alarms listed in
   `retired-census-age-rules.json` that are still active and match their reviewed
   definitions. An edited historical alarm requires owner review. Its pre-write
   backup includes the complete original definition of each alarm it can pause.
   The dispatch prints `SCOPE census: …` with the selected dashboard UIDs and
   rule UIDs, then verifies each installed UID by read-back. Roll back a scoped
   apply by restoring exactly those definitions from the run's
   `grafana-dashboard-backup-*` / `grafana-alert-backup-*` artifacts.
4. Read back one pass: the dashboard's "last completed census pass" is under
   10 minutes and the "stocks with a fresh sample" count equals
   `omi_batch_pipeline_census_registered_stocks`.

## Kill switch and rollback

`BATCH_CENSUS_EXPORT_ENABLED=false` on `backend-sync` makes the endpoint return
`disabled` without sampling; existing series then go stale and the snapshot
blind alarm fires, which is the intended signal. Removing the scheduler job is a
complete rollback: nothing else reads this signal. For queue flow counters, set `QUEUE_FLOW_METRICS_ENABLED=false` on the emitters.

### Held source link review

The daily retained-source rotation follows processing settlement. It reserves at most
one lookup per source per UTC day and stops at seven attempts or seven days.
A restarted page keeps its reservation. The source stays closed to playback and
recognition while the work is pending. Owner and account deletion keep their
existing hold checks.

For `omi-cap-link-review`, check the oldest pending age and observation time
alongside `omi_held_content_link_attempts_total`. The age covers the current
and last completed rotation. Refer unresolved links to the on-call owner for
manual review. Never infer a destination from a timestamp or erase by age.
Only verified destinations and final deletion records can authorize cleanup
through this path. A link can remain unknown after its status record has gone.

For `omi-cap-rotation-age`, an open rotation has lasted over 24 hours.
Check the index, cursor observation time, scheduler responses and
`omi_held_content_retained_visits_total` by outcome. The alarm requires
a cursor read within 30 minutes. A disabled sweep stops daily retries
and needs a scheduler check. Restore the visitor before enabling writes.

At one scheduled page every two minutes, 720 pages of 800 manifests
budget 576,000 returned rows per day. This is a planning ceiling for
scheduled page queries only. The 30-second processing limit may leave
an unread tail that the next query fetches again. Each tick also reads
the cursor. Each visited owner costs a fresh preference lookup per page.
Each distinct live destination normally costs two reads (card and marker).
Budget another 50 manifests per direct owner request. Replays, retries,
merges, final deletion checks, holds and link updates incur separate reads.
A complete rotation may take multiple days. Check latency and read costs
before increasing the page size. An unresolved or shared source stays closed.

On a short page budget the next sweep resumes at the first unvisited
row, even across UTC midnight. The frozen cutoff excludes new arrivals
until the next rotation. When the final response has fewer distinct
destinations than successful segments, count it as `non_unique`, keep
the candidate IDs and stop retrying. It remains part of unknown linkage
in the window. A candidate ID alone never authorizes erasure.

Only the daily visitor acts on a late storage preference. It checks a
continuous 24 hours from the last disable commit against the server read
clock and rechecks the current revision under the hold gate. A missing
or stale clock increments `omi_held_content_retained_undated_opt_out_total`
per check. These observations are not unique owners. Explicit deletions
keep their own authorization path. Keep retention writes disabled until
both the visitor and the daily lookup and preference safeguards are deployed.

The ten-second optional status budget belongs to settlement only.
The subsequent daily visitor uses its own 30-second page and a one-second
lookup limit. It opens a rotation with a conditional cursor write before
the first query. A failed first query leaves the start time intact.
Reserve five seconds before starting another source. If a later row
times out near the deadline, retry it first on the next sweep. A source
that times out alone can be deferred until the next rotation.
