# Batch final pass shares one deadline

Reference reads and artifact assembly now use the speaker pass's existing 600-second deadline. Large passes could exhaust the earlier 180-second limit during normal reads and assembly, leaving the conversation with its capture speaker labels.

The 320 MiB and per-unit object limits still apply. A slow pass can hold its process slot longer. Reverting the budget initialization restores the 180-second limit.

See [Batch final pass binding](../batch-pipeline.md#batch-final-pass-binding).
