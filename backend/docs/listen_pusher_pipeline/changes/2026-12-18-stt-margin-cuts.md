# STT margin cuts: idle Soniox 20 s, pre-recorded Modulate VAD, Japanese to Modulate

**What changed (SCA-3656, 2026-12-18).**

- **Idle Soniox:** prod listen pins `SONIOX_IDLE_CLOSE_SECONDS=20` (the code floor)
  in `backend/charts/backend-listen/prod_omi_backend_listen_values.yaml` and the
  prod runtime overlay. The code default stays 45 s for dev and other hosts; the
  kill switch still disables idle closing. Rollback: remove the pin or set `45`.
  The VAD close already runs every 20 s before first speech; this shortens the
  post-speech VAD wait from 45 s to 20 s (the trailing `vad` trigger was
  ~12–18k closes/24 h, about 100 h/day less connected Soniox time).
- **Pre-recorded Modulate VAD:** `utils.stt.prerecorded_vad` trims canonical
  16 kHz mono PCM16 WAV/FLAC inputs (5 s to 20 min) to the same strict-VAD speech
  union with 250 ms context used by batch vendor slicing, then restores the
  returned word clock to the source timeline. `modulate_prerecorded_from_bytes`
  applies it before the one paid POST and reuses the sliced bytes on retries.
  Unsupported shapes, no speech, near-expired deadlines and VAD failures send the
  full audio unchanged. `BATCH_VENDOR_VAD_SLICING_ENABLED=false` disables both
  batch and pre-recorded slicing. `omi_prerecorded_vendor_audio_seconds_total`
  now measures only the audio actually uploaded.
- **Japanese batch routing:** the prod route table `ja-modulate-1218` removes
  the explicit `ja` Soniox-first row, so Japanese uses the Modulate-first
  `gpu_unsupported` row (Soniox failover) like other languages Parakeet cannot
  serve. `BATCH_VENDOR_LANGUAGE_SPLIT_ENABLED=false` still serves the previous
  `soniox-unsupported-1127` table.
