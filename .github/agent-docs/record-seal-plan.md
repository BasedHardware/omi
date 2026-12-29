# Record seal template rehearsal

SCA-10513 remains on hold. No digest or dispatch is authorized here. Leave
`record-seal-cronjob-plan` unused to disable it. No workload rollback is needed.
This isolated `gcp_diarizer.yml` job runs from main under the production
environment and `deploy-gke-batch-pipeline-worker-prod` concurrency group.
It has no apply operation, build, rollout notification or deployment receipt.

## External prerequisite

GitHub-hosted runners cannot check the Release host's `omi-release-writer`
flock or Flow lease directly. **The trusted read-only verifier is missing.**
Leave the protected prod secret `RECORD_SEAL_PLAN_CONTROL_URL` unset until
Release provides and validates that HTTPS endpoint. A caller flag, saved
receipt or concurrency group cannot establish current ownership. No
acquisition, lease change, new grant or verifier deployment is part of this PR.

A separate order must first permit Release to hold the SCA-10513 writer lock
and the `batch-pipeline-worker` service lease from before dispatch through
completion. Recheck holds, trains, capacity, guard windows and health.
Release must approve the exact plan and actor, register the run and attempt,
and continuously monitor both controls. Stop on any loss or ambiguity.
The verifier must reject gaps even across expiry and reacquisition.

* Expect an HTTPS GET with JSON in `X-Release-Scope`. Match `issue`, `service`,
  `mode`, `plan`, `workflow_sha`, `run` and `attempt` against the authorized
  BasedHardware/omi workflow on main. Run and attempt are decimal strings.
  Compute `plan` independently as `worker_image_only.digest(record_seal_plan.parse(inputs))`
  on the reviewed string inputs. Never authorize by echoing caller claims.
* Verify both authoritative records are live for the same approved holder.
  Return HTTP 200 with JSON `scope` echoing the complete request including
  its fresh `nonce`, plus `writer_lock` and `service_lease`. Each object requires
  `held` true, `expires` in integer Unix seconds more than 60 seconds ahead
  and a unique, stable acquisition `id` (letters, digits, underscore or dash).
  Return failure on unavailable state. No redirects or cached answers.
* The runner checks before authentication, again before provenance, before
  each server patch and after readback. It binds the same two acquisition IDs
  across those checks. Samples alone cannot prove uninterrupted exclusion.

## Reviewed inputs

Use `service=batch-pipeline-worker`, `environment=prod`, `worker_dry_run=true`,
`mode=record-seal-cronjob-plan`, `branch` equal to the full merged source SHA,
and `image_digest` equal to the explicit lowercase `sha256:<64 hex>` digest of
`gcr.io/based-hardware/batch-pipeline-worker`. Leave all other inputs at defaults
except `worker_live_baseline`. Never follow the latest primary digest. Verify
attestation, revision, tree and all five guard ancestors. Release separately
checks producer contract admission before any rollout.

The baseline is a JSON object with exactly these fields, reviewed together
from the same read-only inventory of `prod-omi-backend` on `prod-omi-gke`.

* `inventory_sha256` is `worker_image_only.digest` of the parsed
  `worker_image_only.py inventory` object, binding the primary and shared consumers.
* `targets` maps exactly `CronJob/record-seal-repair`, `CronJob/record-seal-sweeper`
  and `Deployment/prod-omi-batch-pipeline-worker-t4` to objects with `uid`,
  `resourceVersion` (string), `generation` (integer) and `image` (full prior
  repository and digest). The first containers must be repair, sweeper and
  worker respectively. Both schedules must be unsuspended. T4 must be
  observed at zero without pods or an HPA. Refresh and review on any drift.

The job summary records only the plan hash, source, image, fixed target names
and validation outcomes. Each target gets two independent server dry runs
against the same version. The first must change only its image. The combined
forward and inverse must return the original spec. Neither persists a change
or validates an actual inverse generation.

**Standalone inverse stays blocked.** Require separate approval, observed
post-change generation and resourceVersion, a separate server dry run of the
exact inverse and a fresh complete marker-only zero immediately before any
inverse on `based-hardware/omi-uc1`. Include explicit null and statusless rows
under continuous writer exclusion through serving verification. Stop on any
missing proof, drift or positive count. This rehearsal establishes no serving,
drain, migration or recording clearance.
