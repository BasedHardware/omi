# Lifecycle v2 quiet-check outcomes by cohort arm

**What changed:** a new Prometheus counter, `omi_lifecycle_v2_quiet_outcomes_total{arm,outcome,reader}`, counts
each committed terminal quiet-check decision. It is metrics-only: no Firestore reads or writes are added, and
admission does not change. Contract: [Conversation Lifecycle](../../listen_pusher_pipeline.mdx#2-conversation-lifecycle-silence-timeout-path).

**Why:** SCA-5312 ramps `LIFECYCLE_V2_MODE` to serve (1% → 10% → 100%). Release needs an hourly series of empty
vs content quiet-check outcomes, split by cohort arm, that it can read from Managed Prometheus without user ids.

**Labels (closed sets):**
- `arm` ∈ {`cohort`, `control`}: the *planned* cohort, independent of `LIFECYCLE_V2_MODE`, so both arms are
  populated while the mode is `shadow` or `off`. `config.refactor_modes.planned_cohort` uses the same wave-2 salted
  bucket as `serving_for` (`capture-speaker-notes:wave2`). The percent is `LIFECYCLE_V2_MODE_SERVE_PERCENT` when it
  parses into (0, 100], else the planned first step, 1. `cohort` iff bucket < percent. At every configured step
  this is exactly `serving_for`'s percent cohort; `*_SERVE_UID_SHA256S` digests and `mode=serve` (which serves
  everyone) are not part of the arm.
- `outcome` ∈ {`content`, `empty`}: `empty` iff the decision's admission refusal is `no_content` (the empty
  deletion, its repair handoff and the park exit are always `no_content`); otherwise `content`.
- `reader` ∈ {`backend`, `backend-sync`, `backend-sync-backfill`, `backend-integration`, `backend-listen`,
  `pusher`, `other`}: `K_SERVICE` (Cloud Run), else `DD_SERVICE` (GKE). Any other value is `other`.

No uid, digest or bucket ever reaches a label. One reader per process, so at most four series per instance.

**What counts as one terminal decision:**
- In `evaluate_quiet_check`: every `quiet_done` retirement on a recovery-admission refusal (`no_content` is
  `empty`; `status`, `has_job`, `tombstoned`, `locked` and the rest are `content`) or on a missing deadline, and the
  empty park exit (`record_orphan_repair` / `operator_review`). A row that already carries a `finalization_job_id` is
  not counted here: an admission already ended that check, and this wake replays a retirement that failed after the
  admission committed.
- In `quiet_finalization.run`: a committed SERVER_RECOVERY admission (`content`; its intent commit retires the
  check, so the reserved successor wake is stale), a committed empty deletion (`empty`), and the empty repair
  handoff only when this worker's generation-fenced `stop_quiet_check` actually retired it (`empty`; it now
  returns whether it committed, so a worker that lost the fence to its successor counts nothing). Without these two, the series would be biased. Cohort-arm empty rows keep
  their obligation and end in the deletion. Control-arm empty rows retire inside `evaluate`. Content admissions
  retire through the intent commit.
- Not counted: `stale`, deferred or re-armed wakes, a `request_finalization` that returns `route: noop` in
  `run()` (the check stays armed), ownership refusals, missing conversations, account fences, and document-size holds.

**One increment per committed decision:** `evaluate` runs inside a Firestore transaction that the SDK reruns after
a contended commit. The callable only records its `(uid, refusal)` decision, reset on every attempt. The counter
moves after `evaluate(client.transaction())` returns, so only the committed attempt counts, and a transaction
that never commits counts nothing. A Cloud Tasks redelivery of the same generation is `stale`. Telemetry failures
are swallowed (`except Exception: pass`), like `listen_quiet_check_empty_exit_total`.

If the post-admission retirement fails (logged as a deferred-retirement fallback), the successor wake sees the
bound `finalization_job_id` and retires without counting again.

**Scrape:** `backend/deploy/cloud_run_gmp_sidecar.yaml` keeps `omi_.*`. The enumerated `omi_(…)` group in
`backend/deploy/cloud_run_gmp_sync.yaml` (backend-sync, where the finalization route evaluates quiet checks) now
names `lifecycle_v2_quiet_outcomes_total`. `test_quiet_check_metrics_are_scraped.py` pins the family against both
profiles. `metric-inventory.prod.json` declares it.

**Read it:**

```promql
sum by (arm, outcome, reader) (increase(omi_lifecycle_v2_quiet_outcomes_total[1h]))
```

The empty share per arm is `outcome="empty"` over the arm's total.

**Rollback:** revert this PR. There is no flag, and nothing else depends on the series.
