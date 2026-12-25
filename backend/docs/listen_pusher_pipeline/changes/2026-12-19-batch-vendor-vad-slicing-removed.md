# Batch vendor VAD slicing removed (SCA-3656)

Provider STT always sends the full unit to Soniox and Modulate again. The code path that sent
only padded strict-VAD speech to unsupported-language vendors is deleted, along with
`BATCH_VENDOR_VAD_SLICING_ENABLED` and the six prod pins that held it at `0` (#29243).
Prod has run with slicing off since that pin, so this change matches serving behavior.

Why: the K-043 seam eval lost 650–826 seam words per 10 h against a gate of 5 (KB
`evidence/2026-12-19-k043-batch-vendor-vad-slicing-seam-eval.md`). It was the third kill of
the idea, and R-20261215-03 makes deletion the end state rather than a default-off flag.

The flag and its pins are removed in one change: dropping a pin while code still read the
flag would have re-enabled slicing. Health caps and settlement use the unit duration.
An intent minted before #29243 with `attempt_vad.sent` now settles at the full duration.
The paid-attempt VAD measurement counters
([batch silence diagnostics](2026-12-11-stt-cost-and-receive-diagnostics.md)) are unchanged.
Rollback: revert this PR. That restores slicing on by default, so re-pin
`BATCH_VENDOR_VAD_SLICING_ENABLED=0` in the same revert.
