# Memory review store

| Rule | Test |
| --- | --- |
| MEMORIES-REVIEW-DETAIL checks the queue row and its canonical source under one owner fence. | `TestReviewDetailFence` |
| Canonical source authority requires a valid persisted MemoryItem and valid embedded evidence. | `TestDecodeReviewSource` |
