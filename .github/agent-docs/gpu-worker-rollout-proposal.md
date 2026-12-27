# Proposal for one extra L4 during primary worker replacement

Release owner review only. The current production strategy remains in force.
This proposal covers the primary batch-pipeline worker only. Keep the T4,
shadow, saver and workerd deployments separate.

## Decision

Prefer a pool ceiling of 13 with the HPA ceiling at 12. During a replacement
on 27 December, only seven of eight workers served while the next worker
downloaded its image and loaded the model. The queue age rose for several
minutes. A separate workerd change overlapped part of the interval. The
observation supports preserving capacity during warmup, but does not
establish how much latency the policy would have prevented.

| Pool ceiling | HPA ceiling | Peak serving workers | Additional provisioned time |
| --- | --- | --- | --- |
| 13 | 12 | 12 | Up to one extra L4 node above today's ceiling while replacing a worker |
| 12 | 11 | 11 | Uses the twelfth slot during replacement. Reduces peak serving capacity by one worker (8.3% by count) even outside releases |

The ceilings alone incur no charge. At the [us-central1 on-demand estimate](https://sparecores.com/server/gcp/g2-standard-8)
of $0.8536 per g2-standard-8 hour, an additional node for 30 minutes costs
about $0.43 under either option. Include provisioning, drain and autoscaler
scale-down time in the actual node hours, plus disk and any applicable
contract adjustments. A permanently running extra node would cost about
$20.49 per day. The second option has no incremental cost over twelve
continuously allocated nodes, but still costs extra relative to running eleven.

## Release checks

1. Before rollout, read the live desired and available counts, HPA bounds,
   pending and terminating pods, eligible pool limits across zones, free
   allocatable GPUs, taints, affinity and CPU/memory requests. Require a
   healthy starting fleet and a single writer. Repeat if the HPA target moves.
2. Check regional on-demand NVIDIA_L4_GPUS usage and limit, applicable global
   GPU, CPU and address quotas, and pool autoscaling headroom. One worker
   needs a whole L4. A free schedulable device can satisfy the extra slot.
   Otherwise require headroom for one new node including pending claims.
   Quota cannot guarantee zonal supply. If checks fail or data is stale,
   wait before changing the deployment.
3. Use the exact integer pair below for the primary worker. Require a real
   model-ready probe and a tested readiness interval before retiring an old
   pod. Keep the existing drain path and one GPU request per worker.

```yaml
strategy:
  type: RollingUpdate
  rollingUpdate:
    maxSurge: 1
    maxUnavailable: 0
```

With a stable target N and N healthy old workers, an unscheduled or unready
replacement leaves all N serving. Alert the release owner on scheduling
failure or a ten-minute warmup. Keep the rollout waiting, preserve the
previous capacity and block promotion. A client timeout does not stop the
controller. Reconcile server state before any further action. Never fall
back automatically to deleting pods, reducing replicas or changing strategy.
A stalled mixed rollout needs an explicit owner decision. HPA scale-down,
eviction and node loss can independently reduce availability.

A terminating pod can retain a GPU outside the surge count. Cap the pool
and account for drains before assuming the next slot is free. Test scale-up
and scale-down during a rollout, including the case where a new desired
replica consumes the spare slot. Avoid a second simultaneous pool rollout.

## Implementation and acceptance

A later implementation needs coordinated changes to the [chart](../../backend/charts/batch-pipeline-worker/templates/deployment.yaml),
[production values](../../backend/charts/batch-pipeline-worker/prod_omi_batch-pipeline-worker_values.yaml),
[image](../scripts/worker_image_only.py), [depth](../scripts/worker_depth_only.py)
and [environment](../scripts/worker_env_primary.py) checks. Preserve the
approved pair across image-only writes and inverse operations. Review
[release timeouts and reporting](../workflows/gcp_diarizer.yml) and the
[capacity contract](../failure-classes/FC-roll-releases-capacity-before-replacement-exists.json)
with the release owner before changing any policy.

In isolation, render all variants and reject omitted, percentage or mixed
surge settings for the new mode. Test a full pool with no GPU offered,
denied quota, delayed model load, hung drain, failed startup, HPA movement
and interrupted rollout observation. For a stable target assert no old
worker retires before a replacement is available. Restore capacity and
verify convergence to exactly N ready workers on the intended digest.
Compare ready queue age, pending count, completed chunks per minute, GPU
errors and actual node-minutes with a matched previous rollout. Require a
separate approval for any live trial.
