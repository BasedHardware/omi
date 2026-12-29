# STT margin cuts: idle Soniox 20 s, Japanese to Modulate

**What changed (SCA-3656, 2026-12-18).**

- **Idle Soniox:** prod listen pins `SONIOX_IDLE_CLOSE_SECONDS=20` (the code floor)
  in `backend/charts/backend-listen/prod_omi_backend_listen_values.yaml` and the
  prod runtime overlay. The code default stays 45 s for dev and other hosts; the
  kill switch still disables idle closing. Rollback: remove the pin or set `45`.
  The VAD close already runs every 20 s before first speech; this shortens the
  post-speech VAD wait from 45 s to 20 s (the trailing `vad` trigger was
  ~12–18k closes/24 h, about 100 h/day less connected Soniox time).
- **Japanese batch routing:** the prod route table (then `ja-modulate-1218`) removes
  the explicit `ja` Soniox-first row, so Japanese uses the Modulate-first
  `gpu_unsupported` row (Soniox failover) like other languages Parakeet cannot
  serve. `BATCH_VENDOR_LANGUAGE_SPLIT_ENABLED=false` still serves the previous
  `soniox-unsupported-1127` table.
