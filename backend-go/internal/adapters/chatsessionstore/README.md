# Chat session Firestore rules

| Rule | Test |
| --- | --- |
| Session headers preserve legacy defaults and app aliases under an authenticated owner fence. | `TestSessionRoutesUseOwnerAndLegacyShape` |
| Visible offsets and stable cursors advance across reported, automatic and malformed rows. Counts exclude reported rows. | `TestHistoryOffsetReconcileAndCount` |
| Enhanced text requires successful authenticated decryption. Thumbnail signing dependencies gate the page. | `TestEnhancedHistoryAndThumbnailGates` |
| Clear preserves unrelated rows and commits counter and context updates with each deletion batch. | `TestClearAdjustsContextAndIsRepeatable`, `TestConcurrentClearCountsOneRemoval` |
| Cascade resumes across batch boundaries, is idempotent, and refuses deletion-marked owners. | `TestCascadeAcrossTransactionBoundaryAndFence` |
