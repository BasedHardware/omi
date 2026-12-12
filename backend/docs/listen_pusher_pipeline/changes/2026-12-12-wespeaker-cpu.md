# CPU-only WeSpeaker qualification

The [interactive embedding service](../speakers.md) can start with only the
pinned v2 model. This opt-in mode preserves WAV validation and FP32 inference.
No deployment values change. Before routing traffic, qualify the CPU pod with
representative clip durations and bursts, verify that no client needs v1 and
compare error rates, latency and embeddings with the current service.
Rollback routes traffic back to the original pods.
