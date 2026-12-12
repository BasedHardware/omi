# Pod-local GPU feed prototype

Run from `backend-go` with the backend Python environment set up.

```sh
go run ./cmd/gpufeed --bench
go run ./cmd/gpufeed --workers 3 clip1.wav clip2.wav
```

Both commands use local simulator processes, one socket per process. Supply only
approved local canonical PCM16 WAVs. No queue, cloud, model loading, persistent
write, or deployment is connected. The corpus path changes PCM and duration
accounting. The simulator always charges a fixed kernel time per unit.

## Rules and tests

| Rule | Test |
| --- | --- |
| Reserve PCM before starting I/O. Bound preparing plus ready by 1,800 seconds, 57,600,000 PCM bytes and four credits per live consumer. Each running consumer holds at most one additional unit. Treat input order as owner order. | `TestCreditAndOrdering` |
| Prefer fresh owner heads. Reserve one of multiple slots while a fresh head prepares. Steal ready work in 30-second duration buckets, then claim order. Promote the oldest within its priority class after 7.5 seconds. Expire at 15 seconds from authorization. | `TestFreshReservationBucketsAndExpiry`, `TestLongClipAgesAheadOfShortBucket` |
| Accept exact sample counts and only canonical, mono, uncompressed, little-endian 16 kHz PCM16. | `TestPCM` |
| Use the same input trace for all three arms. | `TestTrace` |

The age and per-consumer depth are prototype choices. The window is a finite
list of references, not preclaimed work. The adapter claims one lease per
eligible reference. No ahead-of-time grant may outlive its lease or be reused
for a different attempt. The current replay only simulates fetch and admission.
A future queue adapter must preserve durable owner ordering across retries,
guard fetch/decrypt, bind current privacy and funding authority to each attempt,
and publish atomically under that authority. See [IPC](../adapters/gpuipc/README.md).

## Measurement

36 synthetic units rotate through 30, 45, 60 and 75 seconds. Each has a distinct
owner and fresh priority. Simulated fetch takes 1,800 ms for IDs congruent to 1
modulo 11, otherwise 100 + (137 × ID modulo 401) ms. Admission takes 1.8 s.
The baseline assigns alternating units to two Python FIFO pumps. Each waits for
its fetch and admission before computing. Go overlaps the same delays across
claims and dispatches whichever eligible payload is ready to the next free
process. All arms use the same socket and convert the same PCM. VAD, ASR and
diarization sleep for 0.10, 0.34 and 0.29 seconds per unit respectively.

Exclude startup, include initial fill and final drain. Busy is measured runner
time divided by process count × wall time. Empty is the fraction of those slot
seconds spent waiting without an eligible payload, including baseline serial
fetch/admission and idle tails. IPC is summed socket round-trip time minus
measured runner and simulated wait time, normalized per audio-hour. It includes
PCM conversion, serialization and OS scheduling. Scheduling outside the round
trip means busy and empty need not sum to 100%. Throughput is audio seconds
divided by wall seconds. No CUDA kernel, device contention, VRAM limit,
network capacity or transcript quality is modeled. L4 density requires a
separate paired hardware replay.
