# Chat history reads

- Owner reads stop at the deletion fence (`TestFence`).
- Empty histories, read counts and stable cursors across tied timestamps are covered by
  `TestEmpty`, `TestReadCounts` and `TestVisibleCursor`.
- Automatic messages stay hidden (`TestAutomatic`).
- A share grant must match its owner (`TestShareGrant`).
