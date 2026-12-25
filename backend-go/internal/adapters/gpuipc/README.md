# Local GPU socket adapter

A private Unix socket directory holds one listener. Each process connects once
and takes one flight of up to eight units at a time. The owner retains the connection until
it receives every terminal reply or retires that slot. No PCM file is created.

All integers are unsigned network byte order. A frame is a u32 byte count
excluding the count itself, u8 kind, nonzero u64 opaque attempt ID, then body.
Work IDs are unique within a replay. No user IDs, locations, lease tokens or service credentials cross the
wire. Bodies by kind follow.

| Kind | Body |
| --- | --- |
| 1 work | u32 simulated fetch delay in ms (zero outside the baseline), then 1 to 28,800,000 little-endian mono PCM16 samples at 16 kHz |
| 2 cancel | empty |
| 3 result | ≤4 MiB JSON object containing busy_ns, wait_ns and a result object. Audio is never JSON. |
| 4 drained cancellation, 5 recoverable failure, 6 fatal CUDA error | empty |
| 7 checked work | u32 JSON hint length (1–1,024), language and language-receipt hints, then raw PCM16 with the same bounds as kind 1 |
| 8 dispatch recheck, 9 dispatch allowed | empty, bound to the active attempt ID. A refusal sends kind 2 and drains the slot. |
| 10 flight start | Empty. The u64 field holds the member count (2–8). Follow immediately with that many distinct work frames of the same kind. |

A single work frame still starts a one-unit flight. The whole flight is bounded
by 1,800 audio seconds. Rechecks may name any unfinished checked member.
The consumer calls `process_batch` once and sends one terminal per unit in
request order, matching pipeline results by ID. Busy and wait time are charged
once. A fatal CUDA error ends the flight and retires just its socket. A partial
reply or mismatched ID cannot publish a result as a different unit.

The event loop in this adapter supplies I/O to the [scheduler](../../gpufeed/README.md).
Loss while queued releases the lease. A running kernel drains before cancellation
is acknowledged. A late success is discarded even if it crosses cancel on the
socket. The consumer accepts a crossed cancel for any member of its previous flight.
A two-minute transport deadline retires stuck sockets. The caller owns process
lifetime. A real adapter must recheck the lease inside its publication transaction.

| Rule | Test |
| --- | --- |
| A sibling failure or cancellation cannot shift replies or grants. | `TestFlightCancellationFailureAndOrdering`, `TestFlightRechecksAreBoundToMember`, `TestFlightRejectsOutOfOrderTerminals` |
| Denied and canceled attempts cannot publish. Drain before returning credit. | `TestLeaseLossDrainsBeforeReuse`, `TestPythonLeaseCancellation` |
| Quarantine only the poisoned process. | `TestFatalRetiresOnlyOneConsumer` |
| Truncation, mismatched IDs, oversized or unknown frames retire a slot. | `TestInvalidReplyRetiresSlot` |

The real runner uses the existing pinned model loader with offline cache,
in-memory decode and collection, and the pipeline's four wall-clock phases.
Checked units use attempt-local identities with no predecessor cache sharing.
Only kind 7 may request an authorization check. A real worker started for an
explicitly declared local language accepts only isolated shadow replay.
The paired [Python test](../../../../backend/tests/unit/test_gpufeed_real_adapter_parity.py)
drives `TestRealRunnerBridge` with two Unix socket consumers, the production
scheduler and deterministic model forwards. It compares full results and
failure evidence and retires one injected CUDA fault.
