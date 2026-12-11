# Batch privacy write evidence and delayed erasure

SCA-3508 keeps the projection precheck in its own change. On the write side,
`bpp_tokenless_write_shadow` samples Redis candidates against a live walk without
changing the authorizing decision. The candidate's original Firestore snapshot
and walk start bound reuse to five minutes, including a clock margin. A
purpose-derived HMAC binds the proof to its database, owner and covered sources.
Each authorizing transaction point-reads the Firestore owner token and checks
its revision and generation before reusing a proof. This is one Firestore read
on a warm hit, which skips the remaining authority reads. A mismatch uses the
same token snapshot for the full authority walk. The authority Commit rotates
the token atomically. Postcommit Redis invalidation evicts obsolete proofs and
helps prevent late fills. Delayed or failed Redis invalidation cannot authorize
a stale allow. The write cache, shadow, and audit levers all default to zero.

`bpp_tokenless_write_cache` can reuse a decision during scheduler probing and
when committing scheduling fields on a previously read, existing ready job
that independently requires live compute admission. A lease commit may also
update existing queue, control, GPU reservation and pull-claim rows within
their scheduler transitions. If the proof expires before the buffered writes
are enqueued, the transaction reads live authority. Creating jobs, persisting
results, PostgreSQL primary writes, provider calls, artifact IO and projection
all retain their certified paths. Removing the authorization lever restores
the phase-one read path. A separately named, optional worker-chart secret can
bind only this cache to the shared Redis. Missing bindings and Redis errors
fall through. Verify route and access before assuming GPU savings.

Deferred conversation deletes keep a separate ten-minute batch purge under the
existing transactional hold fences. The Firestore authority commit also arms a
delayed artifact scan for completed account wipes, protection changes, and
batch cloud-sync or conversation recording opt-outs. Playback-storage
permission still invalidates decisions. Its separate recording archive has its
own erasure path. Reversible batch policy events select only in-flight, pre-event
artifact receipts in the affected scope. A completed account must still have its
wipe marker and an absent user row. The runner waits for an outstanding upload
reservation, deletes a pinned object generation, erases the Firestore receipt
under its current revision, and durably redrives Postgres mirror reconciliation.
For a recording-policy erasure, the same fence retires a queued or in-flight
job that still names the exact staged audio before the storage delete. It
unlinks ready work, revokes its lease and preserves the job's terminal privacy
disposition across consent changes. It fences admission from the original
reservation even if the job has yet to be created. Existing input repair
cannot requeue terminal work.
A replacement object or generation keeps its own disposition. Receipts issued
after the event survive. Existing obligations continue when either
authorization lever is off.

Native recording and partial continuation uploads stamp recording provenance
when they reserve an artifact before admission. Sync intake forwards the
provenance from its admission decision, including when it identifies a
non-recording upload. Admission also stores provenance on the job for later
uploads. Account recording opt-outs erase matching receipts only with a trusted
`batch_live_v1` lane. An otherwise matching receipt whose lane cannot be proven
enters recovery debt. Conversation opt-outs can include receipts of unknown
origin tied to that conversation. A conversation policy edit becomes eligible for erasure
only after the reconciler certifies the same native-recording denial as the
write authority at the policy commit. Account data-protection changes use the
same commit-time proof of a protection or migration denial. Ordinary protection
settings edits and migration clears preserve pending artifacts. For account-wide
recording policy, the reconciler reads the account at the intent's Commit
timestamp. A deny and restore in the same Commit preserves pending artifacts.
A restore in a later Commit preserves the earlier erasure obligation. The
reconciler persists proof before waiting for the upload window or a legal hold.

**Commit proof (SCA-6348).** The write fence certifies a scope inside the
authority Commit that creates the intent whenever that Commit's own write fixes
every field the decision reads: the document's only write in the Commit, no
transform on a scope field and, for a conversation, the lane written as
`batch_live_v1`. Such an intent carries `scope_verified`, `scope_proof: commit`
and `execute_at`, never `due_at`, so no later write or history read can make
the obligation unprovable. A masked conversation edit that omits its lane, or a
Commit that writes the scope document twice, still takes the proof stage, which
drains up to 200 intents a tick and so reads exact history inside the one-hour
version window. Past that window it reads the next whole minute. New
proof-stage intents carry `scope_history_required`.

Under the Dec 4 ruling for nam5, the proof stage accepts the denial on a legacy
intent once the policy commit is seven days old. It records
`scope_proof: legacy_history_expired` and queues the existing fenced execution
pass. If legacy proof parks before then, `due_at` is set to the retention
boundary so it can resume automatically. After deployment, re-queue any
already parked or dead-lettered legacy history failures with
`decision='retry', include_dead_letters=True` so this path can pick them up.

History that cannot settle an older intent parks it instead of dead-lettering
it. `scope_history_ambiguous` parks at once; `scope_history_unavailable`
(including a legacy receipt retry without proof) parks after its bounded
retries. A parked row keeps its commit time and gets `proof_unresolved_at` and
`proof_unresolved_cause`, with no `execute_at`. Only the legacy retention retry has a `due_at`.
`omi_batch_pipeline_privacy_post_window_unresolved_proofs` counts parked rows.
Recover them with `resolve_unresolved_proofs(cause=..., decision=...)` in
`database/batch_privacy_late_sweeps.py`. It is a dry run unless
`dry_run=False`. `decision='retry'` re-queues proof after a history outage.
`decision='erase'` certifies the obligation (`scope_proof: operator`), after
which execution erases only receipts in flight at the change, under the
legal-hold fence. `include_dead_letters=True` also re-drives rows that
dead-lettered with the same cause before parking existed.

Permanent receipt failures move to a dedicated retry row while the cursor
continues to other artifacts. After five attempts by default
(`BATCH_PRIVACY_LATE_SWEEP_PERMANENT_ATTEMPTS`, bounded to 1–20), the invalid
intent or receipt retry stays in `batch_privacy_late_sweeps` with a
`dead_lettered_at` timestamp and neither `due_at` nor `execute_at`. The Grafana rule
`omi-batch-privacy-erasure-dead-letter` watches increases in
`omi_batch_pipeline_privacy_post_window_dead_letters_total`.
`omi-batch-privacy-erasure-dead-stock` tracks retained dead letters from
`omi_batch_pipeline_privacy_post_window_dead_letter_units`, using the newest
paired observation younger than 15 minutes across publishers.
`omi-batch-privacy-erasure-stock-stale` fires when the stock observation stays
missing or at least 15 minutes old for five minutes. A single publisher admitted
through a shared Redis cooldown counts the indexed timestamps at most every
five minutes.

Pipeline owns recovery. Parked proofs use the re-drive above. `migration_epoch`
dead letters after a database copy use their own re-drive
([runbook](../../runbooks/firestore-migration-epoch.md)); other dead letters have
no in-tree redrive command. A retained row with the dead-letter timestamp
is unresolved. A verified retry that completes through the existing sweeper
removes the row and lowers the next stock sample. Hold activation, check the
aggregate counter by `error`, and match the error
to the saved dead-letter row using authorized access. For
`scope_history_unavailable` and `scope_history_ambiguous`, use
`resolve_unresolved_proofs`. For receipt failures, verify the original scope and storage
identity. Keep unresolved rows and preserve legal-hold fences. Other transient
failures retain their existing retry path. Post-commit Redis invalidation errors log
and increment the `invalidation_error` outcome while the acknowledged write
still returns its result.

`bpp_late_erasure_execute` defaults to `0`. On deploy, writers still register
artifact receipts with server-owned provenance, create delayed intents, and
invalidate configured Redis after acknowledged authority Commits. The
reconciler captures Commit-time scope and keeps it on the intent. Existing
deletion obligations keep their regular schedule. The new artifact sweep and
second conversation pass hold durable execution dates in separate queues.
Eligible rows persist without a TTL while execution is closed. Admission
and the staging reaper preserve the original reservation deadline when they
retire an upload marker. Coalescing completion, missing-input reupload restore
and alias attachment use the same transition. Coalescing retains the original
object's generation pin when it attaches the receipt to a new segment.
Alias attachment preserves the deadline on both its result and audio receipts,
including audio that already retired its marker during admission. A sweep
can still match these artifacts after a pause past orphan grace.
If normal retention already deleted an object and left its terminal receipt,
the sweep clears the receipt and reconciles its mirror without touching storage.
An absent or invalid address without that cleanup evidence still enters retry.

`omi_batch_pipeline_privacy_post_window_pending` is an exact count of proof,
artifact execution, and conversation execution work. Artifact execution runs
first in each tick, on its own budget: up to 20 steps
(`BATCH_PRIVACY_LATE_SWEEP_EXECUTE_STEPS`, 1–100) across up to 20 intents
(`BATCH_PRIVACY_LATE_SWEEP_EXECUTE_LIMIT`, 1–200) within 25 seconds
(`BATCH_PRIVACY_LATE_SWEEP_EXECUTE_BUDGET_SECONDS`, 1–25). An intent that makes
progress keeps stepping in the same tick, so a certified intent finishes within
the hour. `BATCH_PRIVACY_LATE_SWEEP_EXECUTE_REASONS` (comma list, unset means
all) restricts which reasons execute; Release uses `account_deleted` for the
first pass. Proof then runs on its own budget: up to 200 intents
(`BATCH_PRIVACY_LATE_SWEEP_PROOF_LIMIT`) within 20 seconds
(`BATCH_PRIVACY_LATE_SWEEP_PROOF_BUDGET_SECONDS`, 1–25). A step allows up to
100 artifact rows plus 150 planned supporting reads.

Each reconcile tick on the FSR leader publishes a census with
`omi_batch_pipeline_privacy_post_window_census_observed_at_seconds`: exact
`_proof_due` (`due_at <= now`) and `_execution_due` counts, the
`_proof_oldest_due_age_seconds` and `_execution_oldest_due_age_seconds`, and
`_account_deleted_oldest_age_seconds` (pending deletions aged from the wipe
Commit). `omi_batch_pipeline_privacy_post_window_outcomes_total{stage,outcome}`
counts every step. The SCA-6348 done check reads `_proof_due` under 100 and
`_proof_oldest_due_age_seconds` under 600 for 24 hours.
`omi-batch-privacy-late-sweep-stalled` pages when, for six hours, a stage has
due work and settles none of it in any 15-minute window. A paused
`bpp_late_erasure_execute` with due execution rows fires it.
`omi-bpp-account-deletion-overdue` is Sev1 (critical, page) when a pending
`account_deleted` intent is over 24 hours old. `omi-bpp-late-sweep-census-stale`
(agent tier) fires when no census is younger than 15 minutes. Exact counts
cost one read per 1,000 counted index entries, and the census scans at most
2,000 `account_deleted` rows. Sampling
the delayed conversation queue adds up to 15,840/day. Configured Postgres
reconciliation also rereads primary mirror keys. Readback
includes cache and shadow outcomes, due queue age, durable completions, and
Firestore, Postgres and object-storage work from
`omi_batch_pipeline_privacy_post_window_operations_total`. The 137M reads/day
scenario assumes much wider proven sink coverage and GPU connectivity.

## Activation order

1. Start with all four levers at `0`. Deploy the staged-audio fix after full
   privacy review and record its pause/resume clearance. In an isolated
   non-production slice, qualify `bpp_late_erasure_execute=100` with the cache
   off. Verify durable proof, backlog drain, unchanged immediate-delete
   latency, zero unexpected dead letters, and preservation of desktop and
   legacy non-recording results. Exercise the alert rule against a synthetic
   proof failure.
2. During production qualification, raise only `bpp_tokenless_write_shadow`.
   Require a timestamped readback of six consecutive hours with evaluated
   comparisons at both `probe` and `lease` and zero `mismatch_outside_window`
   on `omi_batch_pipeline_privacy_tokenless_write_shadow_total`. Keep erasure
   execution, cache and audit at `0` throughout shadow qualification.
3. Release enables `bpp_late_erasure_execute=100` after the posted staged-audio
   clearance, clean shadow readback, and isolated qualification. Verify the
   production Firestore history window and SDK path, measure queued intents
   and their age, budget the second owner-wide discovery scan, and confirm
   that the dead-letter alerts have been provisioned and see their sources.
   Before setting `bpp_late_erasure_execute` above `0`, require the
   [paired zero-stock gate](#paired-zero-stock-gate).
   SCA-6348 opens it in steps: first `10` (a stable 10% of owners) with
   `BATCH_PRIVACY_LATE_SWEEP_EXECUTE_REASONS=account_deleted` on every
   reconciler and purge-consumer host, then `100` on David's decision. A
   share below `100` leaves the delayed conversation purge and operator
   migration re-drives closed. Rollback is `0` on the same hosts; completed
   erasures cannot be undone.
4. When execution is verified, set `bpp_tokenless_write_shadow=0` on the
   scoped integration canary and enable the approved
   `bpp_tokenless_write_cache` cohort with `bpp_tokenless_write_audit=100`.
   Any positive write-shadow percentage on the same service prevents write
   cache enforcement. Apply the SCA-3891 guard and require completed audits
   at both sites before expanding.

A value between `0` and `100` opens artifact execution for that share of
owners, selected by a stable hash of the intent's `uid`; the same owners stay
selected as the share grows (SCA-6348). Rows outside the share or the reason
restriction stay due without a new date and use no execution slot; a filtered
pass pages past them, up to four pages of 500 rows (2,000 reads) per tick. Only `100`
opens the delayed conversation purge and the migration-epoch repair script,
which check the lever without an owner. At `100` it drains up to four delayed
conversation dispatches per tick in addition to the artifact execution and
proof budgets. Set
`0` on the dispatcher and task consumer to pause work. New proofs keep
queueing and an already-started destructive unit may finish. Resume from
the saved schedules and cursors after Release confirms the rollout conditions.
Verify the switch on every reconciler-capable service and task consumer before
the ramp. A Phase 2 build predating the switch is unsafe as a pause mechanism.
An unresolved remote attempt keeps its account gate while paused. Release
uses the existing generation-pinned recovery procedure for that attempt when
execution is authorized again.

During the canary, `bpp_tokenless_write_audit` samples enforced hits after
the transaction succeeds. The lever defaults to zero and accepts 0–100 basis
points. Set it to 100 (1%) for the canary. Audits use a fresh read-only snapshot capped at two seconds and
32 point reads on a two-slot executor with no queue.
`omi_batch_pipeline_privacy_tokenless_audit_total` counts completed comparisons
by `role` and `outcome=agree|disagree_within_window|disagree_beyond_window`.
`omi_batch_pipeline_privacy_tokenless_write_audit_total` counts the same outcomes
by `site=probe|lease`. The GPU worker exposes both metrics and the separate
`omi_batch_pipeline_privacy_tokenless_write_audit_incomplete_total` for failed or
dropped samples.

SCA-3891's guard selects `outcome=disagree_beyond_window` as its numerator and
sums all outcomes for the same role or site as its denominator. Set
`min_comparisons=1` for this slice so zero completed audits is `NO_DATA` and the
first beyond-window disagreement breaches the guard. Require evidence at each
site before expansion. The inverse is `bpp_tokenless_write_cache=0`. For the
integration canary, use this `signals.correctness` block with the reviewed
app cohort in the SCA-3891 cut spec.

```json
{
  "metric": "omi_batch_pipeline_privacy_tokenless_audit_total",
  "scope": "app",
  "labels": {"role": "integration", "outcome": "disagree_beyond_window"},
  "min_comparisons": 1,
  "blind_after_seconds": 1800,
  "coverage": {
    "metric": "omi_batch_pipeline_privacy_tokenless_audit_total",
    "scope": "app",
    "labels": {"role": "integration"}
  }
}
```

Include reads under
`job:batch_tokenless_write_audit_probe` and `job:batch_tokenless_write_audit_lease`
in the net savings readback.

### Paired zero-stock gate

Release checks this gate during activation qualification and repeats it
immediately before enabling erasure execution. In Grafana, verify
`omi-batch-privacy-erasure-stock-stale` is enabled, healthy, and Normal.
Run this instant query in Grafana Explore on `gmp-cloud-run`. Require a result
of `1` as well as the Normal rule state. An empty result or query error keeps
execution paused, including during the five-minute staleness alert hold.

```promql
(
  count(
    omi_batch_pipeline_privacy_post_window_dead_letter_units{project_id="based-hardware"}
    and (omi_batch_pipeline_privacy_post_window_dead_letter_observed_at_seconds{project_id="based-hardware"} > 0)
    and (time() - omi_batch_pipeline_privacy_post_window_dead_letter_observed_at_seconds{project_id="based-hardware"} < 900)
  ) > bool 0
)
and
(
  (
    max(
      omi_batch_pipeline_privacy_post_window_dead_letter_units{project_id="based-hardware"}
      and topk by (project_id) (
        1,
        (omi_batch_pipeline_privacy_post_window_dead_letter_observed_at_seconds{project_id="based-hardware"} > 0)
        and (time() - omi_batch_pipeline_privacy_post_window_dead_letter_observed_at_seconds{project_id="based-hardware"} < 900)
        and omi_batch_pipeline_privacy_post_window_dead_letter_units{project_id="based-hardware"}
      )
    ) or vector(0)
  ) == 0
)
```
