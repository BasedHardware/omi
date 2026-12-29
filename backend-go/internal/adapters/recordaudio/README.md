# Sealed record audio

The worker passes a capture-ordered, pinned object reader. Each emitted PCM unit is provisional until the full read succeeds. Admission rechecks the manifest under the privacy fence.

| Rule | Test |
| --- | --- |
| Quantize on the first capture grid and check both Finish clocks against the last accepted slice | `TestClock` |
| Earlier samples win, a gap over 30 seconds splits the unit | `TestOverlapAndGap` |
| Limit each unit to 30 minutes and bound references and units | `TestTwoHours`, `TestLimits` |
| Pin retained bytes, decrypt each envelope and reject stale evidence | `TestWalkRecordEnvelopes`, `TestStrictRecord` |
| A missing unit cannot submit a shorter recording | `TestSourceCrashMissingAndResume` |
