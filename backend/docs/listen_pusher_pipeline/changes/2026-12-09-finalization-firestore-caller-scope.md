# Firestore caller telemetry for ordinary sync finalization

SCA-3551 adds two dimensions to the existing billed read and committed-write
caller counters. Sum over `engine` and `population` to recover the previous
Python counter totals for a Python revision. Unclassified operations use
`other/other`. Tier, origin, and aggregate cost counters keep their schemas.
This instrumentation adds zero Firestore operations and uses no rollout flag.

- **Python.** Inline sync refresh and the queued/coalesced callback share a
  source-based boundary. The persisted finalizer also classifies after loading
  and admitting the source. The scope uses the ordinary-sync completion
  predicate with prospective status `completed`. Mixed intake, queue lookup
  and claim before source classification, and delivery acknowledgement after
  the processor returns are outside this scope. Go admission of a ready hold
  stays unscoped even when reached from a Python processing attempt. Async
  executors copy context.
  BulkWriter carries caller, origin and workload per enqueued mutation across
  worker dispatch and SDK requeues. Only successful mutations are counted.
- **Go.** Workerd starts at a validated ordinary-sync serving queue intent.
  It includes retry and recovery work, including the fence that may reject
  a moved or ineligible source. The admission producer is outside this scope.
  Workerd counts found and missing batch-get documents and streamed query
  documents at receipt, including partial reads. Empty queries have a
  one-read floor and offset skips are counted. A transport retry is visible
  if it reaches a Firestore RPC. Writes count after successful commits, including
  companion privacy-token mutations. In a partial batch the per-write status
  controls whether the write counts. Pair `workerd:batch_get` and
  `workerd:run_query` for reads and `workerd:commit` and `workerd:batch_write`
  for writes that appear on the serving revision.
- **Delegated Go work.** The private sync-reference route counts its own SDK
  operations with `go/ordinary_sync` after authentication and operation
  validation. Valid requests that find a stale fence, moved revision or
  unsupported row still consume the reads used to reach that decision.
  Workerd counts no Firestore operations for the HTTP hop. Pair the adapter's
  raw Python caller values under the adapter revision with the direct workerd
  callers under the workerd revision.

The processed-attempt numerator includes retries even if they produce no
completed summary. Keep the existing closed-to-summary completion denominator.
Python job dead-letter telemetry currently uses only `sync_update` and
`requires_byok is False`. Those job fields alone do not imply an eligible
source, sync content revision, absence of merged history, or absence of Go
custody. Platform needs to account for that broader population before sealing.
The installed r3 selector also needs a reviewed binding for both exact Go
caller sources with one workerd completion denominator. Verify caller sets,
idle behavior and scrape headroom on the receiving revisions in GMP.
