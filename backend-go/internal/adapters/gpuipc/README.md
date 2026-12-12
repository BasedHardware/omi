# Local GPU socket adapter

A private Unix socket directory holds one listener. Each process connects once
and takes at most one unit at a time. The owner retains the connection until
it receives a terminal reply or retires that slot. No PCM file is created.

All integers are unsigned network byte order. A frame is a u32 byte count
excluding the count itself, u8 kind, nonzero u64 opaque attempt ID, then body.
The ID is unique within a replay. No user IDs, locations or grants cross the
wire. Bodies by kind follow.

| Kind | Body |
| --- | --- |
| 1 work | u32 simulated fetch delay in ms (zero outside the baseline), then 1 to 28,800,000 little-endian mono PCM16 samples at 16 kHz |
| 2 cancel | empty |
| 3 result | ≤4 MiB JSON object containing busy_ns, wait_ns and a result object. Audio is never JSON. |
| 4 drained cancellation, 5 recoverable failure, 6 fatal CUDA error | empty |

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

The Python `PipelineRunner` accepts a partially bound `PipelineWorker` constructor,
an authenticated handle resolver, the existing per-dispatch callback and CUDA
classifier. Supply pinned model adapters and language/stream context when binding
the constructor. In-memory decode and collection replace storage. Overlap-masked
units are rejected until their context is supported. The CLI exposes simulation
only. The hook is exercised with the real chain and test model providers in
[the Python tests](../../../../backend/tests/unit/test_gpufeed_inference_worker.py).
