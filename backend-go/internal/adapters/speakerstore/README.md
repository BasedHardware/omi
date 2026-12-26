# Speaker stores

| Contract | Test |
| --- | --- |
| Signed URL, shared cache, and duration behavior | `TestGCSSignedURLMatchesPythonV4`, `TestProfileReadsSharedCacheAndSignsOnlyMisses`, `TestProfileRedisFailureModes`, `TestStatusHTTPWithFirestoreGateAndRedis` |
| Set pacing, binding receipts, and dismissal counters | `TestPromptTransactionsAndEvent`, `TestShownSkipsReplacedBinding`, `TestConcurrentDismissals` |
| Ignored voice visibility, ordering, and cap | `TestIgnoredVoicesVisibilityOrderAndCap`, `TestConversationVisibilityUsesDefaultPythonFlags` |
| Settings defaults and explicit consent values | `TestSettingsDefaultsAndExplicitFalse` |
| Pin generations, retries, and absence of receipts | `TestPinWritesNoReceiptAndRetryWritesNothing`, `TestPinPersonPublicProjection` |
| Deletion fence after shell admission | `TestDeletionBetweenAdmissionAndMetadataTransaction` |
