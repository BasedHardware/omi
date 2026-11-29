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
- `outcome` ∈ {`content`, `empty`}: named by the path that takes the transition. In `evaluate` it is `empty` iff the
  admission refusal is `no_content` (the park exit is always `no_content`); the empty deletion and its repair
  handoff are `empty`; the SERVER_RECOVERY admission is `content`.
- `reader` ∈ {`backend`, `backend-sync`, `backend-sync-backfill`, `backend-integration`, `backend-listen`,
  `pusher`, `other`}: `K_SERVICE` (Cloud Run), else `DD_SERVICE` (GKE). Any other value is `other`.

No uid, digest or bucket ever reaches a label. One reader per process, so at most four series per instance.

**Single counting point:** the committed transition of the quiet-check job into `status='quiet_done'`, in
whichever write wins it. Every write that can take that transition reads the job in its transaction already,
notes whether the prior status was not yet `quiet_done`, and counts after its transaction commits, only when its
caller named an outcome. A write that finds the check already `quiet_done` counts nothing, so concurrent
retirements of the same check count once in total. No field, write or read is added.

| Write that takes the transition | Outcome passed |
| --- | --- |
| `evaluate_quiet_check`: refusal retirement, park exit (`record_orphan_repair` / `operator_review`), missing deadline | `empty` iff refusal `no_content`, else `content` (including `has_job` and `status`) |
| `create_or_get_finalization_intent`'s post-commit `stop_quiet_check_for_conversation`, for `quiet_finalization.run`'s SERVER_RECOVERY admission | `content`, only when the intent admitted (`quiet_check_retirement.intent_admitted`, the same test `request_finalization` uses for `route: noop`) |
| `tombstone_and_delete_empty_conversation`'s retirement right after the delete commits, for `run`'s empty deletion | `empty` |
| `run`'s generation-fenced `stop_quiet_check` after a deletion, and its repair handoff (`record_orphan_repair`) | `empty` |

Every write in `evaluate` starts from `waiting_quiet` (checked first), so it is always a real transition. The empty
deletion counts before photo cleanup, so a cleanup failure cannot skip it, and a retried task finds `quiet_done`.
When a reserved successor's repair handoff races a successful deletion, the deletion's retirement or the handoff
counts, whichever commits first; the other finds `quiet_done`. When an admission's post-commit retirement fails,
the successor's `has_job`/`status` refusal retirement takes the transition and counts `content`.

Not counted (no outcome passed): `stale`, deferred or re-armed wakes, a noop intent, ownership refusals,
missing conversations, account fences, document-size holds and oversized closes, the disabled-feature retirement,
`ensure_quiet_check_progress` repairs, and every other lifecycle retirement (merges, user deletes, non-quiet
admissions, account erasure). Known undercount: if the reserved successor evaluates in the instant between a
deletion's commit and its retirement, or after both that retirement and `run`'s own failed, it retires a missing
conversation, which is not counted. It never double counts.

**Transactions:** the SDK reruns a contended transactional callable. `evaluate` resets its noted outcome at the
start of every attempt, and the two retirement helpers return their transition result from the committed attempt
only. The counter moves after the transaction returns, so a transaction that never commits counts nothing.
Telemetry failures are swallowed (`except Exception: pass`), like `listen_quiet_check_empty_exit_total`.

The counter and `record_quiet_outcome` live in `database/quiet_check_retirement.py` (re-exported from
`conversation_quiet_checks`), so the retirement writes can count without an import cycle.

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
