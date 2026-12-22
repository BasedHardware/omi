# Go Batch graduation and Python caller inventory

SCA-10339 / SCA-7495, ruling R-20261222-01. DO NOT MERGE until Go Batch has held 100% for 24 h.
Require exact-diff custody approval and verify no external owner remains parked
in `to_python` or mid-receipt import. Resolve any such owner with the old
version first. Keep the stored control at 100 throughout mixed versions.
On failure pause new intake, restore the previous Go image and verify existing
handles and cancellation state before resuming. Never reset pins or replay
an uncertain submission through Python.

Merge and deploy [apid #29558](https://github.com/BasedHardware/omi/pull/29558) first.
Verify every serving apid revision contains that change, old requests have
drained and no rollback writer is running. Keep the shared key at 100.
Immediately before merging, use the active production Firestore database
and record these aggregate counts on SCA-10339 after budgeting the reads.

```python
owners = db.collection('batch_pipeline_prod_owners')
for engine in ('to_python', 'to_go'):
    print(engine, owners.where('batch_engine', '==', engine).count().get()[0][0].value)
print('imports', owners.order_by('go_batch_handback_cursor').count().get()[0][0].value)
```

Require zero `to_python` and zero import cursors. A parked owner would
otherwise receive retryable refusals indefinitely. Complete outstanding
handbacks with the old Python tooling, preserving handles and cancellations.
A failed or incomplete read blocks deletion. The `to_go` count may be nonzero.
These pins admit new Go uploads and allow existing Python work to drain.
Verify valid epochs, no handback in progress and no active Go pin with
`session_engine_seals.sealed_through >= batch_engine_epoch` for its owner.
Counts alone cannot prove this. Require the epoch reconciliation readback.
Never rewrite pins or drop pending work to satisfy a count.

## Removed functions and their callers

| Function | Caller and remaining authority |
| --- | --- |
| `external_batch_rollback_active` | Only `resume_external_handback` and `park_external_go_owner` in external rollback. No Python-only traffic. |
| `pin_unavailable_response` | The sync router and intake return the same retryable pin error directly. Only external handback used its other branches. |
| `resume_external_handback` | Sync router and batch intake through `admission_pin`, plus `accept_upload` after a transaction fence. Keep those shared callers. A parked pin or concurrent Go claim now refuses admission. |
| `park_external_go_owner`, `finish_external_go_handback` | Resume parked and sealed external owners only. The latter also served the continuation command. |
| `_project_external_receipts`, `_transition_handback` | Finish imported handles and cancellations. Park and finish changed the owner epoch. Neither serves ordinary replay or protected Step 0. |
| `scripts.go_handback_continue.main` | Operator CLI only. Calls `production_store` and `run`. The latter calls `validate_request`, `read_control` and `observe` (local transaction callbacks `read` and `get`). Their local checks use `require` and `valid_cursor`. No service calls this command. |
| `live._native_record_cohort_contains`, `external_native_record_candidate` | Record admission and drain lookup warmed the external percent. Keep the underlying protected and external eligibility checks in the direct predicate. |
| `inline_quarantine_sweep_enabled` | Only the scheduled serving pass. With a positive interval the maintenance leader dispatches recovery. With dispatch off the pass recovers inline. Stock observation, fresh recovery and explicit reconcile remain. |

The retained BYOK and native Record flag descriptions predate graduation.
Their independent gates still apply. Neither a zero percentage nor disabling
a route returns an existing external pin to Python.

## What still keeps Python alive

* Backend, backend-sync and backfill share sync admission, ledger replay and
  privacy checks. BYOK outside its independent grant, unsupported language
  provider work, held and journal backfill, repair, coalescing and legacy
  claims need equivalent Go admission, settlement and replay before removal.
* Pendant journal enrollment and dispatch already refuse session-cohort owners at 100%. Verify that no production journal writer needs this route before rollout. Clients keep their local copy on refusal. Go needs fenced journal receipts to lift this exclusion.
* Listen and sync share native Record reservations, WAL and drain paths.
  Preserve existing claims, including parked owners, until Go owns each
  recording mode and can settle pending work. A proven Record refusal is
  distinct from an external owner rollback.
* Serving and /v2 status, reconcile, deletion and custody readers still need
  Python jobs, old handles, quarantine and cancellation evidence. Drain those
  jobs and move the readers before retiring Python recovery. Step 0 still
  calls sealed_receipts independently.
* Go apid still checks the stored percentage for admission. Keep the shared
  document readable until Go and old binaries no longer consume it.
