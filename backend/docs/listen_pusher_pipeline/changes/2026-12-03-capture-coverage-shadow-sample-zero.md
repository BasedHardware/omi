# Stop the capture-coverage ledger shadow (sample 0%)

**What changed.** `CAPTURE_COVERAGE_MODE_SHADOW_PERCENT` is bound to `0` on every runtime that reads or writes
the coverage ledger. Before this change the key was unset, so the code default of 5% applied: one uid in twenty
read `capture_coverage` on each positioned sync segment and batch projection, and wrote it on each committed live
batch. `CAPTURE_COVERAGE_MODE` is not bound and stays at its implicit `shadow`.

The `0` bindings cover these runtimes:

- GKE `backend-listen` and `pusher`, dev and prod (Helm values, plus the `gke` sections of
  `backend/deploy/runtime_env.yaml`).
- Cloud Run `backend`, `backend-sync`, `backend-sync-backfill` and `backend-integration`, dev and prod.
  `backend-projection-pump` derives its env from `backend-integration`.

Over the 24 hours to 2026-12-03 08:10Z, `omi_firestore_billed_reads_by_caller_total` showed ledger reads only
from `backend-integration`, `backend-sync` and `backend-listen`.
Over the 24 hours to 2026-12-19 07:05Z the same three runtimes read the ledger 132,363 times and wrote it
8,173 times.

**Contract.** A rollout env var, read through `config.refactor_modes.shadow_sampled`. With the sample at 0, a uid
outside the serve cohort gets `coverage.query` answered as uncovered without a store read, `coverage.record`
writes nothing, and `coverage_crossdevice.reconcile` returns before its snapshot reads. A uid in
`CAPTURE_COVERAGE_MODE_SERVE_UID_SHA256S` or `CAPTURE_COVERAGE_MODE_SERVE_PERCENT` still keeps a complete
ledger. No production revision binds either key (read 2026-12-03, and again 2026-12-19 on every Cloud Run
revision receiving traffic and on both Deployments).

**Why.** The measurement-cost audit of 2026-12-02 (SCA-6427) found the ledger shadow costing about 0.5M
Firestore reads and 0.17M writes a day with no serve cohort to act on the answer.

**Why not `CAPTURE_COVERAGE_MODE=off`.** `off` is not output-neutral, so it needs its own decision:

- In shadow, sync intake stamps `client_device_id` and `recording_session_id` into each row's
  `capture_evidence` (`utils/capture/sync_coverage.py`, `annotate_identity`). The sync-to-live donor dedupe
  reads those keys through `utils/capture/frame_proof.py` whatever the coverage mode is. Under `off` a new sync
  row carries no session, its keys stop matching a live row that has one, and frame-proven repeats are no
  longer dropped for it.
- In shadow, a sync upload without a client device id still runs live-candidate discovery
  (`database/conversations.py`, `assign_sync_conversation`) and can be held as `sync_bridge_pending` for up to
  ten minutes. Under `off` it is not discovered and not held.

**Output.** Unchanged for every user. Outside a serve cohort every caller ignores the ledger answer and keeps the
legacy result; the sampled answers only fed counters and `event=refactor_shadow` log lines. The
`GET /v2/capture-coverage` endpoint now answers uncovered for the former 5% sample as it already did for
everyone else; no client calls it and it received no requests in the 24 hours checked.

**What keeps running.** The in-process comparisons do: `omi_capture_dedupe_shadow_total` and
`omi_capture_retry_cap_total` keep counting, and `omi_capture_coverage_admit_total` keeps counting with
`outcome="uncovered"` only. None of them reads Firestore.

**Rollback.** Revert the PR, or unset the key (or set it to `5`).

**Readback.** On each serving revision read the env and confirm the key is `0`. Then, over 24 hours after
serving, `sum(increase(omi_firestore_billed_reads_by_caller_total{caller=~"database.capture_coverage:.*"}[24h]))`
and the same for `omi_firestore_billed_writes_by_caller_total` are 0, and
`omi_capture_coverage_admit_total{outcome=~"covered|partial"}` stops increasing.

## Monthly-usage comparison off (added 2026-12-19)

**What changed.** `OMI_USAGE_MONTH_TOTAL_SHADOW_ENABLED` is bound to `false` on the same runtimes. The key was
unset, so the code default applied: 1% of monthly-usage reads and free-allowance baselines re-ran the hourly
query to compare (`database.user_usage:read_hourly_usage_for_shadow`).

**Why now.** The comparison was SCA-4276's Step 1 signal for ramping the monthly readers on listen and pusher.
SCA-4276 closed on 2026-12-18 with its readback and no ramp. Both levers read 0 on all 29 listen and 32 pusher
pods on 2026-12-19 07:06Z.

**Measured.** Over the 24 hours to 2026-12-19 07:05Z the comparison cost 417,282 billed reads: 354,398 on
`backend-integration`, 57,348 on `backend-sync`, 3,833 on `backend-listen`, 1,703 on `backend`, none on
pusher. `omi_usage_month_total_shadow_total` counted 10,112 matches, 0 mismatches, 182 errors and 64 skips.

**What is given up.** Prod `backend`, `backend-sync` and `backend-integration` serve monthly usage from the
total and its cache at 100. With the comparison off nothing samples them against the hourly rows. Turn it back
on for a service before changing either lever there.

**Output.** Unchanged. The comparison ran on a background pool and only fed counters.

**Rollback.** Unset the key or set it `true`.

**Readback.** Over 24 hours after serving,
`sum(increase(omi_firestore_billed_reads_by_caller_total{caller="database.user_usage:read_hourly_usage_for_shadow"}[24h]))`
is 0 and `omi_usage_month_total_shadow_total` stops increasing.
