# GPU feed parity fixture

The local Python bridge test in [gpuipc](../adapters/gpuipc/README.md)
still drives the scheduler. The standalone benchmark has been retired.

| Rule | Test |
| --- | --- |
| Reserve PCM before starting I/O. Bound preparing plus ready by 1,800 seconds, 57,600,000 PCM bytes and three flights of preparation credits per live consumer (minimum four units). Each running consumer holds one additional flight. Treat input order as owner order. | `TestCreditAndOrdering` |
| Prefer fresh owner heads. Reserve one of multiple slots while a fresh head prepares. Steal ready work in 30-second duration buckets, then claim order. Promote the oldest within its priority class after 7.5 seconds. Expire at 15 seconds from authorization. | `TestFreshReservationBucketsAndExpiry`, `TestLongClipAgesAheadOfShortBucket` |
| Dispatch up to eight eligible units on one slot without waiting to fill it. Preserve the last fresh slot. | `TestFlightCreditsAndShortDrain`, `TestFlightPreservesFreshReservation` |
| Accept exact sample counts and only canonical, mono, uncompressed, little-endian 16 kHz PCM16. | `TestPCM` |
