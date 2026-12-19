# Batch worker HPA retune frontier (2026-11-03)

This is the historical search at min 4/max 16. Production moved to min 6/max 16
in #25842 for L4 stockout protection. A floor of 12 (2026-12-01, so the
weekday peak starts with its nodes standing) was committed but never applied;
the owner set the floor back to 6 on 2026-12-09 on cost (capacity runbook). The ceiling
target is now 24; it is not applied until the node pool's total maximum is 24.
The 3h fixture
has mean/max 6.0/6 at a floor of 6 and 12.0/12 at a floor of 12, with zero hot minutes. The search gates below are calibrated for the historical
floor.

The 40/0.6 retune in #24481 was reverted by #24493 before cluster apply: it
starved 35 minutes in the existing 24h max-of-two replay. This replacement uses
**41 ready units / 0.56 chain wall seconds per second**, using the then-live min 4/max 16,
1800s scale-down stabilization and one pod per 600s. Existing replay files and
assertions remain unchanged. Chart tests retain exact target assertions, updated
to 41/0.56 and the latent balanced-mode doubles 82/1.12.

## What the models establish

- **Current-volume fixture:** the 181-minute historical 25% aggregate window
  ending 2026-11-02 02:41Z. The adapter serves deduplicated fleet-summed 10m
  `worker_flight` rates; the fixture's `_per_pod` suffix does not mean an
  individual pod's demand. Hot means fleet 5m demand exceeds 0.85 times replicas.
- **Full-volume sensitivity:** multiply that fixture's fleet totals by 3.7,
  preserving epochs and missing samples. This is a linear model, not an
  observed full-volume run or a production latency measurement.
- **Older 24h fixture:** the separate measured window ending 2026-11-01 15:53Z,
  interpolated to 1436 controller minutes. Zero starvation means replicas times
  its measured 0.56 per-worker ceiling cover demand. Its traffic fraction is
  unspecified; it cannot be called measured full-volume qualification.

The new targets produce current mean/max **4.343/5**, zero hot minutes, and the
floor appears. The synthetic full-volume result is **11.459/16**, six hot
minutes (within the lead's prior seven-minute budget). The older 24h result is
**6.371/15**, zero starvation, and backlog dominance holds. Current step wait is
3.355 minutes with catch-up in 10; synthetic full-volume step wait is 4.302
minutes with catch-up in 20. These model results do not predict that the
production 8.1-pod daily average will become 4.34.

## Bounded search and frontier

Reproduce the historical search from the repository root (offline numerical model evaluation):

```bash
backend/.venv/bin/python backend/scripts/batch_pipeline_hpa_frontier.py \
  --grid all --min-replicas 4 --output /tmp/hpa-retune-v2-frontier.json
```

The coarse grid has ready targets 16..64 by 4, chain targets
0.45/0.48/0.50/0.52/0.54/0.55/0.56/0.57/0.58/0.60/0.65/0.70/0.80,
and stabilization 60/300/600/900/1200/1800/2400/3600 seconds. The refinement
has ready targets 36..44 by 1, chain targets
0.550/0.555/0.560/0.561/0.565/0.570, and stabilization 60..1800 by 60.
The union contains 2,918 distinct configurations. This is a bounded grid,
not a proof of a global optimum over continuous targets. The ranking minimizes
current mean, then synthetic full mean, then older 24h mean.

All rows use one pod per 600s unless specified. Mean/max pairs are replicas.

| Ready / chain / stabilization | Current mean/max; hot min | Synthetic full mean/max; hot min | Older 24h mean/max; starved min | Disposition |
|---|---|---|---|---|
| 32 / 0.5 / 1800 | 4.878/6; 0 | 11.790/16; 5 | 7.198/16; 0 | Reverted-main baseline |
| 40 / 0.6 / 1800 | 4.343/5; 0 | 10.994/16; 7 | 6.306/16; 35 | Rejected: unchanged starvation assertion |
| 41 / 0.56 / 60 | 4.050/5; 0 | 10.326/16; 9 | 5.552/15; 0 | Lowest current mean found; full hot budget exceeded; short window unqualified |
| 41 / 0.555 / 780 | 4.116/5; 0 | 10.829/16; 6 | 6.006/15; 0 | Lower-current-mean sensitivity; short window unqualified |
| 41 / 0.56 / 1320 | 4.166/5; 0 | 11.254/16; 6 | 6.211/15; 0 | Short window unqualified |
| **41 / 0.56 / 1800** | **4.343/5; 0** | **11.459/16; 6** | **6.371/15; 0** | **Chosen with stockout protection and full hot budget retained** |

At the chosen occupancy target, ready 41 is the last integer target passing the
unchanged sustained-step wait bound: ready 42 gives 3.914 minutes, exceeding
2.795 + 1. Occupancy 0.561 already produces starved minutes. Larger targets
cannot be justified by low ASR duty: `worker_flight` includes host serial work
and executor wait. The pump acquires its GPU slot before the timer, so its
second pipeline lane does not double-count slot wait. Worker processes remain
one pending the g2-standard-8 L4 throughput, cgroup-memory, and 24h soak gate.

### Why the numerical minimum is not the shipped setting

The older max replay has two downscale fidelity defects: its allowance permits
one pod down every 60s despite a 600s policy, and it omits recommendations equal
to the current count from stabilization history. It also omits controller
10% tolerance. The three-hour replay enforces the 600s period and tolerance,
but neither historical fixture establishes future L4 stockout recoverability.
Thus lower-window results are reported as candidates, not stockout qualification.
The existing 1800s chart assertion and policy are retained. No existing replay
engine or acceptance assertion was altered to make a candidate pass.

Policy sensitivity at ready41/chain0.56/window60 gives identical current
mean/max 4.050/5, with zero hot minutes. Synthetic full mean/hot results are:
1/60s = 8.552/11, 1/300s = 9.663/10, 1/600s = 10.326/9,
1/1200s = 10.475/8, 2/600s = 9.547/10. The 1/1200s case also fails
shed-from-12. Faster policies exceed the prior full hot budget and are not
qualified by the unchanged policy tests. None is shipped.

## Full-volume capacity limit and staged apply

Peak synthetic 5m demand is 14.998 chain seconds/second. Sixteen pods supply
13.6 at the 0.85 hot line; **18 are necessary** at that threshold, even before
provisioning delay. No target/window combination can give zero hot minutes at
that peak with max16. At the separate 0.93 measured ceiling even 17 are needed.
A capacity bound is not proof that raising the ceiling alone guarantees zero
hot minutes. The mathematical full-volume zero-hot goal is unresolved; do not
expand traffic based on this PR.

The lead applies at current volume only. First confirm pending timeliness
rules and both composite indexes are active/READY per
[the projection runbook](../charts/monitoring/batch-projection/README.md).
Capture private live values/manifest/image; reconcile any min6/max12 overrides
against the production floor of 6 and the ceiling in force (target 24; 12 until applied). Render the merged chart with production values,
keep the worker image, runtime bindings, profiling-on and 1500s drain intact,
and inspect the two targets, min/max, OD placement and downscale behavior before
Helm upgrade. The adapter is unchanged; compare privately captured live rules
using `backend/scripts/diff_prod_adapter.py` rather than redeploying it.

Watch one complete shed cycle plus 24h: useful completed audio per pod-hour,
throughput and admission-to-terminal timeliness, pending age, pull backoff,
and T3/hard-3 signals. Historical fresh-history shedding from 12 to 5 within
60 minutes is a test result; live retained recommendations can delay the cycle.
ADR-0001's T3 age floors are >900s obligation / >1800s job, with the cohort
freeze/rollback rules stated there. Its hard-3 backstops are p95 >30 minutes for
30 minutes, any admitted unit 2h without terminal state, and >5% wedged for 30
minutes with >=20 admitted. The in-cluster guard currently trips custody/proven
speech loss and treats wedges/latency as alert-only; the lead must confirm the
separate observer and response authority, not assume automatic hard-3 rollback.

Roll back on timeliness/throughput/T3 regression to targets 32/0.5, keeping
the floor of 6 and the ceiling in force (this is a target-only rollback; rolling back the ceiling is a separate step
that restores maxReplicas to 12), window1800 and 1/600s, e.g. on the same reviewed Helm upgrade command:
`--set autoscaling.targetQueuedUnitsPerWorker=32 --set-string autoscaling.targetChainBusyPerWorker=0.5`.
Alternatively restore the captured known-good release after inspecting its
values/image. The adapter need not change. Before streaming retirement doubles
batch volume, the lead decides whether to qualify maxReplicas above16; this PR
does not raise it. No cluster access or production changes were made here.

2026-12-01 note: the production values carried a ceiling target of 24 with a
floor of 12. In the same synthetic 3.7x model a fleet held at 12 has ten hot
minutes; at 12/24 it peaks at 18 workers (mean 14.64) with none. The model adds
two workers a minute and they serve at once, while L4 nodes arrived at about one
an hour when the fleet was short (16-30 Nov), so this is what the ceiling
permits, not full-volume qualification.

2026-12-09 note: the floor in the production values is 6 again (owner decision
on cost). In the same model at 6/24 the fleet peaks at 18 workers (mean 12.30)
with two hot minutes, and a fleet held to 12 has twelve hot minutes against the
ten above. The 4.05 -> 12 chain s/s step is caught in 13 minutes (12 from a
floor of 12) with a worst wait of 3.7 minutes (0.7).

## GPU stage chain signal (SCA-5987, 2026-12-17)

`autoscaling.useGpuStageBusy` (prod: `true`) moves the HPA's chain metric from
`omi_batch_pipeline_gpu_chain_busy_seconds` (worker_flight: wall time holding
the per-process GPU chain lock, including host work under it) to
`omi_batch_pipeline_gpu_stage_busy_seconds`. Target, floor, ceiling and the
claimable metric are unchanged. Rollback: set it `false` (HPA-only, no pod restarts).

Per worker process, the adapter rule computes:

- **GPU time:** `vad+asr+diarize` seconds/second × `worker_flight / (worker_flight + worker_flight_deep)`.
  Idle-only deep release buys no GPU, exactly as before; mixed windows count
  only the non-deep share.
- **Lock backstop:** never below `0.66 × worker_flight`. A pod whose busiest
  process holds its lock 85% of the time (`HOT_CHAIN_PER_WORKER`, the queueing
  threshold in the retune replay) still reads the 0.56 target. The GPU share of
  chain time was about 0.3 on 12-13..12-16 (untimed host work in the ASR phase)
  and 0.61-0.83 on 12-17. GPU time alone would have sized those days at 6-9.6
  daytime pods against 12; the backstop holds 10.4-11.9.

The fleet sum counts each pod once. The normal calculation, fleet GPU share
and fallback require a successful `batch-pipeline-worker-metrics` scrape
(`up == 1`) less than 60 seconds old, matched by namespace and pod. This
15-second scrape continues when the Python scheduler and its QueueMetrics
are disabled (#29008). Old rates from departed pods cannot mask a timer failure.
If the fleet's GPU timers vanish or read under 5%
of flight time (7-day 5-minute minimum 0.17), the rule serves 1.0 per fresh pod,
which recommends 1.8× current replicas and reaches `maxReplicas` in about three
minutes. If no pod is fresh, the metric is unavailable, as before: the HPA
holds and the claimable metric can still scale up.
`backend/tests/promql/batch_gpu_stage_busy.py` proves each case with promtool.

### Release order for #29046

1. Confirm #29022 on ready primary worker images and verify the bounded
   claimable census before queuing the HPA change.
2. Release must upgrade `prod-omi-prometheus-adapter` separately. The worker
   deployer does not update this ConfigMap. Check the rendered rules against
   the live adapter with `scripts/diff_prod_adapter.py` before applying.
3. With the old HPA still active, verify the rule in the live ConfigMap and
   query the external API. Require one fresh, nonnegative value consistent
   with the direct Prometheus query. Stop on an error, empty or stale result.

   ```sh
   kubectl get --raw /apis/external.metrics.k8s.io/v1beta1/namespaces/prod-omi-backend/omi_batch_pipeline_gpu_stage_busy_seconds
   ```

4. Only then apply the worker Helm HPA change with `preserve_live_worker`
   disabled. Verify the diff is HPA-only and the HPA reads the stage metric
   at 0.56. To roll back, set `autoscaling.useGpuStageBusy=false` and confirm
   the chain metric is active before removing any adapter rule.

**Replay** (ro-prod, 24 h ending 2026-12-17T21:15Z; chain signal alone through
the controller: 10 % tolerance, +2 pods/min, 1800 s stabilization, 1 pod/600 s):
238 → 213 pod-hours (−11 %); daytime 15–21Z mean 11.8 → 11.2 pods. Live replicas
were 12/12 all day because claimable was pinned (#29022). The new signal reads
5–12 % above DCGM GR active by day. With the target kept at **0.56**, every
hour's replicas cover that hour's measured all-engine demand (capacity finding,
71 audio-h per L4-h): peak 20Z 11.5 vs 9.6 pods, 15Z 8.8 vs 7.6. The
12-16 21–22Z surge (16–17 pods needed) exceeds both signals; there the fresh
backlog (3–9 k units) holds 12 through the claimable metric. Raising the target
would take the peak margin below 15 %, so it stays.
