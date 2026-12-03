# Retire the dormant STOP_PCM phase and the Parakeet ja window

Two dark rollouts are deleted, with the code paths only they reached. Both were
off or at zero on every committed serving surface, so serving behavior does not
change. The feature flag registry records all four names as retired (decision
kill, owner two-lane lead).

## STOP_PCM (`AUDIO_ARCHIVE_STOP_PCM_ENABLED`, `AUDIO_ARCHIVE_STOP_PCM_PERCENT`)

STOP_PCM was the as-captured archive's Phase 2. Once raw-live coverage for a
batch was committed and verified byte-identical, the pusher would skip the
decoded PCM16 chunk write. The durable audio outbox and lossless PCM compaction
(c6f8c99c767) superseded it, and it never ramped. The enable flag was `false`
and the percent `0` in the composed dev and prod manifest and in the dev and
prod listen and pusher charts.

Removed:

- the `STOP_PCM` phase in `config/audio_archive.py`, both its enable and its
  own cohort percent;
- the skip branch in `utils/other/storage.upload_audio_chunks_batch`, its only
  callee `raw_audio_read.verified_pcm_paths`, and the
  `omi_audio_archive_pcm_writes_avoided_total` counter, which only that branch
  incremented;
- the STOP_PCM term of the 60-second part-commit condition in
  `utils/other/live_audio_archive.py`. The condition is now `self.durable`
  plus the unchanged pack-length test. The durable path is untouched; the
  removed term could only add commits when the outbox was off and STOP_PCM
  admitted the owner, which never happened.

Custody is unchanged. The pusher always writes the PCM16 chunk, as it did with
STOP_PCM off. READ, LIVE, COALESCE, SYNC and REGIONAL_CACHE keep their current
behavior; REGIONAL_CACHE is now the only phase that ramps on its own percent.

## Parakeet ja window (`PARAKEET_JA_WINDOW_PERCENT`, `HOSTED_PARAKEET_JA_API_URL`)

These routed an owner-hash share of Japanese live sessions to a Parakeet window
on a separate ja model deployment. The live Parakeet GPU fleet is retired
(`prod-omi-parakeet` and `prod-omi-backend-listen-parakeet` run 0 replicas, see
[the GPU retirement runbook](../../operational/streaming-gpu-retirement.md)),
no ja deployment exists, and neither env var was set on any serving surface.

Removed: `config/parakeet_ja.py`; its uses in `config/live_stt_registry.py` and
`utils/stt/{live_rollout,live_router,live_cost_health,live_session,parakeet_window,streaming}.py`;
the parakeet chart's `ja-deployment.yaml` template and `ja` values block; and
`tests/unit/test_parakeet_ja_window.py`.

Japanese routing is unchanged. With the percent at 0, no owner was allocated the
ja window, so `window_language_supported` refused `ja` and the Parakeet target
was not capable of it; Japanese went to Modulate or Soniox. Both checks now
refuse `ja` because no deployed Parakeet model lists it, which gives the same
result. The window endpoint moves to
`config.live_stt_gpu_fleet.parakeet_window_endpoint()`: empty while the fleet is
off, otherwise `HOSTED_PARAKEET_API_URL`. `connect_window` no longer takes a
language, and the session's engine map drops `parakeet_window_language`, which
only the ja pool check read.

## Rollback

Plain revert of the removal commit. It restores the env reads with their code
defaults (`false`, `0` and empty), which is what every surface serves today, so
a reverted service behaves exactly like the current one.

See [the pipeline contract](../../listen_pusher_pipeline.mdx), [the archive
runbook](../../runbooks/sync-ingest-archive.md) and
[the generated flag registry](../../feature-flag-registry.md).
