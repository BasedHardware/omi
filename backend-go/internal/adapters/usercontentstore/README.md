# User content storage

- `TestFencedWrites` checks monotonic heartbeat counters, profile patch merging, person name reuse and generation changes, and the deletion fence.
- `TestSharedProjection` checks recap search, the public field projection, stale Redis state and deletion.
- `TestSharedAppliesTheRecapVisibilityRule` checks that a shared read answers a hidden recap as missing.
- `TestSharedHidesARecapWithADeletedSource` checks that a shared recap with a deleted source conversation is answered as missing, and as unavailable when a marker cannot be read.
- `TestPeopleStatsSkipDeletedConversations` checks that deleted and discarded conversations add nothing to a person's counts or talk time.
- `TestChatFeedback` checks the message update and the normalized feedback record on Firestore.
