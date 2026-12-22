# Batch admission percentage survives deploys

The admission source of truth is the existing Firestore control document
`rollout_cohorts/_ramp`, field `envs.prod.percents.batch-pipeline` (or the
corresponding environment). `database/rollout_cohorts.py` validates it and
revision-checks writes with atomic history. `utils/rollout/runtime_percent.py`
caches it for 30 seconds, bounds reads to one second without SDK retries, and
keeps the last good value on errors. Cold reads with no usable document use
`BATCH_PIPELINE_PERCENT`, defaulting to zero. Explicit policy replay flags stay
hermetic. The existing `BATCH_PIPELINE_ENABLED` master switch still applies.

`utils/rollout_cohorts.py` warms the percentage and membership caches before
admission, including HTTP worker preloads and async listen/sync warmups. Async
warmup shares a 1.25-second budget and never blocks the event loop. An unavailable
read can still use the documented fallback after failure is confirmed. While a
cold read is pending, the effective percentage stays at zero; a stale env
fallback cannot admit traffic before the remote value arrives.

Deploy manifests and listen charts omit `BATCH_PIPELINE_PERCENT`. Cloud Run's
merge update preserves any old env value solely as a fallback. A fresh install
uses the code's zero default. Neither a deploy nor its post-deploy env restore
is a ramp operation. Do not add this key back to rendered deployment config.

Allowlist membership is already independent runtime config:
`rollout_cohorts/{uid}.cohorts.prod.batch-pipeline`, read through the bounded
60-second membership cache. Use `backend/scripts/rollout_cohort.py` and the
[cohort migration runbook](rollout-cohorts.md); do not move or union memberships
as part of seeding a percentage. Explicit stored denials beat retained env
fallbacks. A percentage rollback does not revoke separately granted members.
The cohort migration verifier validates `_ramp`, `stt-cap-dispatch`, and
`held-content` control documents separately and retains its full member-inventory
bound after seeding.

## One-time migration (rollout lead)

The code change does not write production or enable a ramp. The brief's intended
seed is **0%**. Verify the current effective percentage on every traffic-serving
artifact and read the existing document before applying that seed; historical
ladder comments are not live evidence. Preserve unrelated percents, environments,
membership and locks. In particular, do not lower `first-summary` from its
existing quality floor. No new credential or collection setup is required.

Use the existing `backend/scripts/rollout/ramp_set.py`. With the appropriate
read-only GCP tier, inspect `--env prod --show`. For the lead's authorized write,
select `prod-operator`, then dry-run:

```bash
backend/.venv/bin/python backend/scripts/rollout/ramp_set.py \
  --env prod --percent batch-pipeline=0 --expected-revision <observed-revision> \
  --actor lead --reason seed
```

Review the plan, then add `--apply` to perform the CAS write. If a populated
entry already exists, follow the tool's operator-lock protocol first; never
clear someone else's lock or retry a stale revision blindly. Read back with
`--show`. This lane performs no seed or other production write.

## Controller, train and guard cutover

There are two controllers: public `backend/scripts/rollout/ramp_controller.py`
already writes this document; the workspace `infra/rollout/bin/ramp_controller.py`
prepares external operator packets which still edit Cloud Run env. Retain the
approved controller's authority, attribution, hold and epoch checks while moving
its final write to `write_ramp`: expected revision, actor, reason, and gate verdict
must be recorded together with history. Use the existing public writer instead
of raw Firestore updates. All rollback writers must use the same document too.

Before any positive remote ramp, the lead must migrate and qualify these
workspace-owned tools together (outside this public PR):

| Tool | Required change |
| --- | --- |
| `infra/rollout/bin/ramp_apply.py`, ladder operator packets | Replace percent env/traffic edits with a guarded remote CAS write. Keep unrelated service settings under their existing owners. |
| `infra/rollout/ops_env.py`, `bin/train.sh` | Stop saving/restoring the percentage as ramp intent. A train never writes `_ramp`. |
| `serving_revision.py`, controller/observer, `paired_gate.py`, ladder C | Compare effective runtime percent and config revision; env entries alone cannot prove apply or rollback. Preserve serving-artifact and epoch checks. |
| External rollback/paired packets | Change the remote percentage, retain paired mobile ordering and verify the runtime readback. |

The public in-cluster guard (`charts/incluster-guards/files/batch_guard.py`)
also rolls back **env only**, and its snapshot requires an env entry. Its
checked-in release is disabled pending separate qualification. It cannot be
activated or relied on after this cutover without a reviewed remote rollback
path and the separately approved access it needs. Verify its installed state;
do not infer it from Git. Preserve an effective safety owner throughout migration.

After each config write, wait at least the cache TTL plus the bounded read,
then verify effective percentage/config revision in the serving processes.
`omi_runtime_percent{name="batch-pipeline"}` reports the cached remote value;
`omi_runtime_percent_source` and `omi_runtime_percent_read_error_seconds` identify
fallback/LKG and read outages. A document read alone proves intent, not runtime
acceptance. Check every receiving artifact's release identity and a new admission
metric or log; repeat after a deploy and require the effective percentage to stay
unchanged. A stale or unknown runtime readback holds expansion.

## Rollback

Revert the PR to restore manifest defaults and the previous warmup behavior;
the existing env fallback still works when no remote percentage is usable.
Keep a verified private fallback snapshot through migration. Remote config
already wins in the previous backend too, so an env-only rollback **cannot**
override a seeded document. To stop new percentage admission, the authorized
operator must CAS-write the remote value to zero and verify it after the TTL
(or use the existing master kill switch). Restore verified fallback env when
rolling back to an artifact that lacks the remote reader. Already admitted
obligations drain under their persisted policies.

## External Go Batch hold for #29267

Keep [the incident file](../../config/incident-29267.txt) on HOLD. Both the
operator and controller must use a checkout containing the guard. Older writers
and direct Firestore access bypass it. The guard changes no serving defaults.

Record the evidence required in the incident file before asking for release
approval. Keep the notes prefixed with `# ` and replace only the last line
in a reviewed change. The final line must end in LF. Use the current document revision, the target as a Python
float (for example `1.0`), the writer's actor and the full audit reason including
any preflight override. The template is

```text
#29267 prod go-batch-bucket-percent revision=<revision> percent=<target> actor=<actor> reason=<reason>
```

Every production increase requires a match, including the initial grant. Any
ramp write consumes that revision. Use the regular preflight and verify the
result in history. Restore HOLD after use. Decreases, including rollback to
zero, do not require an entry.

## Go intake pause (`rollout_cohorts/go-batch-intake`)

`go-batch-bucket-percent` now decides only an owner's first move to Go. An
owner already `to_go` or `go` keeps new uploads on Go whatever the percent says,
and no percent change seals an epoch, copies receipts or parks anyone.
Zero percent therefore no longer stops Go for enrolled owners. The pause does.

The pause is the separate document `rollout_cohorts/go-batch-intake`, never a
name inside `_ramp` (older readers reject the whole `_ramp` document on an
unknown name):

```json
{"schema_version": 1, "environment": "prod", "open": true,
 "updated_at": "<UTC>", "updated_by": "<actor>", "reason": "<ticket>"}
```

Intake is open only while an exact production document has `open: true`. A
missing, malformed, mistyped or other-environment document, an unbound process
and a cold start are all paused. A read error serves the last observed value for
at most 120 seconds, then pauses. A pause or an open takes effect within about
30 seconds. While paused, Python and apid return the retryable 503 and the phone
keeps its audio; custody never moves. Owners already `to_python` keep today's
operator-driven path. The protected Step 0 owner is outside this control.

Merge this change LAST, then open at once. Today, at percent 0, a waiting owner's
retry is handed back to Python and the upload lands. After this change that retry
gets a 503 until an operator opens intake, so the gap between deploy and open is a
service gap for every enrolled owner (about 1,798 `to_go` or `go` owners were
enrolled at 2026-12-22 20:28Z). Sequence: ship every other condition for opening first;
merge; deploy the Python services with `backend-sync` last, then `apid`; prove all five
upload services below; open. Target 30 minutes from merge to open, hard limit 6 hours.

No older Python or apid revision may serve uploads: an older Python parks enrolled
owners at percent 0, and an older apid starts a handback. The upload services are Cloud
Run `backend`, `backend-integration` and `backend-sync`, GKE `backend-listen` (the same
Python image) and the Go `apid` workload. `backend-sync-backfill` is not listed: it
served 0 requests on 2026-12-22 and is being retired (SCA-9923). The script proves
each service itself with `backend/scripts/serving_has.py <sha> <service>` (add `--gke`
for `apid` and `backend-listen`) at the `ro-prod` tier; it must print `SERVING_HAS yes`
from the serving revisions' image digests, never from a build or the spec.

Owner pin check, after the last old revision has stopped and before opening (`ro-prod`,
aggregate counts only, no owner id): `python -m scripts.go_owner_pin_counts` from `backend/`.
It prints the count of `batch_pipeline_prod_owners` by `batch_engine` (`python`, `to_go`,
`go`, `to_python`) and exits 1 if any owner is `to_python`. `to_python` means a handback an
old revision or an operator started and nobody finished. Opening needs it to be zero, or
each owner explained on the issue. Serving finishes such a handback on the owner's next
retry (never starts one), so wait a few retry cycles and re-count before explaining any. The count is a check, not a
deploy precondition: the new code finishes a started handback whatever the count is. At
2026-12-22 about 21:12Z (ro-prod; re-read it yourself) it read python 1491, to_go 1782, go 0, to_python 477 (all external).

To open or pause use `backend/scripts/go_batch_intake.py` (prod-operator tier,
dry run by default, compare-and-set on the current document, prints before and
after). Opening requires `--confirmed-revisions` with a proven source SHA for each
of the five services above, and the script re-reads what is serving and refuses if any differs. It also refuses unless the last non-empty line of `backend/config/incident-29267.txt` is the reviewed opening entry below, written by the same actor. The confirmed revisions are recorded in the document. The script targets Firestore database `omi-uc1` and prints it. Pausing never needs it.

The opening entry is a line of its own, separate from the percent-increase entry and from HOLD
(trailing text, a missing final newline, a different actor or an unreadable file all refuse):

```text
#29267 prod go-batch-intake OPEN actor=<actor> reason=<ticket and why>
```

Before opening, re-read the `backend-sync-backfill` request count (Cloud Monitoring
`run.googleapis.com/request_count`, `ro-prod`): it must still be 0, because the deploy
action still deploys that service and it is not in the proven list. The script also
refuses any SHA that does not contain this change (`backend/scripts/go_batch_intake.py`
must exist at that commit), so an older build that serves everywhere cannot pass.

```text
go_batch_intake.py --state open --actor <actor> --reason "<ticket> <why>" \
  --confirmed-revisions apid=<sha>,backend=<sha>,backend-integration=<sha>,backend-listen=<sha>,backend-sync=<sha> [--apply]
go_batch_intake.py --state paused --actor <actor> --reason "<ticket> <why>" [--apply]
```

An operator handback (`go_handback_start.py`, `go_handback_continue.py`) works at any
percent and ramp revision: the signed request names the revision, which must equal
the live one, and the lock is the authority.
