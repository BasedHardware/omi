# Sealed record audio

The worker passes a capture-ordered, pinned object reader. Each emitted PCM unit is provisional until the full read succeeds. Admission rechecks the manifest under the privacy fence.

| Rule | Test |
| --- | --- |
| Quantize on the first capture grid and check both Finish clocks against the last accepted slice | `TestClock` |
| Earlier samples win. Any uncovered frame defers to Python because pauses and missing objects are indistinguishable | `TestOverlapAndGap` |
| Limit each unit to 30 minutes and bound references and units | `TestTwoHours`, `TestLimits` |
| Pin retained bytes, decrypt each envelope and reject stale evidence | `TestWalkRecordEnvelopes`, `TestStrictRecord` |
| A missing unit cannot submit a shorter recording | `TestSourceCrashMissingAndResume` |

For offline parity, compare `Read`'s successful `Summary` with the same ordered
Python fragments, including repeats from a single pack. Hash the concatenated
overlap-trimmed 16 kHz mono PCM16 bytes without WAV headers. Duration is the byte
count divided by 32,000. Keep object paths out of logs and admission responses.

`TestParitySummary` checks missing middle audio, PCM evidence and a generation-only
rewrite. `TestWalkRecordMiddle` covers mixed encrypted and plain sources and a
failed middle download or decode. In workerd, `TestRecordBurst` and
`TestRecordDeadlineAndGeneration` exercise shared slots and refusal before publication.
