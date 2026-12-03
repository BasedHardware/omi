# Batch worker pump processes as NVIDIA MPS clients (2026-12-01)

- **What changed:** the batch worker pod supervisor (`diarizer/batch_pipeline_runtime.py` `main`) runs
  `diarizer/batch_pipeline_mps.py` `mps_daemon` around `supervise_processes`.
  - Multi-process pods start an MPS control daemon in a private pipe directory, and the children become MPS clients.
  - Single-process pods are unchanged.
  - Contract: [Batch worker MPS clients](../../listen_pusher_pipeline.mdx).
- **Why:** SCA-5987 GPU efficiency. Without MPS the pump processes time-slice the L4 one context at a time.
- **Evidence:** dev L4, prod node shape, public corpus, depth 4. Records are in omi-workspace `data/run-2026-11-30-gpu-efficiency/`.
  - 2 processes: 182.3 → 193.5 audio-h/GPU-h (+6%).
  - 3 processes: 205.5 → 240.5 (+17% over 3 time-sliced, +32% over today).
  - Outputs: 0 of 248 units differ.
  - Fault isolation: a device-side assert in one client left its sibling running.
  - Memory: 4.73 GiB allocated per process on units up to 3600 s.
- **Flags:**
  - `BATCH_PIPELINE_MPS_ENABLED`: default on, kill switch.
  - `BATCH_PIPELINE_MPS_CLIENT_MEMORY_LIMIT`: Optional for two workers. With MPS enabled, three workers fail startup unless the daemon confirms the cap.
- **Rollout:** prod worker rolls are image-only and preserve live env, so the first image roll after merge turns MPS on at the current 2 processes. The merge is held for David's go on SCA-5987; Release owns the roll.
- **Readback over ≥12 saturated hours:**
  - audio-h/GPU-h up about 6%;
  - `event=batch_worker_mps outcome=started` on every pod, with no `outcome=unavailable`;
  - no rise in pod restarts or fatal-CUDA quarantines;
  - DCGM FB peak flat.
- **Rollback:** `BATCH_PIPELINE_MPS_ENABLED=false` on the worker deployment, or revert.
