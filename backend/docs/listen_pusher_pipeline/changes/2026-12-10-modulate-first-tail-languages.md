# Modulate first for the tail languages Parakeet cannot serve (batch route table)

**What changed.** The prod batch vendor route table moves from `soniox-unsupported-1127` to `modulate-tail-1210`
(`backend/deploy/batch-pipeline/vendor_route_table.prod.json`, served as `BATCH_VENDOR_ROUTE_TABLE` on
backend-sync, backend-sync-backfill, backend-integration and backend-projection-pump):

- 30 languages get an exact row `[modulate, soniox]`: Modulate Velma starts the unit and Soniox is the failover.
  They are exactly the closed `modulate_tail` bucket of
  `omi_batch_pipeline_vendor_attempt_audio_seconds_by_bucket_total` (#27833): languages Modulate lists, deployed
  Parakeet cannot serve, and outside the six eval languages.
- Mandarin, Japanese, Korean, Hindi, Arabic and Hebrew (the `eval_unsupported` bucket) have no exact row and keep
  the `gpu_unsupported` class row, `[soniox, modulate]`. So do languages Modulate does not list and any language
  added later. English and the other Parakeet languages are unchanged.
- No code, threshold, cap, slot or custody change. Selection, health, paid-once and failover run as before;
  admitted units keep their route.

**Why.** Margin: Velma lists at $0.06/audio-h and Soniox at $0.12/audio-h. The saving is $0.06 for each audio-hour
that the bucket counter attributes to `provider=soniox, language_bucket=modulate_tail`.

**Quality trade-off.** Velma was the route for these languages until 2026-11-27. The 2026-11-27 public eval
(omi-workspace `data/run-2026-11-26-multilang-stt-lab/eval/results-2026-11-27.md`) measured three of them, and
Soniox was clearly better: Malay WER 5.5% vs 16.8%, Turkish 5.3% vs 19.4%, Vietnamese 4.1% vs 15.4%. The other 27
were not measured. Dropping a language's row puts it back on Soniox first.

**Bounds.** Modulate keeps its 5,000 audio-h/day cap and 64 in-flight slots. When either refuses, or Modulate's
breaker opens, new tail units start on Soniox; they are not held. Tail units are `unsupported_language`, not
GPU overflow, so the $50/day overflow-spend alert does not count them.

**Rollback.** Put `soniox-unsupported-1127` back into `BATCH_VENDOR_ROUTE_TABLE` on the four services. That is
this table without the 30 tail rows. Units already admitted keep their route. Kill switch:
`BATCH_VENDOR_ROUTING_ENABLED=false` serves the builtin table.
