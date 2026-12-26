# Streaming GPU retirement

Retire the shared streaming Parakeet GPU service after the
fleet-off caller train. `STT_GPU_FLEET_OFF=true` selects Modulate then Soniox
for residual live sessions, Modulate for prerecorded/PTT, and local ONNX for
file VAD. Dedicated batch workers load their own models and keep running.
Preserve hosted VAD, both diarizers, LID, reservations, all audio/PVCs, the
shared Gateway and every dev load balancer. Lead ruling 17ce24 (2026-11-04):
LID stays this pass; VAD and its pools stay untouched while its actual endpoint
dependency remains unproven. Hosted VAD was later retired once that dependency was proven absent; see
[Hosted VAD retirement](#hosted-vad-retirement-2026-11-28).

The teardown is finished. The production Parakeet chart keeps `fleetRetired=true`,
which holds zero replicas and renders no HPA or ingress.

## Recovery and routing

Keep vendors as fallback if batch trips. Restoring the old GPU path requires a
separate lead decision: restore the saved pool autoscaling bounds, apply warm
charts with `fleetRetired=false,maintenanceMode=false`, and restore positive
replicas/HPA settings. Wait for node and model readiness before changing caller
routing. Reacquisition during an L4 stockout has no bounded recovery time.
Restore floors/write permission only after that decision and readiness check.

`utils/batch_pipeline/route_selection.py:decide` handles batch saturation by
choosing the next healthy primary vendor (Modulate). Soniox is vendor failover
through `provider_stt.py:_vendor_words`; paid-once/health/spend gates can hold a
unit durably rather than running a vendor immediately. The `GPU` route means the
dedicated batch worker, whose chart pins `BATCH_PIPELINE_POOL_KIND=dedicated_batch`.
`config/stt_provider_policy.py:provider_is_enabled` denies shared Parakeet for
every serving surface during fleet-off. Direct prerecorded calls redirect to
Modulate. Dedicated LID is a separate dependency, as described above.

Keep `VAD_GATE_MODE=active`: the streaming gate is local Silero ONNX. Turning it
off can increase vendor audio and does not save hosted VAD GPU capacity.

## Hosted VAD retirement (2026-11-28)

David approved scaling `prod-omi-vad` to zero on 2026-11-28. The endpoint-dependency condition of lead
ruling 17ce24 was then proven on ro-prod:

- Every Cloud Run revision with traffic that sets `HOSTED_VAD_API_URL` serves `STT_GPU_FLEET_OFF=true`:
  `backend`, `backend-integration`, `backend-sync` and `backend-sync-backfill`. So do all 29 running
  `prod-omi-backend-listen` pods. `utils/stt/vad.py` skips hosted VAD under fleet-off.
- Over 2026-11-21..28 the `prod-omi-vad` container's GPU duty cycle peaked at 0.0 every day, and its CPU
  averaged about 0.002 cores. The internal load balancer recorded no VAD requests, and the pod logged
  nothing in 72 h. Whatever the secret-backed `HOSTED_LID_API_URL` names, this pod served no work.

`prod_omi_vad_values.yaml` sets `maintenanceMode: true`. The prod models deploy
(`.github/workflows/gcp_models.yml`) renders the Deployment at zero replicas and does not render the HPA, so
Helm deletes it. The Service, HTTPRoute and ingress stay, and `vad-pool-v2` autoscales to zero nodes.

The first apply (2026-11-28 20:12Z, run 46180244244) kept the HPA. About 10 s later the HPA rescaled the
explicit zero to its minimum of 2, so the chart no longer renders the HPA in maintenance.

Rollback: set `maintenanceMode: false` (or apply with `--set maintenanceMode=false`) and run the models
workflow for prod. That re-creates the HPA. A T4 node and the pod are ready in about 5-10 minutes. Flip any caller to
`STT_GPU_FLEET_OFF=false` only after the pod is ready.
