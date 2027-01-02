# 2027-01-02: Cohere 2B post-cutover VRAM, HPA stabilization, and transient state-error grace

- **Why:** First 10 hours at 100% live (`08:18Z–18:00Z Jan 2`, `344 audio-h`, `0` restarts) surfaced three low-risk tuning wins:
  1. Pod `222hm` reached `20,176 MiB` VRAM (`2,386 MiB` free) during the `55 audio-h/h` Asia peak even though vLLM KV cache peaked at only `4.5%` (`<300 MiB` of `~6.6 GiB` reserved).
  2. The 2nd L4 scaled down after 30 minutes (`11:18Z`) between the `10:30Z` and `11:48Z` Asia waves and cold-started back up, causing `111` `backlog` spills to vendor at `12:00Z`.
  3. Transient `500 ms` `CohereState` DB hiccups cached `"error"` for 5 seconds, diverting `151` chunks to vendors without logging the underlying error.
- **Changes:**
  - `backend/diarizer/cohere2_vllm_server.py`: lower `--gpu-memory-utilization` from `0.48` to `0.36` (reclaims `~2.7 GiB` unused KV cache while retaining `~3.8 GiB`, `>12x` peak).
  - `backend/charts/batch-pipeline-worker/values.yaml` & `templates/cohere-worker.yaml`: set `PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True` on `cohere-worker` and raise `cohereWorker.scaleDownStabilizationSeconds` from `1800` to `3600`.
  - `backend-go/cmd/workerd/cohere_lane.go`: raise `cohereReadLimit` (`500ms` -> `1s`), log `CohereState` errors, and keep an `"open"` cache for up to `15s` (`cohereErrorGrace`) across single transient DB hiccups while still backing off probes by `5s` (already-closed states surface `"error"` immediately).
- **Owning contracts & runbooks:**
  - [Cohere GPU lane runbook](../../runbooks/batch-vendor-routing-capacity.md#cohere-gpu-lane)
  - [workerd Cohere lane contract](../../../../backend-go/cmd/workerd/README.md#cohere-gpu-lane)
- **Verification:** `backend/tests/unit/test_batch_cohere_lane.py`, `backend/tests/unit/test_cohere2_vllm.py`, and `backend-go/cmd/workerd` `TestCohere*` (including `TestCohereStateErrorGraceAndRecovery`).
- **Refs:** `SCA-11819`, `SCA-11838`.
