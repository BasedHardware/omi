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

Wire contract (`go_session.py` <-> `workerd` `admitSource`): Prepare returns a
required 64-hex `source_digest` bound to `Summary` and checks `inventory_digest`
against Python's discovered fragments; Commit re-sends `source_digest` and verifies
it matches the second read. Prepare answers `410` `privacy`, before it opens an object or within about a second during the read, once the owner deleted the recording or changed its privacy. Prepare answers `503` `record_inventory` when its own listing
differs from `inventory_digest`; the parity probe counts it and Python treats it like any other failed prepare. Only explicit `503` refusals with `reason` in
`{record_busy, record_timeout}` prove refusal preceded publication and authorize
immediate Python fallback; post-stage errors or lost replies remain ambiguous and
stay fenced on Go's handle.
