# Keep memory search current

Disabled by default. Release runs one task at a time. **Never overlap conversation index repair** or another projection sender, including during recovery. Start before 23:00 UTC. Verify the reviewed code is in the serving backend-sync digest, the customer database is selected, and Typesense points at the correct collection with export, import and removal access. Check host health first. Never print data, identifiers, provider responses, environment values or credentials.

## Prove the query first

After read approval, use the backend Python environment under the read-only production identity. This exact one-row Query Explain uses a synthetic lower event and the same exclusive next-owner bound as the job. It executes even if the range is empty. Require success and the group index on event type, status and name. This does not test saving a cursor.

Budget the read-only population count separately. It scans the entire memory collection group and costs one read per started 1,000 index entries (minimum one). Record the returned rows and reads. Use only a positive result.

```bash
python - <<'PY'
import logging
logging.disable(logging.CRITICAL)
from google.cloud.firestore_v1 import Client, FieldFilter
from google.cloud.firestore_v1.query_profile import ExplainOptions
try:
    db = Client(project="based-hardware", database="omi-uc1")
    first = db.document("users/refresh-probe/memory_outbox/first")
    end = db.document(f"{first.parent.parent.path}\0/memory_outbox/\0")
    q = db.collection_group("memory_outbox").where(filter=FieldFilter("event_type", "==", "projection_sync"))
    q = q.where(filter=FieldFilter("status", "in", ["pending", "retryable_failure", "processing"]))
    q = q.order_by("__name__").start_at([first]).end_before([end]).limit(1)
    stream = q.stream(explain_options=ExplainOptions(analyze=True), retry=None, timeout=5)
    count = sum(1 for _ in stream)
    print("rows", count, "indexes", stream.get_explain_metrics().plan_summary.indexes_used)
    n = db.collection_group("memory_items").count().get(retry=None, timeout=60)[0][0].value
    print("MEMORY_COUNT", n, "count reads", max(1, (n + 999) // 1000))
except Exception as exc:
    print(type(exc).__name__)
    raise SystemExit(1) from None
PY
```

## Prepare one Cloud Run job

Record the approved owner, scope, read and write budgets, cadence, stop conditions and recovery plan on the operating issue. Read-only diagnostics and refused lease reads need separate allowance. Use one mode per UTC day. Verify the project's current database and runtime account before running. Use a fresh Bash shell without tracing. Stop on any failed command. Match the revision's image digest to the reviewed build receipt. Execute the default help command once to confirm the module loads before overriding its arguments. This follows [run_live_archive_repair.sh](../../scripts/run_live_archive_repair.sh) and streams the serving container's environment and secret references directly into the job. Its default command only prints help.

```bash
job=backend-sync-memory-search-refresh
scope=(--project=based-hardware --region=us-central1 --quiet)
refresh_search() {
  [[ $(date -u +%H) != 23 ]] || return 1
  local IFS=,
  gcloud run jobs execute "$job" "${scope[@]}" --wait --args="-m,jobs.memory_search_refresh${*:+,$*}"
}
(
set -euo pipefail
umask 077
revision=$(gcloud run services describe backend-sync "${scope[@]}" --format=json |
  jq -er '[.status.traffic[] | select((.percent // 0)>0)] |
    select(length==1 and .[0].percent==100) | .[0].revisionName | select(test("^backend-sync-[a-z0-9-]+$"))')
gcloud run revisions describe "$revision" "${scope[@]}" --format=json |
  jq -e --arg job "$job" '
  .spec.serviceAccountName as $sa |
  select($sa=="backend-runtime@based-hardware.iam.gserviceaccount.com") |
  ([.spec.containers[] | select(.image | test("^(gcr[.]io/based-hardware|us-docker[.]pkg[.]dev/based-hardware/gcr[.]io)/backend@sha256:[a-f0-9]{64}$"))] |
    select(length==1) | .[0]) as $app |
  select(any($app.env[]; .name=="OMI_ENV_STAGE" and .value=="prod")) |
  select(any($app.env[]; .name=="FIRESTORE_DATABASE_ID" and .value=="omi-uc1")) |
  select(any($app.env[]; .name=="ENCRYPTION_SECRET" and .valueFrom.secretKeyRef.name)) |
  select(all("TYPESENSE_HOST","TYPESENSE_HOST_PORT","TYPESENSE_API_KEY"; . as $key |
    any($app.env[]; .name==$key and (.valueFrom.secretKeyRef.name or .value)))) |
  (.metadata.annotations | with_entries(select(.key | test("^run.googleapis.com/(network-interfaces|vpc-access-egress|secrets)$"))) |
    select(."run.googleapis.com/network-interfaces" and ."run.googleapis.com/vpc-access-egress")) as $network |
  {apiVersion:"run.googleapis.com/v1",kind:"Job",metadata:{name:$job},
   spec:{template:{metadata:{annotations:$network},spec:{parallelism:1,taskCount:1,template:{spec:{
     serviceAccountName:$sa,maxRetries:0,timeoutSeconds:"1500",
     containers:[{image:$app.image,env:$app.env,command:["python"],args:["-m","jobs.memory_search_refresh","--help"],
                  resources:{limits:{cpu:"2",memory:"4Gi"}}}]
   }}}}}}' | gcloud run jobs replace - "${scope[@]}"
gcloud run jobs execute "$job" "${scope[@]}" --wait
)
```

## Choose one launch

Set `MEMORY_COUNT` from the approved count above. Keep the execution name in `EXECUTION`. Check terminal status and read the final JSON even on success. Missing output is inconclusive.

```bash
gcloud logging read "resource.type=cloud_run_job AND resource.labels.job_name=\"$job\" AND labels.\"run.googleapis.com/execution_name\"=\"$EXECUTION\" AND log_id(\"run.googleapis.com/stdout\")" \
  --project=based-hardware --order=desc --limit=1 --format=json |
  jq -e '.[0] | (.jsonPayload // (.textPayload | fromjson)) | select(type=="object")'
```

- Read-only model with `refresh_search --sample --population "$MEMORY_COUNT"`. No recovery or durable counters.
- Separately approved sample with `refresh_search --sample --apply --population "$MEMORY_COUNT"`. The backlog lease and counters apply. Neither cursor moves. Recovery is skipped. Even a crash consumes the sample. A subsequent launch returns `sample_refused` unless a fresh sample of the remaining queue is explicitly authorized with `--again`.
- Only after measured cost and time approval, use `refresh_search --apply` for backlog. Check the sample's `largest` and `max_seconds` first. Launch back to back after each confirmed lease release until a full cycle finds no eligible work. Plan at most 72 launches per UTC day and at least two UTC days under the read cap. On later days use `refresh_search --regular --apply` for hourly maintenance. No scheduler is installed.

Recovery goes first. Stop the backlog if two or more accounts repeatedly stall launches. Track repeat notes privately and compare `ready`, `too_young`, `owners`, `retired`, stop reasons and the waiting count between runs. The “Queue no-drain (3)” alert watches worker completions and misses this job's progress.

## Rollback by stopping and recovering

Stop new launches. If immediate cancellation is necessary, set `EXECUTION` to the exact running execution name. In another authorized shell run

```bash
gcloud run jobs executions cancel "$EXECUTION" --project=based-hardware --region=us-central1 --quiet
gcloud run jobs executions describe "$EXECUTION" --project=based-hardware --region=us-central1 --format=json |
  jq -e '.status | select(.completionTime and (.runningCount // 0)==0) | {completionTime,cancelledCount,failedCount,succeededCount}'
```

Require a completion time and zero running tasks, then **wait 22 minutes** for the lease. Keep the same job, target and mode. Run `refresh_search` alone for backlog or sample recovery, or `refresh_search --regular` for regular recovery. Repeat until **`notes=0`**. The normal recovery-only stop is `disabled`. Each launch visits up to 100 notes before ordinary work. The final inventory has up to 30 seconds within the lease, UTC and budget limits to report `ready` and `too_young`. Allow ten minutes from the most recent mutation before retrying young notes. Missing totals, `notes_unknown`, `busy` or `release_failed` require another verified recovery after checking lease ownership. Escalate recurring failures or exhausted limits. Never erase notes, unlock an active lease or rewind counters.

Each mutation first timestamps a versioned note outside the user tree. Ten minutes bounds late writes by operational assumption. Refresh live owners from authoritative data. A missing parent alone cannot authorize removal. Leave grace and invalid deletion markers alone. For a blocking deletion fence or confirmed absence, remove exported IDs in batches and verify emptiness. Recovery repairs current search membership. It cannot restore previous search content or recreate retired rows. Serving code is unchanged.

## Read the totals and budget

Discovery stops at eight minutes or 100,000 reads, including admission. Budget one seek and at least one count read per owner (one per started thousand memories), one empty seek and one retry per failed discovery read. A lost count costs at most 1,000 reads. A count reaching its reservation stops discovery with `preview_limit`. The rest of the 20-minute window is for refresh. `candidates`, `waiting_memories` and `largest` describe counted owners. `oversized_share` is the memory fraction above 90,000. These owners need separately budgeted, isolated work with a suitable lease. Never override the limit.

Five 90,000-memory accounts do not fit. Select at most one above 30,000, the largest within the limit. `deferred` and `deferred_memories` count the others above 30,000 within the limit. Fill the five largest slots from the remaining owners at or below 30,000. Each represents itself. Pick one random owner per equal-count stratum of the rest, up to 195, and shuffle all strata. At 900 imports the minimum sleep alone is 225 seconds. Allow also for scans, source checks and removals. Even one large account may time out.

- The model assumes all memories qualify, one source per memory per scan and deletion of matching rows. It counts sample rows while budget remains, then assumes one per account (`assumed_rows`). Add the difference between a write and a delete for each cleanup row and allow for removals.
- Compare `accounts`, `success`, `skipped` and `index_equal`. A concurrent addition can leave its own event and make the last two success counts differ. Inspect exception classes, `provider_errors`, `generation_mismatch`, `blocked`, `pending_recovery`, `no_eligible_rows`, `scanned` (both passes), `sent` and `removed`. A `discovery_time` stop alone is expected on a large queue. The prefix follows random account IDs, independent of size. Its estimates may support approval with `candidates`, `success` and `represented` alongside. The approver must explicitly accept every other gap, including errors, other partial stops, deferred owners and fewer than 200 successes.
- `retired_upsert`, `retired_delete` and `retired_barrier` count settled versions. Only older validated waiting keyword rows retire after confirmation, with version checks. Keep delete rows and upserts now missing or no longer indexable as delivered with `delivered_at`, their original memory ID and `graph_review_pending=true`. `cleanup_delete` and `cleanup_upsert` count these subsets. Graph citation and stale review cleanup remains owed. Preserve these rows without expiry until separately reconciled against current state. Other upserts and barriers are deleted. Leave live leases and vectors alone.
- `reserved_usd` includes unused credit. `used_usd` includes discovery, attempts and control writes. `used_usd_per_memory` uses selected memories. `waiting_usd` and `waiting_hours` weight finished strata by owner count (`represented`). `accounts_per_hour` measures active refresh time including pacing. `median_seconds` and `max_seconds` describe successful picks. `usd_per_memory`, `projected_usd` and `projected_hours` scale the represented mix to the supplied population. A `partial` estimate can be biased. No completed stratum means no projection. Allow separately for idle time, discovery, cursor calls, retries and unrepresented owners.
- Allow at most 1,000 ordinary owners per launch. For average refresh time T seconds, capacity per launch is at most min(1000, floor(1200/T)). Allow for recovery and daily limits. Imports and removals use at most 100 documents. Each request sleeps for the larger of 250 ms or four times its duration. Stop on a call over three seconds, a timeout, three provider errors, exhausted limits or the UTC boundary. Typesense network timeout is ten seconds with no retries. Escalate two passes with waiting work and no progress.
- Planning rates per million are USD 0.30/0.90/0.10 for reads/writes/deletes and USD 1 for provider requests. Verify [regional pricing](https://cloud.google.com/firestore/pricing) before use. Each mode reserves at most ten million reads and USD 15 per UTC day. Backlog also stops at USD 60 lifetime. Ordinary work leaves 100,000 daily reads and USD 1 for recovery. Unused reservations and lost replies stay spent.
