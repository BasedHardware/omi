# v3 builder: why each outline model call was made

Measurement only, no switch: prompts, cache keys, model calls, attempts and Firestore reads and writes are
unchanged.

## Why

In the 24 hours to 2026-12-10T00:00Z the builder made 269,785 outline model calls
(`omi_conversations_v3_model_calls_total{kind="outline"}`) against 72,267 summary writes, about 3.7 per
summary, and the outline lane was the largest OpenAI line. The code has four repeat sources (the open bypass,
cache-key cascades through the background block and the preceding conversation, and failure retries), but
`model_calls_total` cannot split them.

## What

`utils/conversations/v3/metrics.py` adds `omi_conversations_v3_outline_calls_total{path, miss}`, incremented
next to `model_calls_total{kind="outline"}` in `service._derive_outline`, so the two totals match.

`path`: `retry` (the stretch's failed outline was dropped to be asked again), `on_open` (an open pass asked about
a stretch that is not outline-ready, `outline_ready` false), else `ready`.

`miss`, first match wins (`utils/conversations/v3/outline_calls.py`: `miss_reason`, evidence from `Evidence`):

1. `failed`: the stretch's cache key or lines key is one of the failed rows the retry dropped, or (with the retry
   on) an overlapping loaded conversation records `v3_process_failure_reason == 'outline'`.
2. `background`: a stored outline has the stretch's `context.lines_key` (same lines and preceding conversation),
   so only the account background changed. The pass computes the lines key on a call even outside experiment
   `outline_context_on_demand`; only rows written by that experiment carry one.
3. `new`: no loaded conversation that names one of the stretch's recordings and overlaps its window carries a
   `structured.overview`.
4. `preceding`: the stretch right before it was sent to the model in this pass.
5. `lines`: every stored row carries a lines key and none matches.
6. `background`: an earlier stretch (not the one right before) was sent to the model in this pass, which
   changes this stretch's earlier titles.
7. `other`: outlined before, and stored rows without lines keys cannot tell changed lines from a changed
   background (accounts outside `outline_context_on_demand`).

All evidence is already in memory in the reconcile pass (`cached`, `existing`, the pass's own stretches); a
failure computing it answers `other` and never fails the pass. The family is added to the keep lists of
`deploy/cloud_run_gmp_sync.yaml`, `deploy/cloud_run_gmp_backend_sync.yaml` and
`deploy/cloud_run_gmp_backend_integration.yaml`.

Read after a day: `sum by (path, miss)(increase(omi_conversations_v3_outline_calls_total[24h]))`, which sums to
`increase(omi_conversations_v3_model_calls_total{kind="outline"}[24h])`.
