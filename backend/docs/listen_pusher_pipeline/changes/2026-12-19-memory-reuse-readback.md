### Measuring memory call reuse

An unchanged voice checkpoint can use either compatible key format when
display translations arrive. The owner, source revision, rendered prefix,
speaker evidence, rejection feedback and implementation checks still apply.
Only the lookup changes. New successful extractions store the ordinary digest.
Set `MEMORY_MODEL_CALL_REUSE_ENABLED=false` to keep ordinary exact checkpoint
reuse and restore the [three optional calls](2026-12-18-memory-call-reuse.md).

Verify both the code and the collector configuration before starting the
window. The old sync, integration and backfill keep rules dropped the skip
counter. The new rules admit both counters (22 samples per scrape) without
changing the scrape interval or limit. Check coverage per service and, where
available, revision. Workers initialize each fixed series at import.
Missing series, a scrape gap or fewer than two samples are unknown. A first
event before the first scrape can still be missed. For the same covered
workers and 24 hours, compare the following aggregates.

```promql
sum by (lane, outcome) (increase(omi_memory_model_reuse_decisions_total[24h]))
sum by (lane, reason) (increase(omi_memory_model_calls_skipped_total[24h]))
```

| Lane | One decision | Compare skips against |
|---|---|---|
| memory-l1 | Voice input reaching checkpoint lookup | `reused` + `compatible_reuse` + `input_changed` (translated checkpoint misses before the second lookup) |
| memories | Successful first stage of profile synthesis | All outcomes except `no_history` (merges with history) |
| memory-l2 | A reached half of a split batch, including recursive splits | `reused` + `schema` (halves after a schema failure) |

Use enabled workers only for those ratios. An empty denominator leaves the rate
undefined. The two reuse outcomes sum to the existing skip count. Only L1
`compatible_reuse` measures the additional lookup. An ordinary
`exact_checkpoint` already saved a call before this change. Failed first
stages, unrelated external text calls and successful unsplit L2 calls are
outside these decisions. No counter implies that a write committed.

For attribution, pair the same eligible inputs with reuse on and off. Compare
attempts, input (including cache reads and writes), output and rate-card cost
per completed unit, including failed attempts and fallback. Keep service tier,
model, route and wait state matched. Whole-lane usage per audio hour is a
fleet check only. Never multiply skips by an unrelated lane average.
