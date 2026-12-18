# Measure result receipt demand before retirement

SCA-9717 leaves `batch_result_attach_retirement` off. Revert this instrumentation to remove the measurement.
The [retirement release gates](2026-12-10-result-reservation-retirement.md) still apply.

| Disabled candidate | Increment per event | Enabled logical read |
|---|---|---|
| upload | One after the immutable result upload passes privacy checks, even without an attach. Includes recovery writes, silence and each alias marker. | bind |
| recover | One per successful authenticated lookup with a configured binder. Legacy objects lack metadata, so this can overestimate. | bind only with reservation metadata |
| attach | One per transaction callback reaching gs:// retirement across scheduler, provider, quarantine, held silence, speech redrive and terminal empty. | attach |

Enabled counts precede the attempted receipt get, including failures. A transaction cache hit can overstate network reads.
Count redeliveries where they reach these sites. A bind uses one transaction attempt. The store uses either five SDK
attempts or up to five single-attempt chains. For a stress scenario replace attach candidates with five times legacy
gs:// attach outcomes. Alias and silence intake already read their receipts in both modes. Do not add intake units,
multiply callbacks again, combine enabled and disabled counts or subtract reaper savings.

## Inputs and coverage

Use production-only raw counters with original timestamps. Normalize the following scrape labels to `writer` before
running the [offline coverage rules](../../../tests/promql/result_reservations/coverage.yml). Keep a unique
existing `instance` target label per writer replica. Never add application identifiers to the counters.

| Target | writer |
|---|---|
| GKE namespace prod-omi-backend, batch-pipeline-worker pods, container worker | batch-pipeline-worker |
| Cloud Run service_name in backend, backend-integration, backend-sync, backend-sync-backfill | service_name unchanged |
| Additional reachable deployments including backend-listen, pusher or desktop-backend | exact deployment name after inventory review |
| Held disposition, speech redrive, terminal empty or intake repair script outside serving | operator |

The provider-stt queue posts to backend-integration per utils/provider_stt_tasks.py and deploy/runtime_env/prod.overlay.yaml.
Verify live queue overrides and revision routing. Check operator image digest against the approved build or verify a clean
checkout, merge ancestry, imported modules, pinned SDK and effective override state. Require a verified operator freeze
or continuous export including start and exit. Exclude a role only after proving the code path unreachable.

Supply `reservation_writer_expected{writer,instance,worker_process}=1` every 30s from independent live orchestration
and operator inventory. For supervised pods, preserve the supervisor's `worker_process` label and expect one entry
per configured child (currently `0` and `1` per production pod). Omit that label for targets without child labels.
A vanished entry outside Prometheus lookback or marked stale requires external inventory reconciliation.
This PR does not provision that feed or deploy rules. Require complete inventory snapshots and reconcile
revision and process counts independently. The reference checks all five initialized stages per process every 30s.
It rejects missing, duplicate or unexpected active series, inventory aged 60s or more and samples aged 240s or more
(two configured Cloud Run intervals). Treat any lost-candidate warning, target health failure, missing inventory,
unverified first/last scrape, unexplained reset, or rule evaluation gap as unavailable. Stop on
`absent(reservation:covered)` or any of these external failures. Never substitute zero for missing evidence.
Run `promtool test rules coverage.test.yml` in `backend/tests/promql/result_reservations` for the offline fixtures.

## Rolling estimates

Evaluate every 30s. Use the candidate family for disabled days and substitute
`omi_batch_pipeline_result_reservation_reads_total` for enabled gross reads. Keep enabled history through rollback.
Sum the first result across stages and writers for the fleet. The second gives the highest ten-minute mean reads/s
per writer. The 120s Cloud Run cadence cannot resolve one-minute bursts.

```promql
sum by (writer, stage) (increase(omi_batch_pipeline_result_reservation_candidates_total[24h]))
  and on () reservation:day_complete

max_over_time((sum by (writer) (rate(omi_batch_pipeline_result_reservation_candidates_total[10m])))[24h:30s])
  and on () reservation:day_complete
```

The 10M rolling cap remains unproven. Disabled demand cannot bound new contention, transport retries or delivery
changes. A peak average cannot bound instantaneous traffic. Require an upper gross rate P in reads/s, a loss and
indirect-read allowance L in reads, worst detection and action D in seconds, and verified shutdown through the last
in-flight read T in seconds. The Release-confirmed stop owner must disable by cap − L − P × (D + T), or sooner on
telemetry loss or a safety trip. Unverified propagation blocks activation. No exception is authorized.
