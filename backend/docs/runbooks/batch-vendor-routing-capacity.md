# Batch vendor routing: GPU floor, provider capacity and drills

Capacity side of all-vendor batch routing (slice E). Selection, health and the
provider stage code against the frozen contracts in
`utils/batch_pipeline/vendor_route_contracts.py` (slice A, landing before this
page's later steps) and their slices B–D. This page covers what keeps routing alive when a vendor or the L4 pool
fails: the standing GPU floor, the `provider-stt` queue, the staging rate-limit
ladder, the failover drills and the guard interlocks. Numbers marked
**estimate** are modelled, not measured.

## Ownership

| Setting | Where | Owner | Rollback |
| --- | --- | --- | --- |
| GPU floor (HPA min and baseline) | `charts/batch-pipeline-worker/prod_omi_batch-pipeline-worker_values.yaml` `replicaCount` + `autoscaling.minReplicas` | Release, live HPA patch or a full Helm roll that passes the pool-capacity check below | Tuning rollbacks keep 6. Raising the floor (12 was proposed on 2026-12-01) is an owner cost decision: both values plus the pool minimum, applied while that many nodes are standing |
| GPU ceiling (HPA max) | same file, `autoscaling.maxReplicas` | Release, live HPA patch or a full Helm roll with a ceiling that fits the pool | 12 (a tuning rollback: the floor stays 6) |
| L4 node pool minimum | GKE `batch-pipeline-pool` total minimum (operator-managed, not in this repo) | Release / op1 | Not part of a values-only rollback: it stays where it is until a separate operator step lowers it to the floor (until then the pool keeps its nodes) |
| L4 node pool maximum | GKE `batch-pipeline-pool` total maximum (operator-managed, not in this repo) | Release / op1 | Lower the HPA maximum first, then the pool maximum; the HPA maximum is never above it |
| Worker roll strategy | `templates/deployment.yaml` (RollingUpdate, `maxSurge: 0`) + `rollout.maxUnavailable` (prod: `1`) | Release, live Deployment patch plus the next worker Helm roll; preserve-live image rolls keep the live strategy | `rollout.maxUnavailable: 50%` (or `100%`); Recreate only by reverting the chart change |
| GPU floor share of routed units | route table `gpu_floor_percent`, cohort `batch-vendor-gpu-floor` | lead, runtime config (slice B) | 0 |
| `provider-stt` queue size | `deploy/ops/prod.yaml` `cloud_tasks.provider-stt` | lead, config-train | previous size |
| Vendor caps, breaker thresholds | route table `RouteConfig`, `BATCH_VENDOR_HEALTH_THRESHOLDS` | lead, runtime config (slice C) | builtin table |

All of these are config, not code constants. Changing one is a values or
config-train change, never a code change.

## GPU floor

The pre-November 20 settings were HPA/baseline 4 and node minimum 0
(`--total-min-nodes 0`). Release may restore those settings only as part of an
explicit rollback of #25842’s capacity policy approved by the Pipeline owner.
That rollback removes the six-node stockout protection.

**Target bounds (2026-12-09): baseline/min 6, max 24, and a `batch-pipeline-pool`
total minimum of 6 and total maximum of 24.**
Keep the live HPA at min 6 / max 12 while the pool's total maximum is 12
(read 2026-12-13, with total minimum 6; it was 24 only during the temporary
expansion of 2026-12-10 to 2026-12-12). Apply those bounds by patching the live
HPA directly when only the bounds need changing. A full Helm roll at that pool
size requires a ceiling of 12 from the start (see below). The chart's ceiling
of 24 requires the pool's total maximum to reach at least 24 first.

Use `preserve_live_worker: true` for image rolls. It changes only the worker
image and preserves the live HPA bounds, Deployment replica count and rollout
strategy. The last full Helm roll was 2026-11-13. Every worker deploy since then
used the preserve-live image path, and the live HPA bounds were patched by hand.

**The floor is 6 by owner decision (2026-12-09), on cost.** A floor of 12 was
committed on 2026-12-01 and never applied. Six more always-on L4 nodes cost at
most 6 x $0.8536/h, about $3,700 a month at list price (less by every hour in
which demand holds them anyway), and subscription margin is negative. Over
2-9 Dec the floor did not bind: the HPA asked for its maximum of 12 in every
hour the worker ran (it was stopped for about two hours on 5-6 Dec; the ready
count never fell below 9,596, far above 12 x 41), so the fleet stood at 12 with
the floor at 6 and the two floors cost the same. The floor matters again once
the HPA scales in overnight. What 6 gives up is the case made for
12 on 2026-12-01, kept here as the record of that cost:

- **Need.** The busiest hour of each normal weekday (16-30 Nov, 12:00-24:00Z)
  needs 12.5 to 14.7 workers at the yield measured at saturation.
- **Nodes cannot be bought on the day.** Workers were Pending on all 15 days.
  While they were, the fleet gained about one node an hour on 16-23 Nov and
  less than half a node an hour on 24-30 Nov; on 28 Nov it gained none for
  eight hours. Demand doubles between 11:00Z and 16:00Z, about one and a half
  workers' worth an hour, so a fleet that starts that ramp at 7-10 workers
  (23, 24, 25 and 30 Nov) stays short for the whole working day.
- **So the capacity has to be standing before the ramp.** An L4 stockout fails
  scale-up but does not take back running on-demand nodes, so whatever is
  standing when it starts is what batch has until it ends.
- **Why the proposal was 12 and not more.** 12 was the pool's total maximum when the
  floor was proposed (read 2026-12-01). A floor or a ceiling above the pool maximum
  leaves the extra workers Pending for good, so raise the pool maximum first,
  then the HPA maximum with it, never ahead of it. David set the HPA maximum to
  12 on 2026-12-01 for that reason: the earlier ceiling of 16 left four workers
  Pending for good and blocked any rollout that waits for every desired replica.
- **Why a ceiling of 24 (target until applied).** On 2026-12-01 all 12 workers
  were saturated all day while about 1.5 million ready units waited in the
  recent class (median wait about 5 hours). With the ceiling equal to the floor
  the fleet cannot grow into a backlog like that. The ceiling of 24 lets the HPA
  add up to 12 more workers once the pool's total maximum is 24. Regional L4
  quota in us-central1 is 160 with 12 in use (read 2026-12-01), so quota does
  not block 24. What it does not do: at about one new node an hour or slower
  (above), it drains a backlog that lasts hours and does not help the first
  hour of a peak. Only standing workers help the weekday ramp.
- **Ceiling cost and scale-in.** A ceiling costs nothing until the HPA uses it;
  each extra L4 node is $0.8536 an hour at list price while it runs. Scale-in
  is unchanged: one worker per 10 minutes after the 30-minute window, so a fleet
  at 24 is back on 12 about two to two and a half hours after the backlog clears,
  and on the floor of 6 an hour after that.
- **Pending workers and rolls.** Between the standing node count and the
  ceiling, a worker the HPA asks for is Pending until GCE delivers its node.
  A rollout that waits for every desired replica cannot finish while one is
  Pending, so roll the worker when none is (checklist below).
- **Cost and effect of a floor of 12.** About 27% more worker node-hours than ran over 16-30 Nov.
  In a replay of those weekdays the mean wait for a lease in the peak window
  about halves against what really ran. It does not reach zero: the three
  busiest days still need 14-15 workers for a few hours. Closing that gap takes
  a higher pool maximum (floor 14, about 48% more node-hours) or more units per
  worker.
- **Applying a higher floor, if the owner approves one.** Raise the HPA minimum
  while that many nodes are already standing (a weekday evening), then the pool
  minimum. Raised at the nightly low, the extra nodes must be bought from GCE at
  the rates above.
- **Applying the ceiling.** Before any full Helm roll, verify the node pool's
  total maximum and check the HPA ceiling rendered by the exact values and
  overrides for that roll. At a pool maximum of 12, defer full Helm rolls until
  Release has an approved procedure that applies a ceiling of 12 on the initial
  upgrade. Use preserve-live for image rolls and a live HPA patch for bounds-only
  changes. The manual `standard` workflow applies the chart's ceiling of 24, so
  wait until the pool's total maximum is at least 24 before using it. Check
  demand before raising the ceiling. At the sustained demand seen on 2-9 Dec,
  the HPA could request 24 workers around the clock.
- **Ceiling rollback.** Set the HPA maximum to 12 with a live HPA patch.
  This is a tuning rollback and keeps the floor of 6. An HPA maximum lowered
  below the live count removes the extra workers at once, not one per 10
  minutes; they drain and their leases retry. The pool maximum may stay at 24.

The floor of 6 (2026-11-20, David, superseding D4's floor 4 of 2026-11-06) is
stockout insurance only: over the three days before that change the HPA never
asked for fewer than 6 workers, so it added about zero machine-hours.

Incident SCA-3274 (2026-11-20) is why the node minimum and the roll strategy sit
beside the HPA floor. A preserve-live image roll under `Recreate` stopped all ten
workers at 04:14Z. Nine exited within a minute; one hung for its full 1500 s
grace, and Recreate creates no replacement until every old pod is gone. The
cluster autoscaler removed the nine empty L4 nodes ten minutes later, into a
three-zone stockout, and the pool sat at one node for about 40 minutes. The HPA
floor did not help: it counts pods, and Recreate had deliberately removed them.

- **Roll strategy:** RollingUpdate with `maxSurge: 0` (never a surge GPU; each pod
  requests a whole `nvidia.com/gpu`). A replacement is created as soon as its
  predecessor is told to stop and takes the freed node seconds after that pod
  exits, so no node is idle long enough for scale-down. `rollout.maxUnavailable`
  bounds how much capacity drains at once. Production rolls one worker at a time
  (`1`, David 2026-12-02). At the six-worker floor, five workers are Ready
  during each of six steps. At an estimated 2–2.5 min per step, the roll takes
  about 12–15 min, inside the deploy workflow's 90-minute rollout wait. The chart
  default, 50%, is two drain-plus-startup waves.
- **Paused Deployment:** the preserve-live helper refuses a paused worker
  Deployment (inventory and deploy). A paused Deployment admits an image patch but
  never rolls it; on 2026-12-02 a hand canary left it paused and two deployer rolls
  timed out with nothing replaced. Resume it (`kubectl rollout resume`) first.
- **Node minimum:** the pool minimum equals the HPA floor, so even a roll or
  manual action that removes every pod cannot return those nodes. With
  `locationPolicy: ANY` the minimum is regional, not per zone.

These approved bounds are not full-volume capacity qualification. The historical
3.7x replay's 4/16 hot-minute and catch-up witnesses retain their original
bounds. Even with the former 6/12, the synthetic 12 chain-second/second step
does not catch up within the model's 90-minute window (12 workers at its 0.93 per-worker ceiling
provide 11.16 chain-seconds/second). At the target 6/24 the same model catches
up in 13 minutes (12 from a floor of 12), but it assumes a new worker serves five minutes after the HPA
asks; with L4 nodes arriving at about one an hour that is what the ceiling
permits, not a prediction. Assess actual demand, scheduling and
throughput before expansion; do not change the live bounds to clear a replay.

Current operator checklist:

1. Before a worker roll, confirm HPA min 6, an HPA maximum
   no higher than the pool's total maximum (24 once the pool maximum is 24; 12 until then),
   the pool's total minimum 6,
   the Deployment strategy RollingUpdate with `maxSurge: 0`, and at least 6 Ready
   on-demand L4 nodes. If workers are Pending on an L4 stockout, a roll still keeps
   its nodes, but prefer to wait: a hung drain holds that slot for up to 480 s, and
   a rollout that waits for every desired replica does not finish while a worker is Pending.
2. Use the preserve-live path for image rolls. For a full Helm roll, check the
   rendered HPA ceiling against the pool's total maximum before applying it.
   At a pool maximum of 12, defer full Helm rolls until Release has an approved
   procedure that applies a ceiling of 12 on the initial upgrade. Use a live HPA
   patch for bounds-only changes. Keep chart `replicaCount` and
   `autoscaling.minReplicas` at 6 and the node minimum equal to the floor. Let
   Helm preserve the live replica count during an outage.
3. Use the current chart's scale-in policy. The older sizing, prices,
   recommendations and scale-in procedures below are dated evidence only.

### Self-adjusting scheduled floor (2026-12-22)

The third batch HPA signal, `omi_batch_pipeline_scheduled_floor_replicas`, holds a
weekday floor (Mon-Fri 08:00Z to Tue-Sat 04:00Z) and an off-peak floor. The static
values are 10 and 6. David approved a measured floor on 2026-12-22 (SCA-5987):

- `omi-batch-gpu-auto-floor` under `additionalPrometheusRulesMap` in
  `charts/monitoring/kube-prometheus-stack/prod_omi_monitoring_values.yaml` records HPA
  demand in L4 workers every 5 minutes. Each floor is the 7-day p95 of its own hours,
  clamped to 4-14 on weekdays and 3-8 off-peak. The 0.56 HPA target is the only headroom.
- The adapter reads `omi:batch_gpu_auto_floor_replicas`. While that series is absent or
  15 minutes old, or its hours have under 24 h of samples, the floor is 10 or 6.

**Limits to know before trusting it:**

- **The window is shorter than 7 days.** Prometheus drops data at 80 GB. The replica the
  adapter reads held 5.0 days on 2026-12-22. At 5 days the off-peak half has under 24 h of
  samples from Saturday 00:00Z to 12:00Z, so Saturday starts at 6.
- **It follows a holiday down.** Mon 2026-12-21 alone would give 6. The first normal
  Monday after a quiet week starts from the quiet week's floor. Before that Monday, go
  back to the static floor (below).
- **A saturated backlog reads as demand.** With a full queue the signal grows with the
  fleet (GMP, week of 2026-12-07: p95 13 with 12 workers, 20-21 on the two days the
  ceiling was 24). The clamp is what bounds it.
- **A floor above the HPA maximum does nothing.** The live maximum was 12 on 2026-12-22,
  so 13 and 14 hold 12 workers until the pool maximum and then the HPA maximum are raised.

**Holiday rollout:** install the recording rules first: dispatch
`gcp_cloud_run_metrics_egress.yml` from `main` with `environment=prod`, `scope=all`,
`import_grafana=false`, `adapter_only=false`. It does not touch the adapter. Switch
the adapter only after a normal weekday is in the window (2027-01-05 to 2027-01-08).

**Back to the static floor:** remove the `omi-batch-gpu-auto-floor` entry from
`additionalPrometheusRulesMap`, merge, and dispatch the same workflow with the same inputs.
Helm deletes the PrometheusRule and the adapter answers 10 or 6 within 15 minutes, with no
HPA, adapter or pod change. Restoring the entry resumes from the samples already recorded.

Alerts in `alerts/batch-gpu-capacity.json`: `omi-batch-gpu-ramp-pending` (Pending worker
in the weekday ramp), `omi-batch-gpu-fresh-wait-rising` (fresh first-lease p95 over 102 s)
and `omi-batch-gpu-floor-at-cap` (weekday floor at 14 for 2 h). The wait alert is
agent-tier and silent on Telegram, because it fired 8 times in a 5-day replay. The other two
reach Telegram.

### Earlier four-worker sizing (2026-11-01)

**Historical evidence only: every value and procedural recommendation in this
subsection is superseded by the current checklist above. Do not execute these
older rollout, floor-change or scale-in instructions. This historical subsection
ends at `provider-stt queue`.**

David's requirement (11-01): keep GPUs even when a vendor is cheaper, because
Modulate has outages. Modulate had six hard or degraded events in six weeks;
L4 stockouts in us-central1 come weekly to biweekly and eventually hit every
zone. A stockout fails scale-up, but on-demand nodes already running are not
taken back. So the floor has to be standing before an outage. A floor that
waits to scale up when the vendor dies fails in exactly the window it is for.

- **Value: 4 on-demand L4 workers** (`g2-standard-8`), HPA min 4 / max 16,
  pinned to `batch-pipeline-pool` (OD). Spot never holds the floor: L4 Spot
  has billed above on-demand (N6, 10-26) and disappears in stockouts.
- **Cost (list):** 4 × $0.8536/h ≈ $82/day, about $20.5/day above the old
  floor of 3. The premium over sending those hours to Modulate depends on
  yield: about $17.8/GPU-day at today's 2.65 audio-h/GPU-h, falling to about
  $8 at 12 audio-h/GPU-h (estimate; vendorscope-ops section 2).
- **What it covers (estimate):** about 10% of supported-language audio at
  today's starved yield, about 45% at the 11–13 audio-h/GPU-h target. Fresh
  and recent work is served during a full Modulate outage, and deep work waits
  with its audio retained. A 4h outage leaves about 232 audio-h of backlog,
  which drains in about 2h after the vendor recovers.
- **Node pool:** the GKE pool minimum must be at least the floor, with no
  zone policy that strands it (ANY across a/b/c). Before the first worker roll
  that carries floor 4, confirm at least 4 Ready on-demand nodes. On 11-01 the
  pool had 5 Ready nodes while a/b/c were stocked out, so floor 4 fits without
  any scale-up.
- **Changing it:** edit `replicaCount` and `autoscaling.minReplicas` together
  (a chart test pins them equal). The Helm lookup keeps the live replica count
  on upgrades, so the HPA minimum is the floor that binds. Options from the ops
  scope: 2 (fresh only, about $41/day), 4 (recommended), 9 (full supported
  coverage only after the yield fix, about $184/day).
- **Floor share:** the floor is warm only if traffic reaches it. The route
  table's `gpu_floor_percent` sends a stable owner-hash share (cohort
  `batch-vendor-gpu-floor`, its own salt) GPU-first wherever Parakeet can
  serve, whatever the price. Recommended 10–15% once vendor routing has
  any percent. With the builtin table every capable unit is GPU-first anyway.
- **Scale-in:** HPA floor 4, max 16, scale-down 1 pod / 120s after a 300s
  window. Lease fences make scale-in safe mid-queue; never drain the floor by
  hand during an outage.

## provider-stt queue

The C3/C8 transport PR (#24222) creates `provider-stt` at 48 concurrent / 10
per second. Today the handler is synchronous: one dispatch holds one
backend-integration request for the whole vendor call (Modulate client
timeout 300s, `attempts=2`).

Throughput is `min(max_dispatches_per_second, max_concurrent_dispatches / L)`,
where L is the vendor call latency per unit. **L is unmeasured.** Size from
the staging ladder below, then set:

- `max_dispatches_per_second` ≥ 2 × peak unit rate, and no higher than the
  measured vendor rate limit. The queue rate is also what throttles a redrive
  burst after an outage, when every `vendor_held` unit becomes due at once.
- `max_concurrent_dispatches` ≈ 2 × peak unit rate × L p95.

Peak rate by step (estimate: about 205k builtin provider units/day at 100%
batch, plus the vendor-routed share of about 672k supported units/day after a
15% GPU floor share at every step; peak = 2 × mean). The ops scope's 12–16/s
counted supported units only.

| Vendor routing | Units/day | Peak/s | Dispatch/s | Concurrency at L = 3 / 5 / 10 / 20 s |
| --- | ---: | ---: | ---: | --- |
| 0–1% (builtin, draining) | ~211k | ~4.9 | 10 (as created) | 29 / 49 / 98 / 196 |
| 5% | ~234k | ~5.4 | 11 | 32 / 54 / 108 / 216 |
| 25% | ~348k | ~8.1 | 17 | 48 / 81 / 161 / 322 |
| 100% | ~776k | ~18 | 36 | 108 / 180 / 360 / 720 |

48/10 holds through 1% if L ≤ about 5s, and through 5% if L ≤ about 4s (at
1.85× dispatch headroom). Resize before 25% using the measured L. The handler runs the delivery on the shared `sync` executor (16 threads per
instance), so one backend-integration instance holds at most 16 vendor calls
at once. Its cap of 50 instances (concurrency 40) gives 800 threads, shared
with other integration work. At 100% and L = 10s, 360 held calls need about
23 instances, roughly 45 vCPU or $100/day of Cloud Run time (estimate). That
is about the size of the vendor bill for the same traffic. If the measured L
p95 is above about 5s, the stage needs async submit-and-poll before 25%. That
is slice D's change, not a bigger queue. Alarm on queue age p95 over 15 min,
never on depth; depth is unbounded by design.

The `provider-stt` entries arrive with #24222: prod at 48/10, and staging's
`staging-provider-stt` (created at 16/5 by `deploy/staging/create_queues.sh`)
raised to the same 48/10 by the config-train. From then on
`test_config_train.py::test_staging_mirrors_prod_except_names` holds the two
equal, so every resize lands in both `deploy/ops/prod.yaml` and
`deploy/ops/staging.yaml`.

## Staging rate-limit ladder (vendor limits are unknown)

Neither vendor's rate limit is in our records. Find them on staging only,
never with a burst in prod.

1. Preconditions: `staging-provider-stt` exists at the #24222 size; the lead
   raises it for the window only (staging config-train) and restores it after.
   Each rung sets `max_concurrent_dispatches` to its C and
   `max_dispatches_per_second` to at least C / L, where L is rung 1's measured
   latency (50 per second covers every rung down to L = 1s). A rung whose
   dispatch rate caps its in-flight count below C is not a measurement.
   Slice C's breaker is on in staging. Synthetic 30s units (non-speech and
   speech fixtures, no user audio).
2. Audio budget: a rung of C concurrent calls at latency L sends C / L units/s,
   so 10 minutes of 30s units bill about 5 × C / L audio-hours. The full
   ladder (5 + 10 + 25 + 50) bills about 450 / L audio-hours: about 150
   audio-h (~$4.50 on Modulate list) at L = 3s. Set the staging route table's
   daily cap above that total. A cap hit ends the ladder early and measures
   nothing, so it is not a clean rung.
3. Rungs: 5 → 10 → 25 → 50 concurrent, each held 10 min, Modulate first, then
   Soniox ($0.12/h list), with 2-minute rungs to keep its bill
   near $3 at L = 3s.
4. Record per rung: 429 count and share, 5xx share, timeout share, L p50/p95,
   integration CPU s/unit, and vendor audio-seconds billed (from
   `omi_batch_pipeline_vendor_attempt_audio_seconds_total`).
5. Stop at the first rung with 429 ≥ 1% or 5xx ≥ 5% sustained for half the
   rung, or when L p95 doubles from rung 1. The last clean rung is the
   measured ceiling.
6. Set the prod queue from section "provider-stt queue" at no more than 50% of
   the measured ceiling, and record the receipt beside the change.

Budget the window from the real ceiling of the staging tools (queue drain
rate, Job timeouts) before scheduling it.

## Failover drills

**Hermetic drills (step 0, before any prod percent).**
`tests/unit/test_batch_vendor_outage_drills.py` runs every case below on the
real admission, slice C health, provider stage, GPU scheduler and merge, with
fake vendor HTTP and fake GPU workers (`testing/vendor_drill.py`). Each drill
checks custody, owner order, privacy before every POST, paid-once per vendor,
no double write and the breaker gauge. Two known gaps remain pinned there,
not hidden: under paid-once, a unit every permitted vendor has billed a
failure ends `failed_held` (the outage's first few units before the trip, and
the unit each failed half-open probe carries, about one per 30 s per vendor);
and turning `BATCH_VENDOR_ROUTING_ENABLED` off during an outage returns new
units to today's terminal failure. The breaker opens on 3 funds refusals, on
the volume rate, or on 5 failures with no success in 5 minutes at any volume.
The target for each case was zero 5xx, zero custody events, zero
paid-intent violations and no `failed_held` with a vendor cause:

| Case | Expect |
| --- | --- |
| Modulate down (5xx / timeout) | breaker opens; new units go to GPU where capable, Soniox once otherwise, else `vendor_held` |
| Modulate funds refusal (402) | route unhealthy on first refusal, page; no retries fan out |
| Soniox down while Modulate down | GPU-capable units take the ring; the rest are `vendor_held` with audio retained |
| All vendors down | only `vendor_held` and the GPU ring; nothing terminal |
| Recovery | half-open probe, close, auto-redrive drains holds at the queue rate |
| Late result after failover | merges once; the late token settles as superseded |
| L4 stockout (no scale-up) | configured standing floor keeps serving; HPA does not hammer scale-up |

**Prod drill (step 2, 1% cohort, lead-run, low peak).** Force the Modulate
breaker open for the cohort through slice C's thresholds config, hold for 30
min, then restore. Pass: shed to GPU/Soniox/`vendor_held` as above, zero
intake 5xx, zero T1 events, holds drained within 1h of close. A receipted real
outage counts as the drill for its step. Repeat at 25% at low peak.

## Guard interlocks (must hold before any provider traffic)

Lead ruling `d914f8` (11-01): **no legacy draining cohort and no provider
traffic in prod until F1 and F2 are fixed and adopted** in the observer. Vendor
routing above 0% additionally needs F3 adopted, because only then can
`vendor_held` units exist and age past the 2h backstop. These
findings come from offline tests at 150k units against the observer's own
predicates:

- **F1 (T4, hard):** route proof is read only from GPU-worker logs
  (`event=batch_language_route surface=worker`). Provider units complete on
  Cloud Run and leave none, so each completed provider unit counts as
  `T4_completed_without_route_proof`. Fix (observer, omi-workspace
  `observer_scaling/provider_evidence.py`): accept the durable job-document
  proof, meaning the admission-stamped `stt_route` (`provider`) plus a
  `provider_intent` settled without `failure` and, once multi-vendor attempts
  exist, a matching `ok`/`silence` attempt. Keep those fields stable in the
  provider stage.
- **F2 (T2, blind):** a provider-cause `failed_held` unit has no VAD receipt,
  so T2 can never be CLEAN. The observer already reads
  `measured_held_vad_speech_seconds` / `worker_vad_receipt` from the job
  document. Fix (provider stage): write the CPU Silero measurement on the
  failed-held settle, as quarantine recovery does.
- **F3 (T3 and the 2h backstop):** `vendor_held` units count as wedges and
  against ADR-0001's 2h backstop, which `trips.toml` still marks as rollback
  authority. Any exclusion must be bounded by `is_vendor_policy_hold` (redrive
  due plus the stale grace), so a dead redrive still alerts. The lead decides
  the bound before it is coded.
- **F4 (in-cluster batch verdict):** `batch_pipeline_store.oldest()` skips
  allowance/vendor holds and dispositioned rows; past 500 exempt rows it reports
  an incomplete NaN age (BLIND). Overdue vendor redrives still count as real
  commitments; a saturated live-hold prefix pages the blind alarm instead of
  inventing `uncommitted_job_age_over_30m` from a hold.

Provider units never enter `ready_for_capacity`, so they cannot buy GPUs
through the HPA. `vendor_held` units that reroute to the ring do.

## Rollout order

Follows vendorscope-ops section 5. Each step is one write to roll back.

0. Preconditions: #24222 queues live; slices A–D merged dormant; F1, F2 and
   F3 adopted (above); staging drill table green; staging ladder receipt; current
   floor 4 live with at least 4 Ready OD nodes, HPA max 8.
1. Shadow at the current batch percent: decisions counted, routing unchanged.
2. 1% vendor routing with floor share on, plus the prod drill.
3. 5% → 25% in lockstep with the batch and draining-cohort steps (vendor
   percent ≤ batch percent). Resize `provider-stt` from the measured L before
   25%.
4. 100%: daily caps armed, floor standing.

Rollback at any step: vendor routing percent → 0 (or the kill switch), which
serves the builtin table, today's routing. Units in flight finish on their
stamped route, and held units keep their audio.

## Overflow when the GPU floor is full

Selection treats GPU as always healthy, so without overflow a saturated ring
only queues (audio kept, transcripts late) while the HPA buys on-demand nodes.

**One rule for every recording (SCA-5986, David 2026-11-30).** A GPU unit that
has waited for the GPU longer than `BATCH_VENDOR_OVERFLOW_ENTER_SECONDS`
(default 1200, measured from `max(enqueued_at, available_at)`) moves to a
vendor, oldest first, whatever its priority, but only into a free vendor
in-flight slot. The GPU keeps serving in priority order; the vendors take
whatever has waited longest. A unit that does not fit stays in the GPU ring
and waits for the GPU or the next free slot; it is never held or failed for
lack of a slot. This replaced admission-time overflow, which started the
newest units of saturated priorities on a vendor with no bound on volume and
tripped the 2026-11-30 ramp (Modulate slowed under about 4x our usual
concurrency, then Soniox answered 429s).

**Production values (target until applied; 2026-12-01).** The prod overlay
sets `BATCH_VENDOR_OVERFLOW_ENTER_SECONDS=600` and
`BATCH_VENDOR_HEALTH_THRESHOLDS={"vendors":{"modulate":{"max_in_flight":64},"soniox":{"max_in_flight":20}}}`
on backend-sync, backend-sync-backfill and backend-integration.
Until that train serves, production runs
the code defaults: 1200 s, 16 Modulate and 6 Soniox slots. Why, limits and
rollback:
[change note](../listen_pusher_pipeline/changes/2026-12-01-batch-vendor-overflow-ten-minutes.md).
Before the train: check Modulate's prepaid balance and auto top-up (credits
ran out on 1 Dec, about 15:00 to 17:10 UTC).

**Upload gate on backend-sync (SCA-5315, restored 2026-11-30).** A FRESH-lane
upload admitted on backend-sync is not stamped. Instead, while its priority
class reads saturated (the sampler below; priorities from
`BATCH_VENDOR_OVERFLOW_PRIORITIES`, `fresh,recent` on backend-sync), a new
English unit starts on a vendor at admission and waits in `provider_pending`
for a slot. Every other admission (the backfill lane, backend-sync-backfill)
is stamped for the pump. The gate reads the same enter seconds: at 600 a class
reads saturated from a 10-minute backlog and stops below 5 minutes.

- **Who may move.** Admission stamps `overflow_language` on a unit it starts
  on GPU by row order or price inside the vendor-routing cohort, with legacy
  `draining` or `dark`, when the table lists a primary vendor for its
  language. The GPU floor share, GPU-only languages and units admitted before
  the stamp never move. The cohort is re-checked at the current percent, so a
  ramp rollback stops new moves.
- **The move** (`utils/batch_pipeline/overflow_pump.py`): one transaction
  re-reads the unit and moves it only if it is still `ready`, admissible,
  `compute_decision: unattempted` (no GPU allowance reserved), past the
  threshold and its owner queue's head. It pops the head as a lease does,
  writes the provider route admission-time vendor starts wrote
  (`provider_reason` none or byok), bumps the owner revision and arms the
  provider-stt outbox row.
  It also writes the merge class provider admission writes for the same
  upload (`fresh_capture` within a day of capture, with `late_upload` past
  ten minutes), because the ordered merge holds a provider row that is not
  fresh. A unit that would not be fresh on the vendor route does not move
  while that hold applies: it loses its stamp and stays on the GPU.
- **Pacing.** At most one pass every 5 s fleet-wide (Redis token), triggered by
  every provider-stt delivery and by the `enrichment-maintenance` sweep (every
  2 min, the bootstrap). A pass reads 3 indexed queries of at most 40 rows when
  something has aged, 3 reads when nothing has, and nothing when no vendor has
  a free slot. It logs `event=batch_vendor_overflow_pump rows_scanned=N moved=M`
  (`settled=` and `deferred=` follow). `deferred` counts privacy-blocked rows the
  fence-exempt `defer_privacy_blocked_overflow` took out of the scan: it changes
  `overflow_due_at` only, for `RECORD_DRAIN_PRIVACY_DEFER_SECONDS` (900 s; 0 turns
  it and the record drainer's defer off). See
  `docs/listen_pusher_pipeline/changes/2026-12-09-overflow-pump-privacy-defer.md`.
- **Vendor slots.** Each vendor has a fleet-wide in-flight bound, a Redis
  sorted set `vh:v1:<service>:inflight` (600 s lease per unit). The pump takes
  the slot before its move; the provider stage takes or renews it at the mint
  for all vendor traffic (overflow and unsupported languages) and gives it
  back at settle, hold or terminal. Defaults: Modulate 16, Soniox 6 (11-30
  measurement: Modulate's breaker opened near 35-45 in flight, Soniox 429s
  near 7). Production target: 64 and 20 (2026-12-01: the slots sat at their
  limit for 30 hours at about 4.4 calls a minute per slot; the vendors'
  own limits are 500 concurrent requests on Modulate and 50 concurrent
  transcriptions on Soniox). Tune per vendor with `max_in_flight` in
  `BATCH_VENDOR_HEALTH_THRESHOLDS`. Without shared state a slot fails closed
  (the unit waits), as the caps do. Gauges `omi_batch_pipeline_vendor_in_flight`
  and `_in_flight_limit`; counters
  `omi_batch_pipeline_vendor_overflow_diverted_total{provider,priority}` and
  `omi_batch_pipeline_vendor_slot_waits_total{provider}`.
- **Latency breaker.** A call is slow against `latency_degraded_s` (30) plus
  `latency_degraded_per_audio_min_s` (15) per audio minute, and open against
  120 plus 60 per audio minute, so a long recording is not read as a slow
  vendor.

**Legacy capacity fallback** (owners whose legacy sync is still `on`; lead
ruling ec4a93) reads the FRESH saturation sampler
(`utils/batch_pipeline/gpu_overflow.py`, shared with the upload gate above): while the oldest admissible FRESH unit
is at least `BATCH_VENDOR_OVERFLOW_ENTER_SECONDS` old with at least
`BATCH_VENDOR_OVERFLOW_MIN_READY_UNITS` (300) waiting (it stops below half of
each), a new fresh upload stays on legacy sync, through the same intake exit
heavy-owner exclusion uses, before any custody write. Counted as
`omi_fallback_total{component="sync_dispatch",reason="capacity_full"}`. Kill
switch `BATCH_LEGACY_CAPACITY_FALLBACK_ENABLED=false`.

Modulate overflow is a supported failover path for GPU stockouts and outages
(David 065da8, 2026-11-04), not an emergency step. Kill switch:
`BATCH_VENDOR_OVERFLOW_ENABLED=false` keeps every capable unit on GPU.

Standing table: `backend/deploy/batch-pipeline/vendor_route_table.prod.json`,
`soniox-unsupported-1127` (David 2026-11-27: languages Parakeet cannot serve start on Soniox, Modulate as
failover; no Soniox daily cap, the `omi-batch-soniox-daily-hours` page instead). It succeeds
`en-overflow-1116` (lead2 863cd6/fb423f; David 49b7e4: English-only overflow; David 2026-11-16:
Modulate cap 3,000 -> 5,000 audio-h/day, and prod sets `BATCH_VENDOR_OVERFLOW_PRIORITIES=fresh,recent`
so RECENT English overflows too while its own backlog is saturated; retired 2026-11-30 by SCA-5986's
one oldest-first rule).
- `selection: ordered`, rows `en: [gpu, modulate, soniox]`, `gpu_supported: [gpu]`,
  `gpu_unsupported: [soniox, modulate]`, `*: [gpu]`. English that has waited past
  the threshold moves to Modulate, then Soniox, into free slots. Other GPU-capable languages stay on
  GPU. Languages Parakeet cannot serve start on Soniox ($0.12/h list), with Modulate as failover: on a
  public eval (FLEURS, 12 languages, and ASCEND code-switch), Soniox beat Velma on every language except
  English, where they tie.
- Soniox is a primary (`failover_only: false`), with no daily cap or monthly budget. The
  `omi-batch-soniox-hours-warning` agent rule fires above 900 audio-h in 24 h ($108 at list).
  It stays muted for humans. Compare the admitted language buckets, overflow and Modulate health.
  The separate `omi-batch-soniox-daily-hours` human page fires above 1,500 audio-h in 24 h.
  Both rules require five minutes above threshold. Because Soniox is a primary in the
  English row too, waiting English moves to Soniox's slots when Modulate is down instead of waiting.
  A Soniox outage starts unsupported languages on Modulate.
- Modulate carries a `daily_audio_hours_cap` of 5,000 (3,000 from lead2, Luna
  P1 on #24637; raised by David 2026-11-16 with RECENT overflow). Non-English
  traffic used about 1,000 audio-h/day in Nov 2026, which leaves about 4,000
  audio-h/day of overflow before anything holds (about $300/day worst case). A trip marks Modulate unhealthy for every language
  and holds units with their audio until the window resets; nothing drops.
  `price_usd_per_audio_hour` 0.06 (list) makes $ table-driven.
- Alert: overflow spend above $50/day (David 49b7e4 episode bound) pages. The
  kill is manual: cohort percent 0 or `BATCH_VENDOR_OVERFLOW_ENABLED=false`.
  It is `omi-batch-vendor-overflow-spend` in
  `backend/charts/monitoring/alerts/backend-sync.json`: Modulate audio billed
  to units that chose a vendor over a capable GPU, over 24 hours, at $0.06 an
  audio-hour, so it fires above 833 audio-hours. With 64 Modulate slots full
  (about 285 calls a minute) that is any day whose mean unit is longer than
  7.3 s. Soniox overflow is not in this alert.
- `gpu_floor_percent` 0. Overflow throughput is capped by the vendors' in-flight slots.
- Triggers. Two paths reach a vendor, and they are not the same rule:
  - Stamped overflow (the pump): any stamped unit, whatever its priority, that
    has waited `BATCH_VENDOR_OVERFLOW_ENTER_SECONDS` moves into a free vendor
    slot. Recent and deep units admitted with the stamp do reach a vendor this
    way. Units admitted before the stamp existed (2026-11-30) never move.
  - The backend-sync upload gate (FRESH-lane uploads only): a priority class
    reads saturated when its oldest admissible unit is
    `BATCH_VENDOR_OVERFLOW_ENTER_SECONDS` old with at least
    `BATCH_VENDOR_OVERFLOW_MIN_READY_UNITS` (300) waiting, and is released below
    half of each. While it reads saturated, a new upload of that class starts
    on a vendor at admission.

**Served durably** from the prod runtime overlay as `BATCH_VENDOR_ROUTE_TABLE`
on backend-sync, backend-sync-backfill and backend-integration, so every
backend train re-applies it. `tests/unit/test_batch_vendor_route_table_prod.py`
pins the overlay value to the file's compact JSON and runs the real selection
over it. Healthy and unsaturated, only languages Parakeet cannot serve move (to
Soniox first, Modulate as failover); English, Parakeet languages, blank, `multi` and
unknown route exactly as `resolve_route` does.
`tests/unit/test_batch_vendor_outage_drills.py` drives the real sampler: with
zero GPU workers, English overflows once the fresh backlog passes the enter
age, returns to GPU after capacity drains it, and the kill switch keeps
everything on GPU. Arming is the cohort percent through the runtime ramp
(`batch-vendor-routing`), never env.

Break-glass only (the overlay is the source; a hand-set value is replaced at the
next train): set the same compact JSON on backend-sync, backend-sync-backfill and
backend-integration. A comma-free delimiter is needed because the JSON
contains commas:

```
TABLE=$(jq -c . backend/deploy/batch-pipeline/vendor_route_table.prod.json)
if [ -z "$TABLE" ]; then
  echo "STOPPED: table did not parse; nothing updated"
else
  for s in backend-sync backend-sync-backfill backend-integration; do
    if ! gcloud run services update "$s" --region us-central1 --project based-hardware \
        --update-env-vars "^@^BATCH_VENDOR_ROUTE_TABLE=$TABLE"; then
      echo "STOPPED at $s: run the rollback on the services updated before it"
      break
    fi
  done
fi
```

Each update is checked explicitly (not with `set -e`, which a `||` or `if`
around it would suspend). The loop stops at the first failure and says where,
so the services never stay split between two tables without notice.

Once served, Soniox failover is live for vendor-routed units even at routing
percent 0, because the stage reads the served table. Overflow needs the cohort
too. Arm it through the runtime ramp `batch-vendor-routing` (`ramp_set`, lead2
2026-11-04: 0, then 25, then 100); `BATCH_VENDOR_ROUTING_PERCENT` env is only the
fallback when no ramp row exists (clamped to the batch percent). Rollback: `--remove-env-vars
BATCH_VENDOR_ROUTE_TABLE` serves the builtin table (today's routing); the
durable rollback is removing the overlay line in a backend train.

Watch: `omi_batch_pipeline_vendor_gpu_overflow_active`,
`omi_batch_pipeline_vendor_gpu_backlog_age_seconds`,
`omi_batch_pipeline_vendor_route_decisions_total{reason="gpu_overflow"}` and
the Modulate audio-hours gauge against its cap. Rollback:
`BATCH_VENDOR_OVERFLOW_ENABLED=false` keeps vendor routing but stops overflow;
routing percent → 0 stops both.

## Cohere GPU lane

SCA-11819. `workerd` can send vendor audio to our own Cohere GPU pool first. It is dark until the Omi flag store
has an active `batch_cohere_lane` rule and manual migration `031_cohere_route.sql` is installed.

**What enters.** A Go Batch upload that Python already gave to Soniox or Modulate, with speech measured by the edge
VAD, in a declared `ja`, `ko`, `zh`, `ar` or `vi`. Undeclared languages, `yue`, `zh-HK` and `zh-MO` stay with the
vendor, because the model answers a language it does not know with invented text. GPU (Parakeet) chunks and native
recordings never enter.

**What leaves.** The chunk goes back to the vendor Python chose, as an ordinary first send with its two sends, when:

| Reason (`omi_go_batch_cohere_fallback_total`) | When |
|---|---|
| `queue_wait` | No worker was granted the chunk within 5 minutes of its arrival, or it is longer than the worker accepts |
| `worker_failure`, `released` | The worker reported a failure or gave granted work back |
| `lease_expired` | The worker disappeared after its grant |
| `empty` | The model found no words in audio with measured speech |
| `lane_off` | The rule was deactivated while the chunk waited |

New audio skips the lane (`omi_go_batch_cohere_decisions_total`) while no worker has pulled for 2 minutes
(`unhealthy`), after 5 failures in a row for 5 minutes (`breaker`), or while a chunk has waited 2.5 minutes (`backlog`).

**Turn on.** Release owns these steps. Keep the rule inactive until the worker is ready.

1. Review the migration plan and outstanding manual migrations. Apply `031_cohere_route.sql` with
   the merged build's manual `workerd migrate` path and verify the checksum in `schema_sessionstore`.
   The additive installer skips it. Do not run the SQL alone.
2. Roll every workerd pod after migration. Each checks for 031 at startup. Verify running image digests.
3. Create `batch-cohere-pool` (g2-standard-8, one L4 per node, 1 to 2 nodes, taint
   `omi.ai/batch-cohere=true:NoSchedule`). Install the two scrape jobs, adapter rules and alerts.
4. Dispatch `gcp_diarizer.yml` in standard mode with service `batch-pipeline-worker-cohere` and the
   merged SHA. For development set the environment variable `COHERE_DEV_WORKERD_URL` in GitHub to
   the HTTPS origin of the dev intake. Use synthetic audio. Verify MPS, startup, health, CJK clocks,
   peak memory, a failed request returning to its vendor and scale-up before production.
5. Dispatch for prod. Verify the running image ID matches the published worker digest, probes on
   port 8080 pass, the worker pulls only Cohere and both HPA metrics have samples. Port 8000 is pod-local.
6. Allowlist canary owners before expanding the percentage. For each of ja, ko, zh, ar and vi check
   admission, completion, readable speaker segments, fallback and queue age. Check silence and excluded
   languages stay out. Stop and deactivate on missing speech, wrong-route claims or invalid clocks.

**Turn off.** Deactivate the rule. Admission stops and the queue moves to the vendors within about a minute. Setting
the rule to 0% only stops admission. Work a GPU holds finishes there.

**Roll workerd back** only with the rule inactive and this read-only count at zero. An older build marks a Cohere
chunk failed when its worker is lost, and never claims or moves a waiting one.

```sql
SELECT count(*) FROM session_chunks WHERE route='cohere' AND state IN ('pending','reserved');
```

**Scaling.** One to two replicas. The HPA adds the second when the oldest chunk has waited 60 seconds or the GPU chain
is busy more than 70% of the time. An L4 node can take longer than the 5 minutes a chunk waits, so the vendors carry
the start of a peak. Both limits are starting points until the L4 qualification gives a measured throughput.

**Tickets.** `omi-go-batch-cohere-fallback-rate-high`, `-queue-age-high`, `-pool-not-ready` and `-vram-high`.

## Plays

**Vendor outage.** Confirm the breaker state
(`omi_batch_pipeline_vendor_breaker_state`). Confirm no intake 5xx and no T1
events. On a funds refusal, page David (only he can top up; auto-reload is on).
Leave the floor alone. On close, watch `vendor_held` drain at the queue rate.

**L4 stockout.** The floor holds and scale-up fails. Do not delete or recreate
pool nodes, and do not lower the floor to free quota. Deep backlog is
tolerated; audio is durable while it waits. If the floor itself drops below 4
Ready (a node lost to maintenance), vendors carry the overflow only where
overflow is armed (section above) and only for fresh units; check that no
vendor is also unhealthy before expanding any percent.
