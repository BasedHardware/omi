# User data write adapter

Only tests mount the [user data mutations](../../../docs/ports/userdatawrite/DESIGN.md).

| Behavior | Tests |
| --- | --- |
| Memory writes and atomic batches | TestMutations, TestBatchAtomicity |
| Import retries and concurrent submissions | TestLedgerRetry, TestConcurrentImport |
| Review decisions and closed history | TestReviewCorrection, TestReviewCorrectionLinks, TestReviewResolution, TestClosedHistory |
| Deletion fences, conversation deletion and paged cleanup | TestFence, TestConversationDelete, TestPagedClear |
