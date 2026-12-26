# Batch Parakeet one-replica qualification

**Offline only.** The CLI refuses execution until a separately reviewed
private reader is installed. No pod proxy or cached-query fallback exists.
The commands below describe the eventual Release procedure.
See the [access and rollback design review](phrase-boost-access.md) before
considering any execution. The draft lacks a trusted channel and a shared
rollback claim. Its direct watch and manual rollback commands can race.

Release owns any writes. This procedure requires a separate Release decision,
batch halt clearance, independent review and batch custody acknowledgment.
The merged defaults leave the experiment disabled. Never open the owner rule
against the existing all-true primary. Do not collect transcripts, owners,
phrases or raw manifests for the report.

## Private reader prerequisites

The reader has no listener or credential loader. A future adapter must authenticate
the phase-specific client and pod UID, obtain the grant and independent current
inventory from the authority, and recheck revocation before releasing results.
Never accept identity, approval or inventory from request parameters. Provision a
single durable authority ledger per approved run. Reopening it must preserve
consumed IDs, the qualification claim and incarnation pins across reader restarts.
Do not provision a replacement ledger on failure. Require isolated system units,
a verified private route and separate rollback authorization before arming.
A shared user service cannot establish that isolation.

A qualification grant selects one designated primary once. Watch grants end by
the original four-hour deadline. Bind trial and restarted rollback observations
to distinct pod UIDs. Keep rollback permission independent through drain and the
fresh flag-off evidence check. Authorize cleanup separately after the full hold.
An uncertain read must stop the gate. If restart evidence fails, the controller
parks the worker and retains the reservation for Release recovery.

Only a fresh local `GET 127.0.0.1:8080/metrics` can supply the two pump clocks.
Their maximum age including request time must stay below 60 seconds. Reject a
round trip reaching five seconds. Only aggregate gate counters may leave the pod.
Budget the runtime percentage collector's possible flag-store reads before any
real scrape. Verify the read-only primary, all watch participants, fresh restart
and cleanup paths on the reviewed revision before enabling live execution.

## Before the slot exchange

Work from `backend/` on the reviewed revision. Serialize with the production
GPU deploy lock. Freeze other primary, adapter, image, configuration and T4
changes through drain and restoration. Use the approved production flag writer
environment (both OMI_FLAGS_FIRESTORE_PROJECT and OMI_FLAGS_FIRESTORE_DATABASE),
Monitoring reader and GKE operator context. Verify access to the private metrics
reader, flag deactivation and rollout operations before starting.

1. Confirm the owner rule is absent or inactive. Confirm the new integration
   vocabulary read counter on every traffic revision and the worker counters
   below on the reviewed digest. Keep T4 at zero. Verify the flag-off worker
   with the existing worker-env-primary plan and apply inverse from `"true"`
   to null. Wait for the serial rollout to finish and all old pods to exit.
   Unset selects the plain decoder. Inspect the new pods for zero active
   decoders and zero vocabulary requests before proceeding.
2. Generate the adapter overlay in a private directory. Pass it last to the
   normal adapter render, use `scripts/diff_prod_adapter.py --phrase-boost`
   with the usual live captures and review the diff before the adapter update.
   Verify all three new external API reads and fresh kube-state-metrics.
   Leave the original rules installed.

   ```sh
   python scripts/diff_prod_adapter.py --phrase-boost-overlay \
     charts/monitoring/prometheus-adapter/prod_omi_prometheus_adapter.yaml > "$PRIVATE/adapter.yaml"
   ```

   Each alias removes one target from the complete existing metric before
   rounding up, including the GPU saturation fallback. For demand D and
   target T this yields max(0, ceil(D/T) − 1). Inside the original 10% HPA
   tolerance it returns the existing control count. Outside, the same
   absolute gap also exceeds the smaller control pool's tolerance. Verify
   this tolerance on the controller. The three recommendations compete by
   maximum, with 2–11 controls plus one canary replacing 3–12 primaries.
   The scheduled 6/10 floors become 5/9. Sampling still caps at 984 units.
   Missing demand or stale scale yields no recommendation.
3. Use the reviewed worker release overrides and pinned image digest with
   `helm template --dry-run=server` to preserve live bindings. Add
   `--set phraseBoostCanary.enabled=true,phraseBoostCanary.reserved=true`
   and `--set-string phraseBoostCanary.startedAt=$START`, with START from
   `date +%s`. Compare the primary and sibling templates privately.
   Create **only** the zero-replica `-pb` Deployment and PodMonitoring.
   The active render with reserved=false is a comparison fixture. Applying
   the entire render could start the canary before a slot has drained.
4. Record FLEET from the settled primary replica count. Run
   `python -m scripts.phrase_boost_canary reserve --fleet "$FLEET" --execute`.
   This exchanges HPA bounds and all three metrics under resourceVersion
   and relinquishes one existing slot if the HPA has not done so yet.
   Verify all three HPA readings and wait for the removed pod to disappear,
   including termination. If demand rebounded or capacity did not drain,
   keep the sibling at zero and restore the saved HPA under a fresh check.
   Never start it on top of the previous count.

## Arm, sample and stop

Before scaling, arm an independent supervised rollback at START + 14400
seconds and on watchdog loss. Use the rollback command below. Cancel that
backstop only after verified drain and restoration, before any wider release.
Run the following under supervision with private stdout and error alerts.

```sh
python -m scripts.phrase_boost_canary watch --since "$START" --fleet "$FLEET" --execute
```

After ARMED, Release may scale only `-pb` from zero to one under CAS. Wait
for READY. The watcher checks the node selector, resources, pinned digest,
matching worker env, zero surge, HPA and each supervisor child's decoder and
request counters. Only then may Release separately admit owners on the
existing rule. Skip David-only. Verify this authorization endpoint is the
one with vocabulary support. Never widen from this command.

The watchdog polls at 15-second intervals plus probe time. Integration GMP
scrapes every 120 seconds. The read query and projection start at the
admitting rule's `updated_at`. Waiting at READY contributes no time to
that rate. The 15-minute evaluation and hard four-hour stop include startup.
Stop if admission is still closed at 15 minutes. Once admitted, extend
only below 300 hit + miss + failed lookups. Exclude
unboosted. Stop on any reallocation, owner mismatch, control request, read
projection over 3M/day or failed loads over 5% of loaded + failed. For
independently confirmed leakage, interrupt the watchdog immediately.
The mismatch counter detects cache identity errors and cannot detect all
semantic leakage. Keep the paired synthetic isolation check.

At sample require positive hits and same-interval primary dispatch deltas.
Each control contributes increments between consecutive observations of
its pod UID. Departed controls keep their accrued totals. The first scrape
of a new or returning control sets its baseline.
Divide CUDA seconds by timed input seconds (actual model samples / 16000)
for each arm, with canary at most 1.06 times controls. Reject missing CUDA
coverage. Compare unknown-result windows and empty_asr_attempt events per
primary window against controls. Neither rate may rise. Use measured SDK
reads including failed loads and People queries. Missing evidence cannot pass.

The watchdog stops on a breach, probe error, timeout **or a clean sample**.
For a manual stop or recovery after watcher loss use the same operation
once, with the temporary HPA still in place.

```sh
python -m scripts.phrase_boost_canary rollback --execute
```

Verify the rule inactive, the canary flag false, old pod gone, one restarted
pod processing fresh primary windows with no requests or bias, then zero
canary pods before restoring the original HPA. If the writer fails the pod
is still parked. Escalate to Release to reconcile the original run before
any further write. Never blindly rerun rollback after an uncertain result.
A failed probe leaves the slot reserved for investigation. The worker
independently refuses requests and cached bias after the immutable deadline.

## Retirement

Report the final gate and aggregate evidence to Ship and Release. Only after
a clean report and a separate release decision may Release rearm the normal
primary and open the owner rule at 100%. Record FULL_SINCE when all primary
pods and the rule reach 100%. Restart that clock after any interruption.
After two continuous hours run the command below.

```sh
python -m scripts.phrase_boost_canary cleanup --since "$FULL_SINCE" --execute
```

Verify the parked Deployment and PodMonitoring are gone. Remove the temporary
adapter overlay with the normal reviewed adapter rollback after checking
`--rollback-target` against live HPAs. Verify the three original reads and
unchanged normal scaling. Retire the temporary chart and controller code in
the cleanup change. Ship owns the parent verification.
