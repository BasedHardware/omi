# Wake a held manual End when batch text lands

[Pipeline contract](../../listen_pusher_pipeline.mdx#recording-derived-conversations-v3).

On the baseline, the End task runs the v3 builder. With capture continuity enabled,
`outline._held_cuts` holds a recording-level manual cut for up to `policy.FINISH_WAIT`
(five minutes from the cut) when its own sealed batch transcript or an eligible
sealed predecessor's transcript is missing. It holds the earliest cut, keeps the
window unlocked, and defers speech beyond the cut. Native-manual-ready rows and
cuts already answered by the owner-level End experiment skip this hold. The builder
keeps the cutting recording pending and schedules its hold deadline. A live group's
continuation and source-race retry have a one-minute floor.

`commit_wake` gets a GPU result from the owner's batch log to the projector sooner.
After the projection's Firestore transaction commits, `committed_sync_assignment`
marks the recording pending and ordinarily enqueues the owner-minute task. The
minute's name can already belong to a reconcile that ran. `instant_live_text` can
add a 15-second slot wake, but it is a separate experiment. The new flag works
independently of both.

In both arms, the live builder records the awaited IDs for its earliest
held cut in Redis. The hint expires at the hold deadline and uses one Redis hash per
owner. First text projections mark pending as before, then acknowledge only their
own recording in the hint. In treatment, the last acknowledgement dispatches an immediate task
whose name hashes the owner and cut independently of the minute. A subsequent unit
for the same recording makes no landing-hint call. Busy builder leases are
retryable through Cloud Tasks. The ordinary pending wake runs if the fast dispatch
cannot create a task, and the pre-existing scheduled wakes and sweep still apply.
The hint introduces no Firestore writes, transcript storage, or new automatic End
or summary policy. With stage queues on, the existing user-queue fallback applies.

The hint is best effort. A write between loading the builder's snapshot and arming
the hint, an expiry, a failed or silent completion without a text projection, or an
unavailable Redis or task queue can leave the work on its ordinary wake. A stale
snapshot can re-arm a hint, but the queue retains the cut's task name. The builder
still evaluates every hold using stored inputs. An unfinished successor that needs
proof of all units uses its existing seal-proof gate.

## Release

Ship the server change with the rule off. Both readers use the same Omi flag store.
`backend-sync` runs the builder and `backend-integration` runs the serving sweep and
commit-wake owner drain that call the projector. Each binds
`OMI_FLAGS_FIRESTORE_PROJECT=based-hardware` and
`OMI_FLAGS_FIRESTORE_DATABASE=omi-flags` from the production runtime manifest.
`backend/main.py` calls `configure_rollout_runtime` before serving. The
`backend-projection-pump` deploy target inherits those bindings and uses the same
entrypoint. It is dark in the manifest. The GPU worker's Helm flag-store binding
serves `commit_wake`. The landing-wake experiment is evaluated after text projection on the
serving backend. Release verifies the serving revisions for both readers and
checks the sync scrape profile on both before enabling exposure.

1. Enable the rule for internal accounts only at 0% for two hours. Verify a
   held End's final projection creates a wake on `conversations-v3-user` when
   stage queues are on and on `conversations-v3` when they are off. Confirm
   held-cut counters, release samples and the wake outcome on the scrape.
2. Remove the smoke allowlist and clear any platform targeting or UID exceptions.
   Set the same active rule to 50%. The flag store hashes the flag key and owner
   ID, so assignment is stable across devices, builder and projector. Keep
   other End experiments and stage-queue exposure fixed while reading the split.
   Allow 15 minutes for flag refresh and pre-existing holds to drain before starting
   the comparison. Read the first full two-hour window with at least 100 primary
   samples per arm and up to a 10 percentage-point difference in sample coverage
   (release samples divided by held cuts).
3. Release and the Pipeline owner advance to 100% as soon as both p50 and p90
   improve and guardrails pass. Continue monitoring after promotion. No app
   release or TestFlight is needed.

The primary histogram records the latest first text landing among the exact
recordings a cut held for, through the builder snapshot that applied the cut, after
that pass commits. Both arms register the same expiring Redis measurement receipt under the finishing
recording ID. A newer speech extent on that recording can change its end clock
without changing the receipt's identity.
A batch projection contributes its stored `v3_speech_landed_at` on revision one
so a later unit cannot move the start clock. The builder can use the same stamp
from its loaded revision-one row if the projector callback has yet to run.
Timeouts with missing or unobserved speech contribute to held-cut counts and are
excluded from the histogram. Compare coverage to catch differential censoring.
Measurement adds Redis operations and uses existing Firestore reads and writes.
Both arms touch Redis only while the experiment runs, that is while `manual_end_landing_wake` has an
active flag-store rule at any percentage (or a local `OMI_RELIABILITY_EXPERIMENTS` override). A deploy
before the rule exists, or after the rule is deleted at the end of the rollout, adds no Redis calls to
the builder or the batch projector (`finish_landing.measuring`).

Use these PromQL queries over the qualified split window. Positive p50/p90
differences mean treatment is faster.

```promql
histogram_quantile(0.50, sum by (le, arm) (
  increase(omi_conversations_v3_finish_landing_to_release_by_arm_seconds_bucket[2h])
))
histogram_quantile(0.90, sum by (le, arm) (
  increase(omi_conversations_v3_finish_landing_to_release_by_arm_seconds_bucket[2h])
))

histogram_quantile(0.50, sum by (le) (
  increase(omi_conversations_v3_finish_landing_to_release_by_arm_seconds_bucket{arm="off"}[2h])
)) - histogram_quantile(0.50, sum by (le) (
  increase(omi_conversations_v3_finish_landing_to_release_by_arm_seconds_bucket{arm="on"}[2h])
))

histogram_quantile(0.90, sum by (le) (
  increase(omi_conversations_v3_finish_landing_to_release_by_arm_seconds_bucket{arm="off"}[2h])
)) - histogram_quantile(0.90, sum by (le) (
  increase(omi_conversations_v3_finish_landing_to_release_by_arm_seconds_bucket{arm="on"}[2h])
))
```

```promql
sum by (arm) (increase(omi_conversations_v3_finish_landing_to_release_by_arm_seconds_count[2h]))
/
sum by (arm) (increase(omi_conversations_v3_finish_landing_held_cuts_total[2h]))

sum by (arm) (increase(omi_conversations_v3_finish_landing_extra_tasks_total[2h]))
/
sum by (arm) (increase(omi_conversations_v3_finish_landing_held_cuts_total[2h]))
```

- Use `omi_conversations_v3_end_to_summary_by_arm_seconds{end="manual",experiment="manual_end_landing_wake"}`
  and `omi_conversations_v3_finish_to_visible_by_arm_seconds{experiment="manual_end_landing_wake"}`
  for secondary end-to-end outcomes. Both histograms emit a sample per experiment.
  Always filter or group by `experiment`. Existing fast-feedback queries must
  filter to `experiment="fast_end_feedback"` after both readers deploy.
- Keep `omi_conversations_v3_finish_landing_wakes_total{outcome}` for hint,
  dispatch and telemetry outcomes. `omi_conversations_v3_finish_landing_to_builder_seconds`
  measures a landing-wake delivery from the triggering commit to builder lease
  acquisition. Busy deliveries do not count. This diagnostic is separate from
  the primary metric and retries may contribute another sample.
- Compare Cloud Tasks builder task volume and oldest unfinished task age across
  `conversations-v3*` with a matched pre-ramp window. Report the successful
  cut-named tasks per held cut by arm alongside total queue volume. One admitted
  cut can create one extra named task under a stable stage-queue assignment.
- Guard v3 processing with `omi_conversations_v3_terminal_failures_total` and
  reconcile errors. Use `omi_conversations_v3_end_to_summary_by_arm_seconds{end="auto",experiment="manual_end_landing_wake"}`
  for automatic-closure p90.

Stop and deactivate the rule on any queue-age or processing-failure alert, or
if builder volume, oldest task age, failure rate or automatic-closure p90 rises
more than 10% above its matched baseline for two consecutive 15-minute windows.
Hold at 50% if a comparison is underpowered or coverage is uneven. If a qualified
window shows no p50/p90 improvement, deactivate the rule. Already queued tasks
drain normally.

The synthetic [`finish_landing_wake` scenario](../../../testing/pipeline_lab/scenario/scenarios/finish_landing_wake.json)
uses one prior same-minute wake. The cut is open at +173 s, the last awaited text
lands and the builder runs at +174 s, and the single manual-end card has notes at
+177 s. The lab runs the real builder and task handler with loopback Cloud Tasks
and a fake model. Its transcript landing stands in for the batch projection
transaction and calls the same post-commit trigger.
With the flag off, the same cut is still open at +177 s and the builder next
reconciles at +229 s, on the next ordinary transcript wake. In this fixture the
fast path buys 55 virtual seconds and uses one extra builder task, 27 additional
Firestore reads, nine additional writes including two frozen-clock lease
renewals, and one additional outline call. Both arms write one summary. The
enabled arm summarizes B's provisional text before B's canonical text arrives.
Measure this tradeoff alongside the end-to-summary improvement in the canary.
