# Chat session Firestore rules

| Rule | Test |
| --- | --- |
| Session headers preserve legacy defaults and app aliases under an authenticated owner fence. | `TestSessionRoutesUseOwnerAndLegacyShape` |
| Visible offsets and stable cursors advance across reported, automatic and malformed rows. Counts exclude reported rows. | `TestHistoryOffsetReconcileAndCount` |
| Enhanced text requires successful authenticated decryption. A thumbnail Python's signed URL cache cannot answer refuses the page, counted (apid has no signer). | `TestEnhancedHistoryAndThumbnailRefusal`, `TestRedisURLCacheIsPythons` |
| Files, memories, evidence, `chart_data` and metadata thumbnails answer as Python's route does: same bytes, same skipped messages, same cache writes, reads at most Python's plus the deletion fence (`scripts/parity/reconcile_oracle.py` runs Python's route on the emulator). | `TestReconcileReplay` |
| Clear preserves unrelated rows and commits counter and context updates with each deletion batch. | `TestClearAdjustsContextAndIsRepeatable`, `TestConcurrentClearCountsOneRemoval` |
| Cascade resumes across batch boundaries, is idempotent, and refuses deletion-marked owners. | `TestCascadeAcrossTransactionBoundaryAndFence` |
| A report rechecks the account marker at commit, including after HTTP admission. | `TestReportRefusedAfterAdmission` |
| Device results use the Python JSON byte length, including escaped non-ASCII characters. | `TestDeviceLimitUsesSerializedBytes` |
| Journal writes check the account fence before changing the session count. | `TestSaveDuringDeletion` |
| Invalid stored dates retain FastAPI's response-validation failure. | `TestMalformedSessionDate` |
