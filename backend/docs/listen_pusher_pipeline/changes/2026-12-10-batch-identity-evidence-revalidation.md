# Batch identity evidence keeps time to revalidate (SCA-8151)

## What changed

- `utils/conversations/batch_identity_evidence.py` stops decoding units early enough to revalidate them.
  Every decoded unit is revalidated three times before publication: at the end of `load`, after grouping, and
  after the cache upload. The reserve grows with the number of decoded units and the measured cost of one check.
  It is capped at 40% of the budget. Reads, embedding and the next decode all stop at the reduced work deadline.
- Revalidation runs the per-unit checks on up to 8 threads instead of one after another.
- On a service without `BUCKET_BATCH_PIPELINE` (pusher), `artifacts_for` raises the typed
  `StagingBucketUnconfigured`. The resolver now refuses with `endpoint_unconfigured` before any read, instead of
  logging `batch_identity_evidence outcome=unavailable exception_type=RuntimeError`.

## Why

ro-prod, 2026-12-10 12:00–15:10Z:

- On backend-sync, 1,527 of 2,566 first-pass `resolver_exit` rows ended with `reason=other`. Of those, 1,270
  stopped in `revalidation_s`: decoding spent the whole budget (`artifact_decode_s` p50 21.5 s, 48 units), then
  revalidation raised `ArtifactReadLimit('artifact read deadline')`. That threw away evidence the pass had
  already embedded.
- On pusher, every `RuntimeError` exit took less than 0.25 s and logged no `unit_unavailable`. That matches
  `artifacts_for` raising because pusher has no `BUCKET_BATCH_PIPELINE`. `pusher-runtime` also has no grant on
  `based-hardware-batch-pipeline-staging`, so setting the env alone would turn the error into a 403.

## Rollout

No flag. A conversation whose decoding would run past the reserve now keeps a partial result with
`stop_reason=read_budget` instead of failing. Pusher's original-unit evidence stays unavailable, as before, but
without the WARNING and the exception counter.
