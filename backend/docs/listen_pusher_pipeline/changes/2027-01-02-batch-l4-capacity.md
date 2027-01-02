# Batch L4 capacity

SCA-5987 sets the production Parakeet worker to three MPS processes per GPU
and replaces the weekday schedule with a four-worker minimum. Cohere retains
its own pool. The weekly GPU yield includes completed Cohere audio.
See the [capacity runbook](../../runbooks/batch-vendor-routing-capacity.md#gpu-floor)
for rollout order, overflow eligibility and rollback.
