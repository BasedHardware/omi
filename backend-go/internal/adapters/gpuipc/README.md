# Local GPU socket adapter

A private Unix socket directory holds one listener. Each process connects once
and takes at most one unit at a time. The owner retains the connection until
it receives a terminal reply or retires that slot. No PCM file is created.

All integers are unsigned network byte order. A frame is a u32 byte count
excluding the count itself, u8 kind, nonzero u64 opaque attempt ID, then body.
The ID is unique within a replay. No user IDs, locations, lease tokens or service credentials cross the
wire. Bodies by kind follow.

| Kind | Body |
| --- | --- |
| 1 work | u32 simulated fetch delay in ms (zero outside the baseline), then 1 to 28,800,000 little-endian mono PCM16 samples at 16 kHz |
| 2 cancel | empty |
| 3 result | ≤4 MiB JSON object containing busy_ns, wait_ns and a result object. Audio is never JSON. |
| 4 drained cancellation, 5 recoverable failure, 6 fatal CUDA error | empty |
| 7 checked work | u32 JSON hint length (1–1,024), language and language-receipt hints, then raw PCM16 with the same bounds as kind 1 |
| 8 dispatch recheck, 9 dispatch allowed | empty, bound to the active attempt ID. A refusal sends kind 2 and drains the slot. |

The event loop in this adapter supplies I/O to the [scheduler](../../gpufeed/README.md).
Loss while queued releases the lease. A running kernel drains before cancellation
is acknowledged. A late success is discarded even if it crosses cancel on the
socket. The consumer accepts a crossed cancel only for its previous unit.
A two-minute transport deadline retires stuck sockets. The caller owns process
lifetime. A real adapter must recheck the lease inside its publication transaction.

| Rule | Test |
| --- | --- |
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
