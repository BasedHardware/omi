# Chat history reads

- Owner reads stop at the deletion fence (`TestFence`).
- Empty histories, read counts and stable cursors across tied timestamps are covered by
  `TestEmpty`, `TestReadCounts` and `TestVisibleCursor`.
- Automatic messages stay hidden (`TestAutomatic`).
- A share grant must match its owner (`TestShareGrant`).
- A message keeps no link to a deleted conversation, and an unread marker fails the page
  (`TestDeletedConversationIsNotLinked`).
