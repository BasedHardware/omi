# Legacy dark: retiring legacy sync without a deploy

Contract (h) of the legacy-retire swarm. Code: `utils/sync/legacy_dark.py`. Switch: `rollout_cohorts/_ramp.envs.<env>.legacy_sync`, scoped by the same entry's `percents.legacy-sync`, read through `utils.rollout.runtime_percent.legacy_sync_mode(uid)` (30s TTL; a read error keeps the last-known-good mode, and a process that has never read the document serves `dark`). Since C11 deleted legacy transcription, a stored `on` is also served as `dark`.

## Containment-only changes to retiring code

The modules in `RETIRING_MODULES` (`backend/tests/unit/test_sync_legacy_import_ratchet.py`) are
scheduled for deletion. Change them only to contain a live defect: stop data loss, a privacy or
security exposure, or an outage, with the smallest diff that does it. Put new behaviour and
durable fixes in the batch pipeline that replaces them, not in `utils/sync/legacy_segment_core.py` and its
siblings; every change there widens the gap the deletion PRs must close. A containment change
says so in its PR body and names the replacement path that carries the real fix.

## Cohort retirement

`legacy-sync` is a percent from 0 to 100 using the deployed batch admission
hash and bucket. Owners outside it retain `on`. Missing scope, invalid owners
and a process with no successful read yet (pending, or a failed first read)
retain `on`. A read error after a successful read keeps the last-known-good mode
and percents, like every other admission percent (SCA-2965: serving `on` there
re-created a few hundred legacy jobs a week after legacy went dark). Mode and percent always come from one snapshot. No per-owner identifiers are
stored in the control document. An ownerless sweep stops only at explicit 100%;
partial sweeps check each owner before claims, repair or dispatch, and
rotate dark entries by deferring scan deadlines so other owners progress. Accepted
legacy tasks and the ledger's completed/held/active/stranded fences keep their
existing behavior.

Legacy retirement uses the same deployed batch hash and an effective percent
of `min(legacy-sync, batch-pipeline)`, so it never introduces owners outside the
batch percent. An explicit legacy-percent write above the configured batch
percent is refused; lowering batch percent automatically clamps retirement at
read time, so rollback needs no second write. This follows the lead's correction
to the original bucket instruction. The existing ramp controller holds while
mode is not `on`; the lead owns these partial steps.

Rollout order is mandatory: first serve this implementation on every admission,
sequencer, recovery and final-pass revision. Older code interprets the mode
globally and cannot safely join a partial retirement. Admission ignores the
language exclusion whenever the owner's mode is draining/dark. Outside
retirement, language exclusion and legacy fallback still work as before.

The lead then writes mode and percent in one CAS with `ramp_set.py
--legacy-sync draining --legacy-percent <percent>` and the existing confirmed
preconditions. Increasing that percent requires the same preconditions again.
Since plan C C11 (Wave A2) deleted legacy sync transcription, writing `--legacy-sync on` is **no longer a rollback**: no code path creates or runs a legacy job, so an `on` upload that batch declines gets the same 409 `admission_refused` as `dark` and keeps its audio, and `/v2/sync-jobs/run` answers any legacy job task with 200 `dropped` (`legacy_retired`). Rollback is redeploying the previous image.
Missing `legacy-sync` now means zero: existing non-`on` configurations need an
explicit scope before retirement resumes. Do not turn language exclusion back
on as part of emergency rollback; accepted batch work keeps its durable route.

Global zero censuses and the bulk final-pass rehome sweep remain full-retirement
tools. Bulk rehome refuses partial scope; the upload path rehomes the selected
owner with the existing grace and revision fence. A partial dark step still
requires evidence that its selected owners have drained; global zero is not a
valid partial-cohort acceptance claim. C9's release holds, including phone/Watch
Process Now, ladder debit and the full dark soak, are unchanged.

## Modes

| Mode | Upload admission | Sequencer | In flight |
|---|---|---|---|
| `on` | today | today | today |
| `draining` | no new legacy job: `admit_or_legacy` admits batch, recent unbound fresh promotion is disabled, intake never falls back to legacy (BYOK and unsupported languages go to `provider_stt`) | dispatches only already-accepted `sync_backfill_pending` entries; registers no new owner | running legacy tasks finish; `sr-` rows on the old binding drain |
| `dark` | as `draining` | sweep and wake return 200 `legacy_dark` without claiming or dispatching; the sweep still runs enrichment repair (`reprocess.sweep`) and `summary_debt_repair.tick` until C4 moves them to `enrichment-maintenance` (lead ruling 10-19); the first-week close-out and forced close already moved there in SCA-6268 | none (entry precondition) |

A process that has never read the mode serves `dark`, and a stored `on` serves `dark` (`omi_legacy_sync_mode_read_total{source="on_retired"}`); a later read error keeps the last-known-good mode. Writing `on` to `_ramp` no longer restores legacy transcription (C11 deleted it); rollback is an image redeploy. The sequencer Scheduler job is no longer declared in `jobs.yaml` or reconciled by the deploy (SCA-2965); see "Retiring the sequencer Scheduler job" below.

## Preconditions

- **`on` → `draining`:** selected-cohort batch readiness at a clean fleet gate (full retirement still requires batch 100), C8 `provider_stt` live, cap-hold rehome live (or S12: cap enforcement held at its current cohort), parity gate PASS, the enrichment queue switch (C3) complete, **and the ladder v1 usage budget is debited for batch-admitted cap-hold units** (Subscription session ruling 10-19; lane 6 owns it)., **and onthway's operator minimal-mode redrives (#22503) are finished or moved to the batch redrive path** (lead ruling 10-20 05:17Z: `draining` stops new sequencer registration, which minimal redrive needs, and C11 deletes it). **C8 provider-STT is live in prod** (`provider_stt_live`: the provider-stt queue, `PROVIDER_STT_TASKS_*` env and the enrichment maintenance job, which also sweeps the provider-stt outbox; M3 review), **and conversations still owned by `legacy_final_pass_v1` with no live legacy job are re-homed to batch** (`legacy_final_pass_rehomed`; lead ruling 10-21 b209a5). `ramp_set.py` refuses to leave `on` until each id in `DRAINING_PRECONDITIONS` (`scripts/rollout/ramp_controller.py`) is confirmed with `--precondition-met <id>`.

  The re-home sweep is the evidence for `legacy_final_pass_rehomed`. It needs the `conversations.record_lane_owner` collection-group field index (`scripts/reconcile_firestore_indexes.py --provision-missing`, as the M2 staging cycle did for the ledger index; provision it well before the flip, the group index builds over every conversation). The gate is confirmed on leaving `on` when the re-home mechanism (#23129) serves on every revision and the dry run has sized the stock; the sweep is **applied in `draining`**, at least 5 minutes after the flip (`--apply` refuses `on` and the grace: at `on` it cannot serialize with live legacy admission), and repeated until `CLEAR` before `dark`:

  ```bash
  source ~/.local/bin/gcp-agent-env.sh ro-prod        # at on: dry run, counts only
  cd backend && .venv/bin/python -m scripts.legacy_dark.final_pass_rehome --env prod
  source ~/.local/bin/gcp-agent-env.sh prod-operator  # in draining, >= 5 min after the flip; keep the receipt
  .venv/bin/python -m scripts.legacy_dark.final_pass_rehome --env prod --apply --output <run-dir>/final-pass-rehome.json
  ```

  A conversation the sweep holds (an active legacy ledger claim, a retryable legacy row, or any legacy ledger row created in the last 10 minutes for its uid; the probe is read fresh per conversation) is re-homed later by its next upload, from the exact Redis pending index (`utils/sync/final_pass_rehome.py`). A `--limit` run reports `PARTIAL`, never `CLEAR`.
- **`draining` → `dark`:** the re-home sweep reads `CLEAR`, and the drain census reads zero twice, at least 10 minutes apart:

  ```bash
  source ~/.local/bin/gcp-agent-env.sh ro-prod        # ro-dev for staging
  cd backend && .venv/bin/python -m scripts.legacy_dark.drain_census --env prod --confirm
  ```

  It gates on `sync_backfill_pending`, sequencer active owners, `sync_redrive_required`, the depth of `sync-jobs`, `sync-jobs-fresh`, `sync-backfill` and `sync-backfill-fresh`, and `increase(omi_legacy_sync_admissions_total[30m])`. Any unavailable read blocks. Pending `stt_cap_holds` are counted but never gate: held rows are retained audio waiting on credits (5.3M in prod, 2026-11-01) and never drain to zero, and `dark` does not strand them, because eligible holds go to batch admission and spend-started holds finish on the shared segment core. Gate 4c below carries the cap-hold assurance. Inline (non-Cloud-Tasks) legacy jobs have no aggregate source; the 30-minute zero-admission window plus the 10-minute confirmation bounds them. A stranded `sr-` enrichment backlog on a legacy queue (C3's pre-switch rows still bound to `sync_handler`) is non-blocking for `dark` entry only when the enrichment route is switched (`ENRICHMENT_ROUTE=enrichment_queue`) AND the backlog's cause is external, as on staging, where the LLM gateway is blackholed (lead ruling 10-20). Every legacy count must still read zero, including non-`sr-` tasks (operator count of task names). Prod's gateway works, so prod's pre-switch backlog drains and the plain census applies. `--with-ledger` adds informational ledger counts where a collection-group index exists (prod has none).

## Transitions

Only the lead writes `legacy_sync`, under David's merge/deploy authorization; the ramp controller never does.

```bash
source ~/.local/bin/gcp-agent-env.sh prod-operator
cd backend
.venv/bin/python scripts/rollout/ramp_set.py --env prod --show          # note "revision"
.venv/bin/python scripts/rollout/ramp_set.py --env prod --legacy-sync draining \
  --precondition-met cap_hold_ladder_debit --precondition-met minimal_redrive_finished \
  --precondition-met provider_stt_live --precondition-met legacy_final_pass_rehomed --actor lead --reason draining --expected-revision <rev> --apply
.venv/bin/python scripts/rollout/ramp_set.py --env prod --legacy-sync dark \
  --actor lead --reason dark --expected-revision <rev> --apply
.venv/bin/python scripts/rollout/ramp_set.py --env prod --legacy-sync on \
  --actor lead --reason rollback --expected-revision <rev> --apply      # rollback, from either state
```

Without `--apply` each command is a dry run. A revision conflict exits 3: re-read with `--show` and retry.

Each write is a CAS on `_ramp.revision` with a history row. The change takes effect within 30s plus the in-flight request; nothing is redeployed. Record each transition in the run dir STATE.md with the census output.

## The double-processing fence

Content already claimed in `sync_content_ledger` by legacy is never re-admitted to batch and never sent to legacy admission in `draining`/`dark` (`fence_decision`):

| Ledger row | `draining` / `dark` answer | Metric reason |
|---|---|---|
| completed (valid result) | 202 `completed` with the cached segment count, no job | `legacy_completed` |
| cap hold `held` | 202 `completed` with the ledger job id, no job; the status poll answers a valid hold as completed after the Redis TTL (`completed_status`) | `legacy_held` |
| processing, fresh, Redis owner job present (or unknown) | 409 `sync_content_in_progress` with the legacy job id (the shipped "follow the owner" response, lead ruling 10-19); the running legacy task finishes it | `legacy_active` (`legacy_active_in_dark` pages in `dark`) |
| retryable, stale or untimestamped claim, Redis owner job gone (the `claim_sync_content` check), invalid completion | batch adopts it when the intake supports the ledger takeover; otherwise 409 retry-later, client keeps the audio | `legacy_stranded_adopted` / `legacy_stranded` |
| repeat-failure pause active | 409 with `Retry-After` = the pause remaining, never adopted | `legacy_capped` |

A conversation whose `record_lane_owner` is `legacy_final_pass_v1` (a durable route owner, not a ledger row) is re-homed in `draining`/`dark` by its next upload, in both the router route and batch intake, once the ramp document is at least 5 minutes old (`FLIP_GRACE_SECONDS`): a request that read `on` just before the flip can still create a legacy job after it, visible to the live-job probe only once created, and since plan C C11 the router never creates a legacy job, whatever mode it read. With no live legacy job for the uid (the Redis pending index) its owner moves to `batch_sync_v1` by the same revision-fenced CAS every owner transition uses, and the upload is admitted to batch intake, which keeps its privacy, binding and predecessor fences (`legacy_final_pass_rehomed`). While a legacy job is live for the uid, inside the grace, or when the CAS is lost to a concurrent claim, the upload gets the in-progress 409 (`legacy_active`) and the client retries; `promote_final_pass_if_current` refuses a batch-owned conversation, so a final pass still running cannot promote over batch's work. Outside `on` no new `legacy_final_pass_v1` owner is created: the shadow final pass neither claims nor starts for an unowned conversation, and an ownerless upload for a narrowed uid takes `batch_sync_v1`. The pre-flip stock is cleared by the sweep above, applied in `draining`.

An epoch-less backfill task in `draining`/`dark` never runs beside a live sequencer owner for the same uid: if the sequencer already holds the job and its sweep still dispatches (`draining`) the task is acked (`sequencer_owns_job`); while another job is the uid's active owner it answers 409 so the queue retries (`sequencer_owner_active`).

Never 503 (invariant 2). `omi_legacy_dark_ack_total{reason}` counts every fenced answer; `omi_legacy_sync_admissions_total{reason}` must stay flat outside `on`, and a non-`on` admission logs `event=legacy_dark action=legacy_admission outcome=invariant_violation`.

## Signals

- `omi_legacy_sync_mode{mode}`: the mode each process last served (1 for the active mode).
- `omi_legacy_sync_mode_read_total{source}`: reads that fell back to `on` (`absent`, `error`, `malformed`). Non-zero during `draining`/`dark` means some processes are serving legacy.
- `omi_legacy_sync_admissions_total{reason}`, `omi_legacy_dark_ack_total{reason}` as above.

## After the soak: deletion

1. Done: the soak that gated the deletion is over; its tools were removed.
2. **Lead action on `prod-operator`:** capture the live queue configs. This needs `cloudtasks.queues.get`, which `ro-prod` lacks. Commit the spec to the run dir before anything is deleted:

   ```bash
   source ~/.local/bin/gcp-agent-env.sh prod-operator
   cd backend && .venv/bin/python -m scripts.legacy_dark.legacy_queues capture --env prod --spec <run-dir>/legacy-queues.prod.json
   ```

3. Done: the deletion PRs merged.
4. Delete the queues, the `sync-backfill-uid-sequencer` job and the `backend-sync-backfill` service (lead, scripted).
5. Lane 13 books the saving from billing once billed instance-hours fall.

### Retiring the sequencer Scheduler job

Since SCA-2965 the job is absent from `backend/deploy/scheduler/jobs.yaml` and the
`sync-backfill-lifecycle` action neither reconciles it nor provisions its alerts.
`scheduler_reconcile.py` never deletes, so after that change is serving, Release
deletes the job in both projects and disables its three alert policies in the same
step. Until then, full `scheduler_reconcile.py --check` runs report the job as
`UNLISTED` drift.

```bash
set -euo pipefail
source ~/.local/bin/gcp-agent-env.sh prod-operator
JOB=sync-backfill-uid-sequencer
for PROJECT in based-hardware based-hardware-dev; do   # the dev copy is PAUSED
  if gcloud scheduler jobs describe "$JOB" --project "$PROJECT" --location us-central1 >/dev/null 2>&1; then
    gcloud scheduler jobs delete "$JOB" --project "$PROJECT" --location us-central1 --quiet
  fi
  # Verify absence before touching alerts; a describe that succeeds means the delete did not land.
  if gcloud scheduler jobs describe "$JOB" --project "$PROJECT" --location us-central1 >/dev/null 2>&1; then
    echo "STOP: $PROJECT/$JOB still exists; alerts left enabled" >&2; exit 1
  fi
done
for PROJECT in based-hardware based-hardware-dev; do
  for NAME in 'Sync backfill UID sequencer stalled' \
              'Sync backfill UID sequencer Scheduler execution failed' \
              'Sync backfill UID sequencer Scheduler heartbeat missing'; do
    for POLICY in $(gcloud monitoring policies list --project "$PROJECT" --filter="displayName=\"$NAME\"" --format='value(name)'); do
      gcloud monitoring policies update "$POLICY" --project "$PROJECT" --no-enabled >/dev/null
      [[ "$(gcloud monitoring policies describe "$POLICY" --project "$PROJECT" --format='value(enabled)')" == "False" ]] \
        || { echo "STOP: $POLICY still enabled" >&2; exit 1; }
      echo "disabled $PROJECT $NAME"
    done
  done
done
echo "OK: $JOB absent in both projects; sequencer alert policies disabled"
```

The heartbeat policy is a 10-minute absence condition, so it pages once the job
stops unless it is disabled with the job. Rollback: recreate the job from the
previous tree's `jobs.yaml` with `scheduler_reconcile.py --apply --jobs
sync-backfill-uid-sequencer`, and re-enable the policies with `--enabled`.

**Rollback after deletion:** redeploy the previous image, then

```bash
.venv/bin/python -m scripts.legacy_dark.legacy_queues recreate --env prod --spec <run-dir>/legacy-queues.prod.json          # dry run
.venv/bin/python -m scripts.legacy_dark.legacy_queues recreate --env prod --spec <run-dir>/legacy-queues.prod.json --apply
.venv/bin/python -m scripts.legacy_dark.legacy_queues verify --env prod --spec <run-dir>/legacy-queues.prod.json
python3 scripts/scheduler_reconcile.py --environment prod --project based-hardware --apply --jobs sync-backfill-uid-sequencer   # from the previous image's tree
```

and set `legacy_sync` back to `on`. Rehearsed on staging at M2 (`--env staging`, queues `staging-*`).
