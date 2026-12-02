# Retire `PARAKEET_EXPLICIT_CUDA_GRAPHS`

The shared streaming Parakeet service (`parakeet/gpu_worker.py`) loses the default-off switch that rewrote NeMo's
decoding config so the CUDA graph selection survived timestamp initialization. Both Parakeet charts set it to
`false`, and the production streaming deployment runs zero replicas, so the switch never ran anywhere. The worker
keeps the off behaviour: `PARAKEET_CUDA_GRAPHS` (false in both charts) still selects graphs through the runtime
`disable_cuda_graphs()` call.

The batch GPU worker is not affected. It reads its own `BATCH_PIPELINE_ASR_CUDA_GRAPHS_ENABLED` and pins the
decoding config unconditionally (`diarizer/batch_pipeline_models.py`).

Contract: the paragraph on packing in [`listen_pusher_pipeline.mdx`](../../listen_pusher_pipeline.mdx) no longer
names the switch. Runbook: [`runbooks/parakeet-packing.md`](../../runbooks/parakeet-packing.md#cuda-graphs).
