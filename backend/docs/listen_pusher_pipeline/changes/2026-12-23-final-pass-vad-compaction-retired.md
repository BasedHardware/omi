# Final-pass VAD compaction is retired

Moved here from [the batch pipeline contract](../batch-pipeline.md#dark-batch-worker-gpu-and-compaction-boundaries-pr-21674)
to keep that page within its size budget. Nothing about the behaviour changed.

`TRANSCRIPTION_FINAL_PASS_VAD_COMPACTION_ENABLED`, the optional local VAD compaction read,
served off on every surface and was retired 2026-11-22.

PR 21674 left WAL pre-STT proof matching unchanged. Its bounded coverage outcome/reason
diagnostics explain conservative abstention.
