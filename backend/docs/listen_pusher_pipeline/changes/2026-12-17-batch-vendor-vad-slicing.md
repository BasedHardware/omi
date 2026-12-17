# Batch vendor VAD slicing (SCA-3656)

[Batch vendor VAD slicing](../batch-pipeline.md#batch-vendor-vad-slicing) reuses the measured
250 ms mask for one paid request. It excludes BYOK, overflow and direct Finish. Short units,
an unusable mask or a recovered strict-VAD error use the full recording. Persistent inspection
failure still holds the original audio. Projection requires real acoustic evidence.

The provider sees a compact clock. A word crossing a join stays intact. Starts at the join
belong to the next slice and ends to the preceding slice. Speaker evidence splits at the gap.
The original speech spans, allowance duration and encrypted source remain unchanged.

Before expanding traffic, compare the unsupported-language attempt audio counter per completed
audio hour, empty and invalid responses, held units and speech near joins against full audio.
Synthetic tests in `tests/unit/test_batch_provider_stt.py` verify the submitted WAV and inverse
map for both vendors. They cannot measure recognition loss. Roll back on missing speech or
timestamp regressions with `BATCH_VENDOR_VAD_SLICING_ENABLED=0` on provider workers.
