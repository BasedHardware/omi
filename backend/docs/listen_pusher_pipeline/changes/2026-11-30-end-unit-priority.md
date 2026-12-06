# Sync upload tail GPU priority

Contract: [sync upload tail GPU priority](../../listen_pusher_pipeline.mdx#sync-upload-tail-gpu-priority).

Use the latest decoded audio end in a fresh-lane sync upload as a proxy for a
conversation tail. Promote at most one RECENT unit when its PCM end is within
the existing 600-second fresh window at admission and no later than the server
receipt time. A single 30-minute decoded unit can therefore qualify by its end.
A mixed batch leaves every earlier unit at its original priority. A long unit
takes its full duration charge under the existing owner scheduler.

Require the sync router's device-bound, server-verified conversation proof.
Exclude reset, estimated, retained and explicitly recovered clocks and paths,
as well as alternate decoders, provider STT, coalescing, repair, adopted content
and record-origin work. A held allowance unit, source alias or an upload in the
backfill lane keeps the existing priority. Old pendant recordings remain
RECENT or DEEP. Eligibility uses existing metadata and decoded PCM. Unsigned and
session-only uploads without a verified conversation stay on the baseline rule.

The phone's capture-end endpoint can arrive after the final upload has already
entered custody. Manual End metadata, the capture-end marker and live v3 pending
groups serve finalization and can be absent at GPU admission. They are
candidates for later qualification if the proxy proves too broad. Earlier
siblings can still gate ordered publication and the notes barrier, so measure
upload-to-transcript and end-to-notes before attributing a user benefit to the
faster lease.

Use the existing GPU service-priority override and per-owner FIFO. The job's
admitted priority stays RECENT for billing, enrichment and replay identity.
Ordinary retry or allowance release drops the promotion when the job rejoins
the ring. Existing scheduling and merge rules can demote it further.

## Release sequence

1. Deploy the backend artifacts carrying the new intake and projection code.
   Include the separate `backend-projection-pump` target. The backend
   workflow's `all` selection does not cover the pump. Verify the serving
   revisions and synthetic mixed uploads first. Then run a few hours with the
   server-only Omi rule `sync_upload_tail_gpu_priority` active, rollout 0,
   and only internal smoke accounts on its allowlist. Check that both arms
   emit and that retries preserve the recorded arm.
2. Remove the pilot allowlist at 0%, then set the same rule to 50%. The flag
   writer requires narrowing and widening in separate edits. Start with no
   explicit allow or deny entries at 50%. The store hashes the rule key and owner UID, so each owner
   gets a stable assignment and the 50% cohort is a subset of the 100% cohort.
   Some owners have no eligible tails. Read the split by owner assignment and
   expect the count of units by arm to vary with owner activity. Start the
   analysis after rule propagation and the pilot's in-flight completions
   clear. Check the guardrails throughout.
3. Set the rule to 100% once the 50% comparison and guardrails clear, targeting
   December 14, 2026 or sooner. Keep the guardrails running and compare the
   100% rollout with the pre-ramp baseline. The experiment is server-only.

Release can edit the rollout percentage with the existing
[Omi flags CLI](../../runbooks/omi-flags.md). Use `set sync_upload_tail_gpu_priority
--active --rollout <percent> --reason "<release evidence>"` with the production
flag project and database. The flag writer checks that the reader build is
serving before any raise. A rule edit is picked up on the normal flag cache
refresh, typically within 15 seconds with the Redis version signal or 60
seconds with Firestore polling (healthy stores). Deactivate the rule to stop
new promotions. `BATCH_PIPELINE_TAIL_PRIORITY_MODE=off` is the independent env
kill switch if the store or its refresh is unavailable. Previously promoted
rows drain under their durable queue class and the existing requeue rules.

- `backend-sync` (Cloud Run, `main.py` / `routers/sync.py`) resolves the rule
  on the existing admission thread before writing the job. It uses its
  existing `OMI_FLAGS_FIRESTORE_PROJECT` and `OMI_FLAGS_FIRESTORE_DATABASE`
  bindings plus the optional mode (default `serve`). Any instance of the same
  backend app that accepts the verified fresh sync intake route uses these
  same inputs. Historical backfill jobs lack eligible provenance.
- The batch GPU worker and serving scheduler read the durable queue and
  admission priorities. The ordered-merge and other requeue paths already
  handle the service-priority override. They need no mode or rule binding
  for this change.
- `backend-projection-pump` and any serving backend doing sync projection use
  `tail_priority_arm` written on the existing job document. Projection does
  not re-evaluate the cohort or the kill switch. Existing sync and projection
  Cloud Run GMP rules and the GKE bulk scrape retain all the families below.

## 50% experiment readout

`omi_batch_pipeline_sync_priority_assigned_total{rule,priority}` counts first
durable sync GPU assignments. `lane_start` records the baseline priority,
including allowance parks. `unit_end` records a tail promotion to `fresh`.
`omi_batch_pipeline_sync_tail_priority_candidates_total{arm}` counts the
eligible denominator, including control, once at admission. Candidate arms
are `served` and `control`. One tail can enter the metrics per upload and
replays do not change its arm.

Both histograms observe the first successful text assignment commit for a
candidate tail. The PCM end is that of the decoded tail unit, including when
the assignment projects in parts. Silence, held, erased and uncommitted work
have no text sample. Steady admission and similar completion coverage by
arm are required to interpret the latency distributions.

Use the following with production selectors for the relevant metrics sources.
For each query, evaluate 0.50 and 0.90 over the same experiment window. A
positive control-minus-served result means the served arm was faster.

```promql
histogram_quantile(0.90, sum by (le, arm) (
  increase(omi_batch_pipeline_sync_tail_pcm_end_to_text_seconds_bucket[2h])
))
```

```promql
histogram_quantile(0.90, sum by (le) (
  increase(omi_batch_pipeline_sync_tail_pcm_end_to_text_seconds_bucket{arm="control"}[2h])
))
-
histogram_quantile(0.90, sum by (le) (
  increase(omi_batch_pipeline_sync_tail_pcm_end_to_text_seconds_bucket{arm="served"}[2h])
))
```

Repeat both with `omi_batch_pipeline_sync_tail_admitted_to_text_seconds_bucket`
to isolate server time. Check counts and the share of RECENT units eligible
at full rollout at the same time.

```promql
sum by (arm) (increase(omi_batch_pipeline_sync_tail_priority_candidates_total[2h]))
```

```promql
sum by (arm) (increase(omi_batch_pipeline_sync_tail_pcm_end_to_text_seconds_count[2h]))
```

```promql
sum(rate(omi_batch_pipeline_sync_tail_priority_candidates_total[30m]))
/
sum(rate(omi_batch_pipeline_sync_priority_assigned_total{rule="lane_start",priority="recent"}[30m])
  or rate(omi_batch_pipeline_sync_priority_assigned_total{rule="unit_end",priority="fresh"}[30m]))
```

Check that the flag store refresh is healthy on the intake fleet. Wait until
pilot spillover and in-flight censoring are small, counts are
stable across both arms, and the PCM-end p90 improvement persists in several
non-overlapping windows covering normal and busier load. Aim for at least
1,000 text commits per arm across those windows before interpreting p90.
Review each window's p50, p90 and counts alongside the pooled values. The
histograms are upload-weighted, use bucket interpolation, and the arms share
a GPU pool. They support a comparison under the 50% policy, while precision
from independent uploads or an isolated 100% counterfactual would need
different data. Check the 100% capacity sensitivity using the observed
candidate rate before widening.

For served tails with earlier siblings, the following compares job result
ready clocks at first upload completion, using the sibling jobs already read
for accounting. Outcomes are `before_earlier_sibling`, `after_or_tied`, and
`unknown` when clocks are missing. A tail that beats an earlier sibling can
still wait for ordered publication and the notes barrier. This probe measures
result readiness and cannot establish an improvement in notes latency.

```promql
sum by (outcome) (increase(omi_batch_pipeline_sync_tail_sibling_order_total[2h]))
```

## Guardrails and stop rules

FRESH first-lease p90 must stay at or below 30 seconds. If it crosses
30 seconds, deactivate the rule. Stop for sustained RECENT or DEEP ready-age
regression over two consecutive 15-minute windows against the same
time-of-week baseline, or persistent ready stock with no lease throughput.
Keep the same worker pool and namespace filters when comparing with history.
Publish the baseline band, candidate rate and arm readout in the release
decision before raising to 100%. After a switch, wait for a full query window
before evaluating an automatic stop against the new state.

```promql
histogram_quantile(0.90, sum by (le, priority) (
  rate(omi_batch_pipeline_owner_wait_seconds_bucket{relet="false",priority=~"fresh|recent|deep"}[15m])
))
```

```promql
max by (namespace, worker_release, priority) (
  omi_batch_pipeline_ready_age_seconds{priority=~"recent|deep"}
  and on (namespace, worker_release, instance)
  (time() - omi_batch_pipeline_metrics_refreshed_at_seconds < 300)
)
```

Use the ready-age query with a seven-day offset on both raw series for the
same time-of-week comparison. Compare the 15-minute samples with the matched
baseline band. Deduplicate queue stock and check first-lease throughput in
the same windows.

```promql
max by (namespace, worker_release, priority) (
  omi_batch_pipeline_admissible_ready_units{priority=~"recent|deep"}
  and on (namespace, worker_release, instance)
  (time() - omi_batch_pipeline_capacity_refreshed_at_seconds < 300)
)
```

```promql
sum by (priority) (
  rate(omi_batch_pipeline_owner_wait_seconds_count{relet="false",priority=~"fresh|recent|deep"}[15m])
)
```

## Offline capacity model

Run `python backend/scripts/batch_pipeline_tail_priority_model.py` from the
repository root. The model uses six fixed workers with strict non-preemptive
class priority and FIFO within a class. It uses seeded Poisson arrivals from
the 181-minute fixture's 10-minute demand samples, 1.37 chain seconds per job
and a 12% FRESH, 86% RECENT and 2% DEEP baseline. It approximates the owner
split as the fraction of eligible jobs moved. The pool starts empty and drains.
Owner shards, shared service variability, datastore and projection costs,
and HPA scale-up are outside the model.

| Load | Eligible RECENT | Owner rollout | FRESH units | FRESH p90 / max, s | RECENT p90, s | DEEP p90, s |
|---|---:|---:|---:|---:|---:|---:|
| Fixture | — | 0% | 1,104 | 0.2 / 1.6 | 0.5 | 0.4 |
| Fixture | 20% | 50% | 1,905 | 0.2 / 1.8 | 0.5 | 0.4 |
| Fixture | 20% | 100% | 2,703 | 0.2 / 1.9 | 0.5 | 0.4 |
| Fixture | 50% | 100% | 5,034 | 0.2 / 2.0 | 0.6 | 0.4 |
| 3.7× stress | — | 0% | 4,096 | 0.4 / 1.2 | 1,356.6 | 6,158.4 |
| 3.7× stress | 20% | 50% | 6,874 | 0.5 / 1.3 | 1,468.3 | 6,158.4 |
| 3.7× stress | 20% | 100% | 9,715 | 0.5 / 1.9 | 1,604.7 | 6,158.4 |
| 3.7× stress | 50% | 100% | 18,383 | 6.0 / 47.7 | 2,326.7 | 6,158.4 |

At 100% of owners and 20% modeled RECENT eligibility, 1,599 fixture units
move to FRESH and all three p90s are unchanged at the displayed precision.
At the 3.7× synthetic load, 5,619 move. FRESH p90 is 0.5 seconds, while
RECENT p90 rises by 248.1 seconds. The fixed six-worker stress result makes
RECENT ready age a necessary ramp gate even when FRESH looks healthy. The
20% and 50% eligibility assumptions are sensitivity cases. Measure the actual
share at 50% before applying the all-owner case to production.
