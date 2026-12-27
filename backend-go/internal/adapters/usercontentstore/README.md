# User content storage

- `TestFencedWrites` checks monotonic heartbeat counters, profile patch merging, person name reuse and generation changes, and the deletion fence.
- `TestSharedProjection` checks recap search, the public field projection, stale Redis state and deletion.
- `TestSharedAppliesTheRecapVisibilityRule` checks that a shared read answers a hidden recap as missing.
- `TestSharedHidesARecapWithADeletedSource` checks that a shared recap with a deleted source conversation is answered as missing, and as unavailable when a marker cannot be read.
- `TestChatFeedback` checks the message update and the normalized feedback record on Firestore.
- `TestPeopleStatsIgnoreNaNSegmentTimes` checks that an unordered segment contributes no duration and the other speech still counts.
- `TestRecapPagesKeepWholeFloatCountsAndDurations` checks that integral Firestore doubles count toward the page offset and fractions do not.
