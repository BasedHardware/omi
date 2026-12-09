# Batch diarizer: Spot T4 burst, warm on-demand fallback

Owner: rollout lead. This is an apply packet, **not an applied change**. The
author used `ro-prod` for infrastructure, aggregate metrics, catalog and billing
reads. Node-pool creation and the Helm upgrades require the lead's approved
fleet-change window and GKE write identity. Do not change `batch-pipeline-pool`,
its Spot sibling, Parakeet, embedding, IAM, or cohort admission.

## Measured baseline (2026-10-27 04:35–04:42 UTC)

`prod-omi-gke` is regional in `us-central1`. `diarizer-batch-pool` is
`n1-standard-8`, 30 GiB, one T4, 100 GiB `pd-balanced`, `COS_CONTAINERD`,
`GKE_METADATA`, autorepair/autoupgrade, a/b/c/f locations and `ANY` allocation.
Autoscaler bounds are **total min 1 / max 18**, not per-zone. Three Ready batch
replicas each request 2 CPU / 6 GiB / one GPU; HPA bounds are 1–18. A fourth
registered node with no allocatable GPU disappeared during inspection. This is
not a reason to change the already-approved node shape or throughput target.

The preceding 24-hour GPU duty-cycle query returned 146 hourly observations
across 75 churned pod series: sample-weighted mean 7.43%, largest hourly mean
32.5%. These are utilization samples, not concurrency or spare-throughput proof.
CPU allocatable-utilization averaged 5.92% across 133 hourly node observations;
the instantaneous node CPU sample was 2–4%. T4 is offered in a/b/c/f and regional
preemptible-T4 quota was 16, usage 0. **Neither quota nor an accelerator listing
proves Spot stock.** Only a Ready Spot node and warmed served image do that.

Three settled billing-export days attributed by node resource name or
`goog-k8s-node-pool-name=diarizer-batch-pool`:

| UTC day | Gross USD | Credits USD | Net USD | T4 hours |
| --- | ---: | ---: | ---: | ---: |
| 2026-10-23 | 72.63 | -1.45 | 71.18 | 101.59 |
| 2026-10-24 | 60.11 | -1.72 | 58.39 | 83.83 |
| 2026-10-25 | 44.60 | -1.26 | 43.34 | 62.21 |

This averages 3.44 T4 nodes and $57.64/day net (about $1,753/month at 730 hours).
It is a declining, variable baseline. Resource-attributed credits do not prove
that a project-wide commitment payment can be avoided.

Cloud Billing Catalog API, Compute Engine `6F81-5844-456A`, USD, `us-central1`:

| Component | On-demand hourly USD | Spot hourly USD | SKU (on-demand / Spot) |
| --- | ---: | ---: | --- |
| T4 | 0.35 | 0.2085 | `88B8-C3ED-03F0` / `1A25-07A3-AB6D` |
| N1 CPU, per vCPU | 0.031611 | 0.01544 | `2E27-4F75-95CD` / `D498-1ECA-87C1` |
| N1 RAM, per GiB | 0.004237 | 0.002069 | `6C71-E844-38BC` / `5451-0A15-0123` |

The node is $0.729998/h on-demand vs $0.39409/h Spot, plus the same $10/month
disk. One displaced node saves **$245/month list-equivalent**; 3 nodes →
1 on-demand + 2 Spot is about **$490/month**, not an assured $800. At the
three-day average and unchanged total node-hours, retaining one on-demand node
projects about $598/month list-equivalent. Billing rates/credits differ; confirm
net savings after apply. No vendor changes occur, so STT/LLM/API spend is unchanged.
Raw receipts and query: workspace `data/run-2026-10-27-spotdiar/`.

## Scheduling and availability contract

1. Keep `diarizer-batch-pool` on-demand, total min 1 / max 18. Do not replace it
   in place or shrink its fallback ceiling during this rollout.
2. Add `diarizer-batch-pool-spot`, same T4/node shape, zones, service/env labels,
   GPU and batch taints; total min 0 / max 16, `ANY`. This cap fits the observed
   Spot T4 quota. No autoscaler or priority changes to other pools.
3. The **same Helm release** renders `prod-omi-diarizer-batch-fallback`, fixed
   one replica and pinned to the on-demand pool with `gke-provisioning=standard`.
   Its complete runtime spec is derived from the primary Deployment; only its
   name, instance selector, replicas and placement differ. Normal batch workflow
   upgrades therefore roll both Deployments to the same digest automatically.
   It reuses the primary ServiceAccount and has no separate release, HPA,
   Service, Ingress, BackendConfig or HTTPRoute to drift or collide.
   The renderer rejects a primary maximum plus the fixed warm replica above
   `warmFallback.maxTotalReplicas=18`; remove the drained warm Deployment before
   restoring a primary maximum of18.
4. Upgrade `prod-omi-diarizer-batch`: min 1 / max 17, prefer existing Spot nodes
   but allow on-demand spillover. Both Services select the batch-specific route
   label shared by the two Deployments. Embedding and dev lack that label. The
   shared Gateway path remains `/diarizer-batch`, timeout 900s, and balances over
   individual Ready endpoints from both Deployments (no fixed per-group weight).
5. Include the fallback instance in the existing Prometheus scrape job. Its
   queue is observable, while HPA continues to select only its own burst pods.

The warm replica preserves a serving endpoint through **Spot-only loss**; it
does not preserve requests already executing on a preempted GPU or guarantee
full throughput during a stockout. GKE gives Spot Pods at most 15s to terminate;
the batch timeout is 900s. Retry/custody behavior must be qualified before
apply. Do not claim a PDB or PriorityClass can prevent provider preemption.

The warm-Deployment design raises the minimum from one GPU pod to two. At sustained
one-pod demand this costs an extra Spot node (~$298/month list + disk), so the
lead must compare **total** before/after node-hours. Do not book savings just
because Spot nodes exist. Preferred affinity does not drive autoscaler decisions
or migrate existing pods; GKE normally expands the cheaper eligible pool, but
stockouts and already-running on-demand pods can prevent the expected saving.
Use normal safe scale-down, never force an eviction to manufacture savings.
The 18-replica bound is steady state; default rolling updates can request extra
surge GPUs temporarily. Include old, new, warm and Pending capacity in the cost
window; a pool cap is not a promise of capacity or instantaneous rollout.

## Lead apply sequence

Re-fetch main, confirm the reviewed PR SHA is included, and capture current
Helm revisions, digest, replicas/HPA, Ready endpoints, node bounds and billing
baseline. Preserve all live tuning overrides in private local values files;
do not print workload YAML/env or check those files into Git. Use the exact
served digest, never a tag or a newer application build for this infra change.
This repository manages these pools with gcloud/runbooks, not Terraform.

After the lead approves the fleet window, refresh quota, node identity/scopes,
zones and GKE version; compare to the baseline. With that GKE-write identity:

```bash
SPOTDIAR_PROJECT=based-hardware
SPOTDIAR_CLUSTER=prod-omi-gke
SPOTDIAR_REGION=us-central1
SPOTDIAR_CONTEXT=gke_based-hardware_us-central1_prod-omi-gke
SPOTDIAR_NAMESPACE=prod-omi-backend
SPOTDIAR_NODE_SA=$(gcloud container node-pools describe diarizer-batch-pool \
  --project="$SPOTDIAR_PROJECT" --cluster="$SPOTDIAR_CLUSTER" \
  --region="$SPOTDIAR_REGION" --format='value(config.serviceAccount)')
test -n "$SPOTDIAR_NODE_SA"
gcloud container node-pools create diarizer-batch-pool-spot \
  --project="$SPOTDIAR_PROJECT" --cluster="$SPOTDIAR_CLUSTER" \
  --region="$SPOTDIAR_REGION" \
  --node-locations=us-central1-a,us-central1-b,us-central1-c,us-central1-f \
  --spot --location-policy=ANY --enable-autoscaling \
  --num-nodes=0 --total-min-nodes=0 --total-max-nodes=16 \
  --machine-type=n1-standard-8 \
  --accelerator=type=nvidia-tesla-t4,count=1,gpu-driver-version=default \
  --image-type=COS_CONTAINERD --disk-type=pd-balanced --disk-size=100 \
  --service-account="$SPOTDIAR_NODE_SA" --scopes=cloud-platform,userinfo-email \
  --workload-metadata=GKE_METADATA --enable-autorepair --enable-autoupgrade \
  --node-labels=service=diarizer-batch,env=prod \
  --node-taints=nvidia.com/gpu=present:NoSchedule,omi.ai/diarizer-batch=true:NoSchedule
```

Pool status RUNNING at size zero is not capacity acceptance. Before changing the
serving release, qualify at least one real Ready Spot T4 with the exact image and
public synthetic PCM using an isolated, bounded probe. Confirm driver/GPU
allocatable, scheduling, model warmup and successful diarization; remove only
that probe after recording receipts. A failed stock or image probe stops here.
Prove Spot-loss retries and the shared-endpoint behavior in a non-serving
qualification release first; this author has no authority to run that experiment.

If a warm fallback is already serving through the Services and Gateway NEG,
skip bootstrap and shared-selector setup; send that release directly through the
staged deploy helper below. Bootstrap is only for a release without a serving
fallback. It creates the warm Deployment inside the existing release while
keeping the primary-only selectors and on-demand primary placement. After both
Deployments are Ready and the fallback passes direct synthetic checks, explicitly
join both endpoint sets before staged retirement:

```bash
set -euo pipefail
: "${SPOTDIAR_CONTEXT:?required GKE context}"
: "${SPOTDIAR_NAMESPACE:?required production namespace}"
: "${SPOTDIAR_IMAGE_DIGEST:?exact currently served sha256 digest}"
test "$(kubectl config current-context)" = "$SPOTDIAR_CONTEXT"
test "$(gcloud config get project)" = "based-hardware"
helm --kube-context "$SPOTDIAR_CONTEXT" -n "$SPOTDIAR_NAMESPACE" \
  upgrade prod-omi-diarizer-batch backend/charts/diarizer \
  -f backend/charts/diarizer/prod_omi_diarizer_values.yaml \
  -f backend/charts/diarizer/prod_omi_diarizer_batch_values.yaml \
  -f backend/charts/diarizer/prod_omi_diarizer_batch_bootstrap_values.yaml \
  --set-string image.digest="$SPOTDIAR_IMAGE_DIGEST" --atomic --wait --timeout 15m
kubectl --context "$SPOTDIAR_CONTEXT" -n "$SPOTDIAR_NAMESPACE" \
  rollout status deployment/prod-omi-diarizer-batch-fallback --timeout=900s
# Verify both Deployments are Ready on-demand and synthetic /health and audio
# pass directly on the warm replica. Bootstrap Services still select primary only.
helm --kube-context "$SPOTDIAR_CONTEXT" -n "$SPOTDIAR_NAMESPACE" \
  upgrade prod-omi-diarizer-batch backend/charts/diarizer --reuse-values \
  -f backend/charts/diarizer/prod_omi_diarizer_batch_shared_values.yaml \
  --atomic --wait --timeout 15m
for service in prod-omi-diarizer-batch prod-omi-diarizer-batch-gw; do
  kubectl --context "$SPOTDIAR_CONTEXT" -n "$SPOTDIAR_NAMESPACE" \
    get endpointslices -l "kubernetes.io/service-name=$service" -o json |
    jq -e '[.items[].endpoints[]? | select(.conditions.ready == true) | .targetRef.name | select(type == "string")] | any(startswith("prod-omi-diarizer-batch-fallback-"))'
done
# The external metric must be live before the helper changes the HPA or routing.
kubectl --context "$SPOTDIAR_CONTEXT" get --raw \
  "/apis/external.metrics.k8s.io/v1beta1/namespaces/$SPOTDIAR_NAMESPACE/omi_diarization_v2_queue_depth_max" \
  --request-timeout=30s | jq -e '.items | length > 0'
python3 .github/scripts/deploy_diarizer_batch.py \
  --release prod-omi-diarizer-batch --namespace "$SPOTDIAR_NAMESPACE" \
  --chart ./backend/charts/diarizer \
  --base-values ./backend/charts/diarizer/prod_omi_diarizer_values.yaml \
  --steady-values ./backend/charts/diarizer/prod_omi_diarizer_batch_values.yaml \
  --steady-values ./backend/charts/diarizer/prod_omi_diarizer_batch_spot_steady_values.yaml \
  --drain-values ./backend/charts/diarizer/prod_omi_diarizer_batch_spot_drain_values.yaml \
  --hpa-values ./backend/charts/diarizer/prod_omi_diarizer_batch_spot_hpa_values.yaml \
  --shared-values ./backend/charts/diarizer/prod_omi_diarizer_batch_shared_values.yaml \
  --image-digest "$SPOTDIAR_IMAGE_DIGEST"
```

The helper qualifies the max-ready-pod external metric in HPA
`status.currentMetrics` with `ScalingActive=True` while the fallback is still
routed, preserves its live pod template during the
route-only detach, and restores shared selectors if drain checks fail. It checks
the effective regional Gateway timeout, NEG membership, per-pod queues and the
full 900-second timer before applying the Spot steady overlay. Verify the
fallback is retired, the primary is Ready on the intended pool, the HPA is
ScalingActive on `omi_diarization_v2_queue_depth_max`, and both Services select
only the primary before proceeding. Put any captured tuning overrides in
reviewed values files and deploy them through the standard workflow; do not add
ad hoc Helm flags.
Apply the monitoring scrape and adapter delta through the lead's existing
monitoring Helm releases before running this helper (see [batch installation](../../scripts/diarization_eval/batch_install.md));
preserve unrelated monitoring values and chart versions.

Before the staged deployment, require: warm on-demand Ready replica; primary and
fallback Pod IPs both in the regular and Gateway Service's Ready EndpointSlices
and the zonal NEG; accepted/resolved HTTPRoute and healthy backend; fresh queue
samples for both instances; nonempty external HPA metric; synthetic success via
the actual GKE and Cloud Run Gateway route. Afterward, verify the fallback is
absent, the primary HPA floor is one and ScalingActive, and synthetic success
continues through the actual route. Record the primary image ID and actual Spot
node count.
Run the existing per-pod/route synthetic contract, then watch queue age/depth,
diarization error/timeout rate, endpoint readiness and total node-hours for a
full hour. Stop on lost primary readiness, unavailable endpoints, failed HPA
metrics, request failures or a rising queue. Do not resize other GPU pools to
pass this gate; Spot is preferred and the primary may use on-demand capacity when
Spot stock is unavailable.
Record billable net costs after export settles before claiming savings.

## Rollback (lead-owned; no node or data deletion)

Restore an on-demand primary and keep the fallback routed until the shared drain
helper confirms queue and Gateway completion. Do not use the bootstrap overlay
for retirement; its primary-only selectors detach the fallback before the drain.

```bash
set -euo pipefail
: "${SPOTDIAR_CONTEXT:?required GKE context}"
: "${SPOTDIAR_NAMESPACE:?required production namespace}"
: "${SPOTDIAR_IMAGE_DIGEST:?exact currently served sha256 digest}"
test "$(kubectl config current-context)" = "$SPOTDIAR_CONTEXT"
test "$(gcloud config get project)" = "based-hardware"
rollback_values=(
  -f backend/charts/diarizer/prod_omi_diarizer_batch_rollback_prepare_values.yaml
)
fallback_replicas="$(kubectl --context "$SPOTDIAR_CONTEXT" -n "$SPOTDIAR_NAMESPACE" \
  get deployment/prod-omi-diarizer-batch-fallback --ignore-not-found \
  -o jsonpath='{.spec.replicas}')"
if [[ -z "$fallback_replicas" || "$fallback_replicas" == "0" ]]; then
  # Pin a missing or scaled-to-zero fallback only while creating its pod.
  rollback_values+=(
    -f backend/charts/diarizer/prod_omi_diarizer_batch_rollback_fallback_create_values.yaml
  )
fi
helm --kube-context "$SPOTDIAR_CONTEXT" -n "$SPOTDIAR_NAMESPACE" \
  upgrade prod-omi-diarizer-batch backend/charts/diarizer --reuse-values \
  "${rollback_values[@]}" --atomic --wait --timeout 15m
kubectl --context "$SPOTDIAR_CONTEXT" -n "$SPOTDIAR_NAMESPACE" \
  rollout status deployment/prod-omi-diarizer-batch --timeout=900s
kubectl --context "$SPOTDIAR_CONTEXT" -n "$SPOTDIAR_NAMESPACE" \
  rollout status deployment/prod-omi-diarizer-batch-fallback --timeout=900s
for service in prod-omi-diarizer-batch prod-omi-diarizer-batch-gw; do
  kubectl --context "$SPOTDIAR_CONTEXT" -n "$SPOTDIAR_NAMESPACE" \
    get endpointslices -l "kubernetes.io/service-name=$service" -o json |
    jq -e '[.items[].endpoints[]? | select(.conditions.ready == true) | .targetRef.name | select(type == "string")] | any(startswith("prod-omi-diarizer-batch-fallback-"))'
done
python3 .github/scripts/deploy_diarizer_batch.py \
  --release prod-omi-diarizer-batch --namespace "$SPOTDIAR_NAMESPACE" \
  --chart ./backend/charts/diarizer \
  --base-values ./backend/charts/diarizer/prod_omi_diarizer_values.yaml \
  --steady-values ./backend/charts/diarizer/prod_omi_diarizer_batch_values.yaml \
  --steady-values ./backend/charts/diarizer/prod_omi_diarizer_batch_rollback_steady_values.yaml \
  --drain-values ./backend/charts/diarizer/prod_omi_diarizer_batch_spot_drain_values.yaml \
  --hpa-values ./backend/charts/diarizer/prod_omi_diarizer_batch_spot_hpa_values.yaml \
  --shared-values ./backend/charts/diarizer/prod_omi_diarizer_batch_shared_values.yaml \
  --image-digest "$SPOTDIAR_IMAGE_DIGEST"
```

The prepare overlay keeps primary HPA max 17 with the one-replica floor and
retains the live fallback's pool selector while routing it through both Services.
The separate creation overlay pins a newly created fallback to the current
on-demand pool. The 17+1 transition fits the cap of 18.
The helper rechecks NEG membership throughout the 900-second drain and resets
the timer on reattachment. Its final rollback overlay pins the primary to the
on-demand pool, restores max 18 only after the fallback is removed, and keeps
the same release and served digest.

Keep the empty Spot pool at min0; primary placement now excludes it. Do not
blindly roll back to the original Helm revision: its unpinned primary could
scale onto Spot again. No pool, release or customer data deletion is needed.
Revert the fallback scrape inclusion in the next monitoring roll if desired.
Verify replicas, placement, served digest, Gateway health, queue recovery and
costs. No Cloud Run/backend/listen/pusher deploy is part of this change.

References: [GKE Spot behavior](https://docs.cloud.google.com/kubernetes-engine/docs/concepts/spot-vms),
[autoscaler choice](https://docs.cloud.google.com/kubernetes-engine/docs/concepts/cluster-autoscaler),
[Spot pricing](https://cloud.google.com/spot-vms/pricing),
[Billing Catalog API](https://cloud.google.com/billing/v1/how-tos/catalog-api).
