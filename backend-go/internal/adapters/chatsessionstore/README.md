# Chat session Firestore rules

| Rule | Test |
| --- | --- |
| Session headers preserve legacy defaults and app aliases under an authenticated owner fence. | `TestSessionRoutesUseOwnerAndLegacyShape` |
| Visible offsets and stable cursors advance across reported, automatic and malformed rows. Counts exclude reported rows. | `TestHistoryOffsetReconcileAndCount` |
| Enhanced text requires successful authenticated decryption. A thumbnail Python's signed URL cache cannot answer is signed when apid's signer is on (off by default); without it, or when it fails, the page is refused, counted. | `TestEnhancedHistoryAndThumbnailRefusal`, `TestRedisURLCacheIsPythons`, `TestFailedSignature`, `cmd/apid` `TestChatThumbnailSigning` |
| Files, memories, evidence, `chart_data` and metadata thumbnails answer as Python's route does: same bytes, same skipped messages, same cache writes, reads at most Python's plus the deletion fence (`scripts/parity/reconcile_oracle.py` runs Python's route on the emulator). | `TestReconcileReplay` |
| Clear preserves unrelated rows and commits counter and context updates with each deletion batch. | `TestClearAdjustsContextAndIsRepeatable`, `TestConcurrentClearCountsOneRemoval` |
| Cascade resumes across batch boundaries, is idempotent, and refuses deletion-marked owners. | `TestCascadeAcrossTransactionBoundaryAndFence` |
