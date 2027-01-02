## Cohere 2B vLLM batch worker: empty windows, 80 ms frame clamp, and repetition-loop retries

During the initial `batch_cohere_lane` 5% canary (`SCA-11838`), four real-world window edge cases
surfaced in `backend/diarizer/cohere2_vllm.py` and `backend/utils/batch_pipeline/cohere_text.py`:

- **Empty windows:** A single VAD window returning empty text (`""`, `words=[]`) or tiny stray
  punctuation (`<= 8` non-alphanumeric chars, `words=[]`) now returns `[]` instead of failing the
  whole chunk. `PipelineWorker` still fails the chunk with `EMPTY_ASR` when every window is empty.
- **80 ms CTC frame quantization:** vLLM's `CohereASRWordAligner` reports frame-quantized end times
  (`float(end) * 0.08`) without capping to exact sample duration or internal chunk seams.
  `timed_words()` now clamps single-frame (`<= 0.08 s`) tail overshoots to `duration` and
  single-frame internal seam overlaps to the next word's start, while continuing to reject larger
  clock errors with closed diagnostic counts/bounds (never transcript text).
- **Repetition loops and warmer-temperature retries:** Runaway greedy (`temperature=0`) loops
  (punctuation loops, consecutive char/word n-gram loops, or corroborated high-compression runaway)
  are rejected even when CTC returns word timestamps, and retry only that window at conservative
  temperatures `('0.2', '0.4')` (never retrying clean empty windows). Both recovered and exhausted
  warmer retries emit shared `record_fallback` telemetry under `component='stt_prerecorded'`.
- **Katakana double hyphen (`U+30A0`):** Attached to `_CLOSE` in `cohere_text.py` alongside `・`.

Rollout state: gated behind `batch_cohere_lane` (off by default; canary paused pending worker
rebuild and re-verification on `SCA-11838`). Verified by `tests/unit/test_cohere2_vllm.py` plus
noisy public audio evaluation (pauses, music, bar/din/club ambience, 69.82 s tail ceiling).
