# Python Batch sweep reads and custody stock by lane (SCA-7495 Phase C)

Observability only. No query, cadence, retry, lease, read or write changes.

## Why

The five Python Batch sweep loops on `backend-integration` are the largest remaining Firestore read origin
(the go-next inventory of 2026-12-09 puts them near 27% of production reads). Their reads reach
`omi_firestore_billed_reads_by_caller_total` with `engine="other", population="other"`, so once Go Batch
admits every new upload there is no way to tell which legacy lane (old upload, native record, WAL handoff,
coalesced upload, BYOK) still keeps them running.

## What changed

`backend/database/batch_custody_lane.py` classifies a custody row the read probe has already returned. The
probe (`database/firestore_document_probe.py`) now passes the snapshot it counted to that module. The
module reads fields of the in-memory snapshot only: `policy.provider_reason`, `projection_binding.job_id`,
`projection_binding.native_record` / `record_origin`, `record_origin`, `coalescing`, `coalesce_group`.

| series | meaning |
| --- | --- |
| `omi_batch_python_sweep_reads_total{loop,lane}` | Billed reads that returned a `batch_pipeline_<stage>_{jobs,results,intakes}` row while the read origin was one of the loops below. Floors, misses and other collections are excluded: the loop total stays in `omi_firestore_billed_reads_by_origin_total{origin="task:<loop>"}`. |
| `omi_batch_python_custody_stock{lane}` | Distinct `jobs` rows read during the latest completed periodic serving pass (`Serving.reconcile_async` from `supervise`) on this instance. |
| `omi_batch_python_custody_stock_observed_at_seconds` | When that pass ended. A failed pass, or one that read more than 200,000 rows, publishes nothing. |

`loop` is one of `batch_pipeline_serving`, `batch_projection_followup`, `batch_commit_wake`,
`batch_projection_owner_drain`, `provider_owner_drain`: the task names these loops already run under, so
the origin-to-loop map needs no change in the loops. `lane` is one of `old_upload`, `native_record`, `wal`,
`coalesced`, `byok`, `other`. Neither label carries an identifier.

Precedence: `byok`, then `wal` (`bp_wh_` job ids), then `coalesced` (merged-group manifest or intake
group), then `native_record`, then `old_upload` (any other row with a binding or policy). A row with none
of those fields is `other`. That includes rows from a query that projects fields away with `select`.
The stock pass upgrades an `other` row when the same pass reads it again in full.

## Reading it

- The stock gauge is a **paged lower bound**: a serving pass reads pages, not the whole collection. It is
  not a census; `batch-stock-census` still owns exact counts by state. Read the instance whose
  `observed_at` is newest; the maintenance leader reads the most rows.
- `sum by (lane) (rate(omi_batch_python_sweep_reads_total[1h]))` against
  `sum(rate(omi_firestore_billed_reads_by_origin_total{origin=~"task:(batch_pipeline_serving|batch_projection_followup|batch_commit_wake|batch_projection_owner_drain|provider_owner_drain)"}[1h]))`
  gives the share of the sweep reads that returned a classified custody row.
- `lane="other"` that stays large after Go Batch reaches 100% points at id-only projections or
  non-custody rows; check `omi_firestore_billed_reads_by_caller_total` for the caller.

## Cost

No Firestore reads or writes. CPU: one dictionary lookup per counted read on every origin; for the five
loops' custody rows, up to six field lookups on the snapshot already in memory.

## Scrape

The families are kept by `cloud_run_gmp_sync.yaml`, `cloud_run_gmp_backend_sync.yaml` and
`cloud_run_gmp_projection_pump.yaml` (the pump also runs owner drains and follow-ups). The sidecar
profile keeps `omi_.*` already. `tests/unit/test_batch_custody_lane.py` checks every profile.
