# Batch queue safety: late work and incomplete scans

The queue guard targets 30-minute commitment age. Grafana's
`omi-batch-unit-unpublished-2h` rule is the single human lateness page. It fires
when either a fresh queue sample contains an all-epoch compute commitment older
than two hours or a fresh timeliness sample measures a new-cohort delivery breach,
for five minutes. Each source has its own freshness gate, so a stale source cannot
silence positively measured late work from the other. There is no second queue
lateness UID to duplicate the same incident.
Import the committed Grafana rules
through the monitoring runbook; a merged JSON file is not a live alert.

`oldest()` and `oldest_retry()` skip deliberate policy holds and rows in
`dead`, `quarantined`, `committed`, or `privacy_blocked`. These rows retain their custody
and recovery obligations. A completed terminal-disposition marker does **not**
exempt `result_ready`: its ordered commit is still owed. Unknown states remain
measured. The broader timeliness alarm separately covers quarantine, assignment
holds and projection; this queue proxy does not prove delivery to the user.
That delivery rule is promoted into the existing Grafana import gate with a human
page tier; its diagnostic companions remain agent tier. Historical `dead` rows
are outside those timeliness legs: exclusion from the compute proxy is not a
claim that their retained recovery debt has an age alarm. The rollout lead must
census and track any such debt separately through the legacy recovery path.
The lead must dispatch
the production import and verify live definitions after deploying this fix.

A bounded scan reads at most 501 documents. If the first 500 are all exempt and
a sentinel remains, it exports NaN, meaning unknown age. It must neither invent
late work from a hold's enqueue time nor publish a healthy zero. Prometheus
`max` can ignore NaNs beside finite priorities, so the guard separately counts
`age != age` for both oldest and retry clocks and reports BLIND. A fresh finite
over-30-minute observation in another priority still reports TRIP, with
`metrics_blind=true`; incomplete coverage never erases positively measured late work.
The page-tier
`omi-batch-queue-safety-blind` rule alerts after five minutes of scan blindness
or absent observations, or after queue freshness is stale for fifteen minutes
plus five minutes pending. Capacity and timeliness sampling continue independently.

## Triage without weakening custody

Use `ro-prod` and metadata aggregates. Count states and bounded reason codes;
never read user content, print owners, or delete source audio. Read the guard's
`batch_safety` log and compare age, `age_incomplete`, `retry_incomplete`, and freshness. An allowance
hold is an admission decision, not poisoned audio. Let its normal authorized
re-evaluation proceed; never waive allowance or redrive it to silence a metric.

For actual failures, use the existing fenced paths:

- Worker failure: `Scheduler.fail` / `quarantine_job` retains encrypted audio,
  removes the queue commitment and opens held recovery. Never patch state by
  hand or reset a paid intent.
- Failed-held speech: `scripts/batch_pipeline_speech_redrive.py` requires an
  owner/time/unit cohort, fresh census digest, paid-epoch authorization and
  bounded apply. Provider/abandoned-running outcomes are not proof of silence.
- Proven silent failed-held: `scripts/batch_pipeline_held_disposition.py` uses
  strict VAD and the silence contract. Positive or unknown speech is refused.
- Exhausted validated empty: `scripts/batch_pipeline_terminal_empty.py` requires
  the exhaustion evidence, lineage/privacy checks and approved plan digest;
  language-guarded units require independent recognizer evidence.
- Committed projection debt: `scripts/batch_pipeline_projection_repair.py`
  replans and applies one owner's fenced projection. A `result_ready` queue
  row must first pass normal ordered merge; projection repair is not a shortcut.
- Privacy-blocked: retain the privacy fence. No audio recovery is authorized
  across it.
- Historical dead records: the authenticated `/redrive-dead` handler uses
  `Scheduler.redrive_dead` and its privacy transaction. It does not waive custody
  or authorize a new paid recovery epoch.

Production disposition is an operator decision, separate from this signal fix.
The lead owns worker/guard deployment and Grafana import. Verify the worker's
serving image identity, then a new bounded age/BLIND reading, and read back the
live alert UID, page tier, receiver and absence of the agent mute interval.
Do not test notification delivery by notifying users.

Rollback: restore the prior worker image and guard chart and restore the Grafana
rule backup through the documented importer. Preserve the worker HPA
min 6 and baseline 6 (David, 2026-11-20; the 12 of 2026-12-01 was never applied and was withdrawn on 2026-12-09) and the HPA maximum in force
(target 24, applied only once the pool's total maximum is 24; 12 until then, never above the pool maximum); see
`batch-vendor-routing-capacity.md` for the node minimum and roll strategy.
D4's conditional restore ("baseline/min 6 and max 12 if GPU queue depth or
ready_units climbs back past 50k") is retired: the current bounds already meet
or exceed it, so a backlog past 50k is a capacity decision for Release, not an
automatic bound change.
Disposition/redrive cannot be undone by
resetting a paid token; stop further apply, preserve durable receipts, and
replan after an uncertain result.

## Fleet queue sample ownership

`FIRESTORE_READ_LEVERS` includes `batch_metrics_oldest_leader` (default 100).
Serving instances elect one queue sampler per store namespace using the existing
`LeaderLease` implementation and a `queue_metrics` role (20-second TTL), separate
from maintenance ownership. Followers query neither `oldest`, `oldest_retry` nor
`ready_for_capacity`, and export no queue age/count/freshness samples. Lease errors
retain the existing advisory fail-open behavior. At default settings, the serving
30-second reservation plus 20-second ticks produces a sample every 40 seconds;
a lost holder hands over within 60 seconds, excluding IO/runtime delays. A metrics
scrape can refresh earlier. Longer configured tick/reservation values can exceed
that target; keep their combined effective cadence within 60 seconds.

GPU workers elect one `worker_queue_metrics` holder per store namespace with a
30-second lease. Only process index 0 in each pod participates. Its independent
15-second loop publishes the pod's sampler heartbeat for the GPU busy-time HPA
signal. The holder starts capacity and queue-age samples on the 30-second
schedule and publishes capacity counts before the age scans. Retry age is
sampled at least 90 seconds apart and expires 150 seconds after its last
successful observation. Worker lifecycle queries run at least 480 seconds
apart, within the 900-second lifecycle alert window. The holder renews its
lease between ticks and during reads. Lease-store errors retain advisory
fail-open behavior. Timeliness and projection keep their own schedules.

Ready age, oldest uncommitted age and capped HPA counts stop exporting when the
holder loses its lease or their sample reaches 90 seconds. The adapter applies its own freshness
checks. Capacity retains its independent success clock. Failed and
never-observed samples cannot become fresh zeroes.
With the SCA-6363 cap enabled, the same holder takes the uncapped dashboard count
on the first refresh at least 300 seconds after its previous uncapped sample.
The adapter still rejects stale queue data. For mixed-version fleets, it accepts
the old queue clock as a fallback for the per-pod GPU busy-time heartbeat.

The queue-age and over-SLA Grafana rules (`alerts/batch-timeliness.json`,
`alerts/batch-queue-safety.json`) use `max`/any-instance semantics, as do the
ready-age/capacity adapter rules. No average or pinned-instance consumer was
found in the repository. The 2h timeliness sampler is unchanged. Its observed-at
staleness rules remain independent of this queue sampler.

Rollback: set `"batch_metrics_oldest_leader": 0` in the existing
`FIRESTORE_READ_LEVERS` JSON map, preserving other entries. Each pod then samples
queue age and HPA capacity on its 15-second loop, and the pump lease controls
the live-ready and uncapped dashboard counts. The adapter still checks freshness.
There is no new environment variable.

## 2026-11-08 production import preparation

`omi-batch-queue-safety-blind` uses a 900s staleness budget, then 5m pending.
The aggregate dry-run at 2026-11-08T14:05–14:59Z measured the worker-plane sample
cadence at approximately 514s; the prior 120s arm was a false positive. This
alert-only budget does not alter producer cadence or adapter freshness. Other
query arms remain unchanged. Read back the 900s expression after import.

`omi-batch-unit-unpublished-2h` was paused at the 2026-11-08 import for the
known backlog. SCA-2116 enables the rule in source at page tier and sets its
repeat to 24h. The December 1 counts-only replay estimates one notification
for the observed sustained breach. The threshold and source freshness gates
are unchanged. The rule's annotations carry the disposition and review date.
The scoped production apply and the other four UIDs are covered in
[the pipeline alert runbook](../../charts/monitoring/batch-projection/pipeline-alerts.md#sca-2116-five-page-alarm-disposition).

## Apply the capture retry-cap shadow alert in production

Release qualifies a full lowercase source SHA reachable from `main`, with green
required checks and an independent `REVIEW: SHIP` for that exact source SHA.
Use a window without concurrent Grafana rule writers or UI edits. The legacy
provisioning API has no conditional PUT.

Dispatch **Provision Grafana dashboards** on `main` with `environment=prod`,
`scope=full`, `alert_scope=capture-retry-cap-shadow`, `alert_operation=apply`,
and the qualified commit as `source_sha`. The workflow verifies that the
source is reachable from the dispatch commit on `main`, then reads the
pinned alert export and split definitions in a separate directory. The
dispatch commit's provisioner takes that export through `--rules-file`.
Its offline dry run selects only `omi-capture-retry-cap-shadow-7d` and
refuses any change to its definition from `e7643c6d`. Validation then
compares the pinned definition with the dispatch commit's own export and
refuses the apply when they differ, so pin a commit whose definition
`main` still carries. Release verifies the required checks and review
before dispatch.

The protected production job runs the dispatch commit's provisioner with the
pinned rule export for preimage capture and apply. The artifact
`capture-retry-cap-shadow-<run_id>` records the raw live preimage and
non-target fingerprints and must upload before a PUT. The job then applies the
one rule and reads it back against the reviewed definition and the non-target
baseline. Retain the artifact with the release evidence before its 15-day
expiry. Use a new dispatch for a fresh apply.

Read back through the authenticated production Viewer credential. Verify the
target's datasource is `gmp-cloud-run` and its expression matches
`batch-queue-safety.json` at `e7643c6d`. Compare the live non-target
fingerprints to the artifact and require zero changes. Record the reviewed
source SHA, dispatch SHA, run URL, artifact, UTC readback time, target
datasource and expression, and non-target change count in SCA-7377.

### Restore the captured definition

Dispatch the same production scope on `main` with `alert_operation=restore`,
the original apply's `source_run_id`, and the full pinned `source_sha` recorded
in its preimage artifact. A completed apply with a failed job is eligible if it
uploaded the backup. Restore runs the dispatch commit's provisioner against the
artifact and verifies the source run and the artifact's identity and scope. It
skips the PUT if the rule is already at its preimage, restores the captured
definition if the applied definition is live, and stops on any other target
drift. It then verifies the preimage and checks that non-target fingerprints
match the pre-restore baseline.
Record the restore run and authenticated readback in SCA-7377.

## Apply the two idle-backlog alerts in production

Release sequences this apply with the SCA-6157 activation window. The
`omi-batch-idle-50d` rule can page the human Telegram receiver as soon as it
evaluates. Use a window without other Grafana rule writers or UI edits. The
legacy provisioning API does not make these writes conditional or atomic.

Dispatch **Provision Grafana dashboards** on `main` with `environment=prod`,
`scope=full`, `alert_scope=batch-idle-backlog`, `alert_operation=apply`, and the
qualified full lowercase commit as `source_sha`. Release qualifies the commit
with its required checks and exact-head review. Validation verifies that the
source is reachable from the dispatch commit. Its offline dry run requires the
#27016 definitions for exactly `omi-batch-idle-promoted` and
`omi-batch-idle-50d` and checks them against the dispatch commit's definitions.

Before it writes the backup, `prepare` requires all three datasource canaries
to be installed and active, alert on errors and no data, match the definitions
in the pinned `--rules-file` export, and pass their read-only datasource probes.
If a canary definition changes on `main`, install it first with a full production
alert apply (`alert_scope=all`). Then use a qualified source SHA that contains
the installed definitions and retry the scoped apply.

The protected production job prints both previews and uploads
`batch-idle-backlog-<run_id>` with each rule's preimage or explicit absence and
the non-target fingerprints. The artifact must upload before either rule write.
Retain it with the release evidence before its 15-day expiry. Apply verifies
both resulting definitions and zero changes against the captured non-target
baseline. Record the source SHA, dispatch SHA, run URL, artifact, and
authenticated production readback on the apply ticket and SCA-7601.

### Restore the idle-backlog preimages

Dispatch the same production scope on `main` with `alert_operation=restore`,
the original apply's `source_run_id`, and its pinned `source_sha`. A completed
apply with a failed job is eligible if it uploaded the artifact. For each
target still matching the applied definition and provenance, restore puts back
its captured rule or deletes it if the preimage was absent. Restore skips
targets already at their preimages and refuses unexpected target drift. It
takes a fresh non-target baseline when restore starts, so unrelated changes
since apply can coexist with the rollback. It verifies that baseline after
each write. Record the restore run and readback of both targets and the
pre-restore non-target baseline on the apply ticket.

The original apply's `prepare` step required three active, source-matching
datasource canaries that alert on errors and no data and pass their read-only
probes. Restore uses the captured snapshot and skips the canary precheck. For a
later scoped apply after a canary edit lands on `main`, first install the edit
with a full production alert apply (`alert_scope=all`).
