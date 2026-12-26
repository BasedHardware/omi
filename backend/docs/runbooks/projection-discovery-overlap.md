# Measure duplicate follow-up discovery before electing a sweeper

This diagnostic observes IDs already returned by periodic follow-up discovery,
BEFORE process-local backoff. It adds no Firestore queries/writes and changes no
cursor, ownership, claim, receipt, privacy or scheduling decision. Targeted/owed
repairs and the direct initial desync seed query are excluded. Direct Firestore
and the mirror-only `DualStore` primary are included; Postgres/index and simulated
adapters are excluded. These are selected-row observations, not SDK retries,
physical billed reads or a fleet census.

## Bounded signals

`omi_batch_pipeline_projection_overlap_visits_total` counts row visits, including
repeats; `pages_total` counts successful observations, including empty ones: one
per page, except `sweep_requested`, which is observed once per sweep pass. Labels are
only `data_namespace` (`batch_pipeline_dev`, `batch_pipeline_prod`) and `mode`
(`legacy`, `due`, `sweep_rows`, `sweep_owners`, `sweep_requested`; the sweep modes are
described below). `skipped_total{reason}` reports invalid/regressing clocks and
observer errors; missing observer coverage must never be treated as zero work.

`omi_batch_pipeline_projection_overlap_register` exports a64-register HLL sketch
for each scope in two alternating fixed600-second windows. Extra labels are
`slot` (`0`, `1`) and `register` (`0` through `63`). No row identifier, row hash,
owner, user, PID or unbounded epoch label is exported or retained. Only a hash's
leading-zero rank is retained. Hashing uses a fixed namespace domain so registers
can be unioned across targets. This is identifier-free aggregation, not a claim
of differential privacy or a telemetry data-access grant.

Values encode `epoch*64+rank`, where `epoch=floor(unix_time/600)`. Decode all64
values with `utils.batch_pipeline.projection_overlap.decode(values, epoch)`.
Reject a partial, mixed or stale epoch. Multiprocess `max` exposition unions
registers within a scrape target; a new epoch's zero registers supersede old
ranks. A partial rotation is invalid, never a plausible smaller population.

For a COMPLETED epoch, estimate each target's distinct rows with `estimate`.
Take the componentwise maximum of decoded ranks across targets, then estimate
the distinct fleet union. `sum(target distinct estimates)/fleet union estimate`
is approximate average scrape targets touching each observed row. Equal sets
on4 targets yield about4; disjoint sets about1. Repeated visits on one target
increase visits without increasing distinct-target overlap. A scrape target may
contain several worker processes: this is not an exact process count. HLL64's
nominal relative standard error is13% per distinct estimate; the ratio has
additional correlated estimation error. Do not advertise a hard confidence bound
or infer savings simply by multiplying the observed ratio by a bill.

## Coverage and cost acceptance

`BATCH_PIPELINE_PROJECTION_OVERLAP_DIAGNOSTICS` defaults on; `0`, `off`, `false`
or `no` disable observer wiring when the follow-up drain is constructed. If
headroom is not qualified, Release can set it off on the ordinary candidate
before startup, without changing discovery. To remove already-registered series,
replace the affected processes/revisions with the same artifact and this switch
off, and verify the new receiving targets: changing an env value cannot erase
old multiprocess metric files or historical ingested samples. Do not call that
historical metric disappearance instantaneous. Inverse: restore the prior switch
value only after target sample-cap and telemetry-budget qualification.

Use existing scrape infrastructure. The API Cloud Run keep rule already admits
`omi_batch_pipeline_*`; no keep-list or production mutation is added here.
Dedicated pump/private endpoints still need independent export/identity proof.
A root ro-prod metadata-only probe on2026-11-17 found11 distinct `instance`/`pod`
labels for the existing pump tick family on GKE; that does NOT establish the
new family's coverage or API target identity. Prove both on the actual carrier.

One active scope has 128 register series after two windows, plus 4 counter/time
series. There are 10 scopes (2 namespaces x 5 modes). One namespace's 5 scopes use
640 registers plus 20 counter/time series; worst case, all 10 scopes use 1,280
registers plus 40 counter/time series, with up to 3 skipped-reason counter/time
pairs. At a 15-second scrape, register samples alone are 737,280/day/target for one
scope, 3,686,400/day/target for one namespace and 7,372,800/day/target for all 10.
Budget against the ACTUAL target count, scrape interval and existing sample cap;
Release must confirm headroom and the telemetry cost before admitting a carrier.
No new scrape target, rate, service, timer or paid capacity is authorized here.

After actual serving, verify nonempty new families from every eligible source,
closed adapter/target coverage and no sample-cap drops. Capture all64 registers
for the completed epoch after the last relevant scrape+ingestion delay but before
the same slot is reused ten minutes later. Record gaps, restarts, scale-down and
clock skew. Unscraped or departed instances cannot be reconstructed; if any
participating target is missing, report partial coverage, never whole-fleet
zero duplication. Scrape timestamps alone do not establish an epoch match.

Reserve24h of qualified serving coverage before sizing the leader. Compare
same-window physical read-origin counters and completed/admitted work/age;
visit-counter deltas need matched epoch boundaries and scrape-edge uncertainty.
Root then proposes one fenced discovery lease per namespace/task with bounded
renewal/takeover, fairness and retained targeted/owed repair. This PR does NOT
elect a sweeper. Rollback is the previous ordinary artifact; no data migration or
receipt change needs reversal. Any telemetry error leaves discovery unchanged.

## Sweep shadow: one-discoverer sizing (SCA-6814 Phase 0)

`Projector.sweep` adds three `mode` values to the same families, observed only
for a direct `FirestoreStore` (not `DualStore`, index or Postgres) and under the
same switch. `sweep_rows` sketches the segment ids every sweep page query
streamed (the newest-commits read, the main cursor and the finish page), counted
before the offered-row and outbox filters: a blocked recent row that the newest
read streams again on each pass but no longer returns is still a visit, because
it was read and billed. `sweep_owners` sketches the distinct `owner_key` of
those streamed rows per sweep read. `sweep_requested` sketches the owners the sweep handed to
the owner drain in one pass, keyed by `owner_key` so it unions with
`sweep_owners`. Owner keys come from the result documents the page query
already streamed (`snapshots`), so the sweep makes no extra Firestore read; a
unit test compares the store calls, writes, drains and counts with the shadow
on and off. Per namespace the sweep modes add 3 modes x 2 slots x 64 = 384 register
series (2,211,840 samples/day/target at a 15-second scrape); the full budget is
above.

Counters, all with closed labels and no identifiers:

- `omi_batch_pipeline_sweep_shadow_rows_total{read=newest|main|finish,outcome}`:
  what the pass did with each page row: `completed`, `waiting`, `blocked`,
  `error`, `drain_skip` (owner already draining or handed off this pass),
  `chained_skip` (an earlier walk or page row of this pass handled it) or
  `async_skip` (finish-page row owned by the follow-up drain).
- `omi_batch_pipeline_sweep_shadow_owner_shard_total{shards="4",shard}`: owner
  visits, one per owner per page (an owner on several pages counts on each), by
  shard `int(owner_key[:8], 16) % 4`. It shows how load splits across shards, not
  how many owners there are: size distinct owners from the HLL `sweep_owners` sketch.
- `omi_batch_pipeline_sweep_shadow_owner_missing_total{read}`: page rows whose
  already-read document had no usable `owner_key`.
- `omi_batch_pipeline_sweep_shadow_leader_capacity_rows_total`: the row limit each
  read of a pass actually used: the page size for a full assignment/main page and
  for the finish page, half of it for a paced newest-only pass. Its per-instance
  rate is one leader's row capacity at the current tick, page size and pacing.

Readout per completed 10-minute epoch: fleet `sweep_rows` visits divided by the
HLL-union distinct estimate is the sweep's redundancy. If the distinct
`sweep_rows` at peak fits within one instance's leader-capacity rate over the
window, one scanner suffices; otherwise size shards from the shard counter.
Rows the sweep actually wrote stay on `omi_batch_pipeline_sweep_writes_total`.
