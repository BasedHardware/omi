## Cohere 2B vLLM batch worker: aligned repetition false-positive fix, warmer loop retries, and VRAM headroom

Observed during the `batch_cohere_lane` 25% ramp (`SCA-11838`, `2027-01-02T01:00–02:15Z`):

- **Fully CTC-aligned natural repetition (`backend/diarizer/cohere2_vllm.py`):** Previously
  `_has_repeated_char_ngram` (`min_span=24`) and `_has_repeated_word_ngram` rejected even fully
  CTC-aligned long windows when a speaker briefly repeated a short phrase (e.g. a 300 s chunk
  where all three temperatures returned `230–247` fully aligned words over `100 s` at `comp=2.91–3.10`).
  `timed_words()` now checks exact NFKC alphanumeric parity between `rows` and `text` before
  marking a window `aligned=True`; unaligned and partially aligned outputs stay on the strict
  `min_span=24` detector, while fully aligned windows only trigger n-gram rejection when the
  repeated run reaches `>= 36` chars (`>= 14` words) or `>= 40%` of the window (extreme
  compression `> 6.5` and runaway rate `> 18 letters/s` remain enforced regardless of alignment).
- **Warmer retry ladder for sticky loops (`backend/diarizer/cohere2_vllm.py`):** Extended
  `RETRY_TEMPERATURES` from `('0', '0.2', '0.4')` to `('0', '0.2', '0.4', '0.6', '0.8')`. Attempt 0
  remains untouched greedy (`temperature='0'`) and clean empty windows still never retry.
- **vLLM KV cache VRAM trim (`backend/diarizer/cohere2_vllm_server.py`):** Reduced
  `--gpu-memory-utilization` from `0.56` to `0.48`. Across 10 hours of production traffic, vLLM
  KV cache peaked at `0.6%` while PyTorch's caching allocator stepped pod VRAM to `19,538 MiB`
  against the `20,992 MiB` ramp stop; `0.48` reclaims `~1.85 GiB` immediately while retaining
  `>3 GiB` KV cache headroom (`>90x` peak usage).

Rollout state: gated behind `batch_cohere_lane` (25% ramp on `SCA-11838`); worker-only image roll
with zero `workerd` or Parakeet changes. Verified by `tests/unit/test_cohere2_vllm.py`,
`tests/unit/test_batch_cohere_lane.py`, and `pyright`.
