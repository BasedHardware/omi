# Firestore change capture (CDC) for the region move

SCA-6184, Path B. Prod `(default)` (nam5) moves to the named database `omi-uc1` (us-central1). A snapshot copy taken
days before cutover is kept current by this tool, so the freeze only drains the tail. The plan and runbook are in
omi-workspace `data/run-2026-12-01-firestore-single-region/README.md`. **Nothing here runs in prod until the Release
owner deploys it on a `Release: Omi prod` issue.**

## How it works

```
source db ──Eventarc document.v1.written {document=**}──▶ Pub/Sub push ──▶ Cloud Run fs-migrate-cdc (worker.py)
                                                                              │ 1. read latest(path) from source
                                                                              │ 2. write it to target (full replace) or delete
                                                                              │ 3. append {path, event_time, outcome} to BigQuery
                                                                              ▼ 4. ack (2xx)
cli.py reconcile --since T: SELECT DISTINCT path since T  ──▶ re-copy each path from source (exact once frozen)
cli.py compare: byte-exact compare of logged paths, named paths, or whole collection groups
```

- **Copy-latest, not copy-the-event.** The worker ignores the event payload and re-reads the path, so event order does
  not matter. Two workers can still race on one path: A reads v1, B reads and writes v2, then A writes v1. The next
  reconcile closes that. `CDC_VERIFY_AFTER_WRITE=1` closes it inline instead: the worker re-reads the source after it
  writes and copies again if the source moved. This costs one more source read per event.
- **Values are exact.** Copies use raw protobuf `Document.fields` through the GAPIC client, not the backend's
  `database` package, so int64 vs double, NaN, -0.0, ±inf, int64 extremes, microsecond timestamps, bytes, geopoints and
  map keys are copied bit for bit. `compare` uses deterministic protobuf serialization, so a NaN equals a NaN and an
  int 1 differs from a double 1.0. `create_time` and `update_time` are server metadata and **will** differ; see
  `timestamp-audit.md` in the run folder for what that changes.
- **Reference values** that name the source database are pointed at the target by default, the same as a PITR
  import does (measured in dev 2026-12-03: top-level, array and map references all came back naming the target), and
  `verify.py` fails any target reference still naming the source. `--keep-source-references` /
  `CDC_REWRITE_REFERENCES=0` turns that off.
- **Copy first, log second, then ack.** If the log write fails, the worker returns 503 and Eventarc redelivers; the copy
  is idempotent. A transient copy failure is logged as `failed` *before* the 503, so the path is covered by reconcile even
  if redelivery never succeeds (Pub/Sub keeps messages 24 h). A permanent copy failure (for example INVALID_ARGUMENT) is
  logged as `failed` and acked, because retrying cannot help; reconcile retries it and reports it.
- **The change log is BigQuery** (`<project>.fs_migrate_cdc.changes`, day-partitioned on `event_time`, clustered by
  `source_db, path`, 30-day partition expiry). It is not Firestore: a log collection indexed on a monotonic timestamp
  hot-spots above about 500 writes/s, and prod peaks near 2,300/s. A log inside the target would also be copied back by
  reverse mode. Concurrent requests share one `insertAll` per 200 ms or 500 rows (group commit). Each request waits for
  its own batch to be stored before it acks.
- **Reverse mode** (rollback after the flip) is the same worker and CLI with source and target swapped, plus a trigger on
  `omi-uc1`. **Never run both directions at once**: `cli.py preflight` fails if `fs-migrate-cdc*` triggers exist on both
  databases. Delete the forward trigger at the freeze, before the reverse trigger is created.
- **Transactions are copied document by document.** The target can show half of a multi-document commit for a moment.
  That is harmless before the flip, and the final reconcile runs on a frozen source.

## Proven in dev (2026-12-02, PR #27118 has the full table)

Both databases were created in `based-hardware-dev` for the test: a nam5 source and a us-central1 target. The run used
synthetic load covering every value type, hot documents, deletes, multi-document commits and documents near 1 MB.

- **Throughput:** 2,370–2,437 events/s sustained, which is prod peak, with 0 failed copies.
- **Lag at peak:** commit to copied, p50 108 ms, p95 1.6 s, p99 3.2 s, using the sizing below.
- **The race is real but rare:** before reconcile, 219 of 678,771 paths (0.032%) were stale, mostly a delete followed by
  a slower create copy. After `reconcile` the exact compare showed 0 mismatches. A full collection-group compare of all
  505,789 documents also showed 0, so no event was lost.
- **Reverse mode:** the same results.

## Commands

From `backend/`, with credentials for the tier named in each step:

```bash
python -m scripts.firestore_migration.cdc.cli ensure-log --log-project P
python -m scripts.firestore_migration.cdc.cli lag --source P/'(default)' --since 1h          # lag p50/p95/p99, outcomes
python -m scripts.firestore_migration.cdc.cli backlog --subscription projects/P/subscriptions/S
python -m scripts.firestore_migration.cdc.cli reconcile --source P/'(default)' --target P/omi-uc1 --since 2h --dry-run
python -m scripts.firestore_migration.cdc.cli reconcile --source P/'(default)' --target P/omi-uc1 --since 2h --confirm-target based-hardware/omi-uc1
python -m scripts.firestore_migration.cdc.cli compare --source P/'(default)' --target P/omi-uc1 --since 2h
python -m scripts.firestore_migration.cdc.cli preflight --project P --database-a '(default)' --database-b omi-uc1
```

Each command prints `rows_scanned` (source documents read) and `log_paths` (distinct paths from the log), as the workspace
rule for production Firestore readers requires. Commands that write refuse to run unless `--confirm-target` names the
target as `project/database`. `loadgen.py` writes synthetic traffic and refuses any database not named `cdc-test*` and any prod
project.

## Sizing for prod

Measured volume (2026-12-02, ro-prod): 110M writes/day; peak about 8.4M/h (2,300/s); quiet about 2.5M/h (700/s).

| Setting | Value | Why |
|---|---|---|
| Cloud Run `--concurrency` | 250 | Requests mostly wait on I/O (read, write, group commit); CPU p50 was about 0.37 at prod peak |
| `--no-cpu-throttling` (instance-based billing) | | No $0.40/M request fee. Measured at prod-peak rate: about $38/day vs $73/day request-based |
| `--cpu 1 --memory 512Mi` | | Dev at 2,370 events/s used 33–48 instances (about 56 events/s each) |
| `--min-instances` | 3 | Scale-up bursts were the only source of rejected requests in dev |
| `--max-instances` | 150 | Dev hit its cap of 50 at 2,437 events/s, and Cloud Run rejected about 5k requests/min (redelivered, none lost). Leave room for catch-up after an outage |
| `--timeout` | 120 s | The Pub/Sub ack deadline is 10 s by default; raise the subscription's to 60 s |
| `--ingress internal`, `--no-allow-unauthenticated` | | Only Eventarc invokes it |
| Subscription dead letter | `fs-migrate-cdc-dlq` topic + `fs-migrate-cdc-dlq-sub`, 10 attempts, 7-day retention | Pub/Sub drops unacked events after 24 h. An event dead-letters only when every delivery failed, possibly including its log write, so `cli.py dlq-replay` must drain it (copy, log, ack) before the final reconcile |
| Subscription retry | min 1 s, max 60 s | The Eventarc default minimum backoff is 10 s, which sets the floor on lag after any 503 |

## Cost per day at prod volume (list prices, 2026-12-02)

| Item | Basis | $/day |
|---|---|---|
| Source reads (nam5) | 110M × $0.06/100k | 66 |
| Target writes (us-central1) | 110M × $0.09/100k (deletes $0.01/100k: about 0.1) | 99 |
| Optional `CDC_VERIFY_AFTER_WRITE` | +110M nam5 reads | +66 |
| Eventarc | events from Google sources: $0 | 0 |
| Pub/Sub transport | publish + push delivery, about 2 × 110M × payload. Payload = old + new document (protobuf). At 2–4 KB per event: 0.4–0.9 TiB at $40/TiB | 18–35 |
| Cloud Run | instance-based, measured in dev: 12,566 instance-s per 698,780 events × $0.000019 per instance-s (1 vCPU + 0.5 GiB) = $3.4e-7/event | ~38 |
| BigQuery log | insertAll, 1 KB minimum per row: 110 GB/day × $0.05/GB = 5.5; storage about 25 GB/day × 30 d retention | ~6 |
| **Total** | without verify-after-write | **≈ 225–245** |

Reconcile passes add 1 nam5 read + 1 us-central1 write per *distinct* path changed in the window. The final 2 h reconcile
at quiet hours is at most about 5M paths (≤ $7.50).

## Prod deploy steps (for the Release owner; not run by this PR)

Prereqs: `omi-uc1` exists with indexes, TTL policies and rules. The Firestore cost owner said yes on SCA-2173 (about
110M extra reads/day; stop condition: forward trigger deleted at the freeze). David approved the IAM below.

1. **Service account** (IAM; David approves): `fs-migrate-cdc@based-hardware.iam.gserviceaccount.com` with
   `roles/datastore.user` (both databases; condition on database if wanted), `roles/eventarc.eventReceiver`,
   `roles/run.invoker` on the service, and dataset-level `WRITER` on `based-hardware:fs_migrate_cdc`.
2. **Log table:** `cli.py ensure-log --log-project based-hardware` (dataset `fs_migrate_cdc`, US).
3. **Image:** build `backend/scripts/firestore_migration/cdc/Dockerfile` (context: the repository root; it ships `backend/omi_logging.py`
   and starts `cdc.main`) and push it to the prod Artifact Registry through the usual GitHub Actions image path. Record the digest.
4. **Worker** (deploy it before the trigger, so no event lands on a missing service):
   ```bash
   gcloud run deploy fs-migrate-cdc --project based-hardware --region us-central1 --image <digest> \
     --service-account fs-migrate-cdc@based-hardware.iam.gserviceaccount.com \
     --no-allow-unauthenticated --ingress internal --concurrency 250 --no-cpu-throttling --cpu 1 --memory 512Mi \
     --min-instances 3 --max-instances 150 --timeout 120 \
     --set-env-vars CDC_SOURCE_DB=based-hardware/(default),CDC_TARGET_DB=based-hardware/omi-uc1,CDC_LOG_PROJECT=based-hardware,CDC_LOG_DATASET=fs_migrate_cdc
   ```
5. **Trigger** (in the database's location, nam5):
   ```bash
   gcloud eventarc triggers create fs-migrate-cdc-forward --project based-hardware --location nam5 \
     --destination-run-service fs-migrate-cdc --destination-run-region us-central1 \
     --event-filters type=google.cloud.firestore.document.v1.written --event-filters database='(default)' \
     --event-filters namespace='(default)' --event-filters-path-pattern document='{document=**}' \
     --event-data-content-type application/protobuf \
     --service-account fs-migrate-cdc@based-hardware.iam.gserviceaccount.com
   SUB=$(gcloud eventarc triggers describe fs-migrate-cdc-forward --location nam5 --format='value(transport.pubsub.subscription)')
   gcloud pubsub topics create fs-migrate-cdc-dlq --message-retention-duration 7d
   gcloud pubsub subscriptions create fs-migrate-cdc-dlq-sub --topic fs-migrate-cdc-dlq --message-retention-duration 7d
   gcloud pubsub subscriptions update "$SUB" --ack-deadline 60 --min-retry-delay 1s --max-retry-delay 60s \
     --dead-letter-topic fs-migrate-cdc-dlq --max-delivery-attempts 10
   ```
   (The DLQ also needs the Pub/Sub service agent to have publisher on the topic and subscriber on `$SUB`.)
6. **T0 export** at a PITR `--snapshot-time` at least 5 min after the trigger is live, then import into `omi-uc1`.
7. **Catch up:** `cli.py reconcile --since <trigger-live time> --confirm-target based-hardware/omi-uc1`, then hourly
   `reconcile --since 2h` until `cli.py lag --since 1h` shows p99 under a few minutes and `failed` = 0.
8. **Freeze night:** freeze writers, then `cli.py backlog --subscription $SUB` until undelivered = 0 (Monitoring lags
   about 3 min, so wait for two zero readings) → `cli.py dlq-replay --subscription projects/based-hardware/subscriptions/fs-migrate-cdc-dlq-sub`
   until it pulls 0 (a DLQ event may never have been logged) → `reconcile --since 2h` → `compare --since 2h` must print `mismatches=0` →
   delete `fs-migrate-cdc-forward` → flip.
9. **Reverse** (after the flip, 72 h): deploy `fs-migrate-cdc-reverse` with source and target swapped, create its trigger
   in `us-central1` on `omi-uc1`, and run `preflight --database-a '(default)' --database-b omi-uc1` (it must pass, which
   proves the forward trigger is gone).

Teardown: delete the triggers, the services, the DLQ topic, and the BigQuery dataset after its last use.
