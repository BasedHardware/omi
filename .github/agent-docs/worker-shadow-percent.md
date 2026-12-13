# SCA-5315 batch-worker shadow-percent change

The writer targets the production GKE context and the `prod-omi-batch-pipeline-worker`
and `prod-omi-batch-pipeline-worker-t4` Deployments in `prod-omi-backend`.
Use the independently reviewed commit. Release owns execution and coordinates it
with GPU deploys, worker depth changes and T4 scaling. Kubernetes requires
Deployment patch permission even for server dry-run.

## Preview and forward

```sh
writer=.github/scripts/worker_shadow_percent_only.py
python3 "$writer" preview > forward-admission.json
```

Admit the receipt for both Deployments at 25. Each dry-run compares the full
server-returned Deployment spec with the live spec after replacing exactly the
literal `BATCH_PIPELINE_SHADOW_PERCENT` value. The receipt records the old and new
template hashes, JSON path and Deployment identity. Keep the admitted receipt and
use a new journal path on durable local storage. After Release admission:

```sh
python3 "$writer" forward --admitted forward-admission.json --journal shadow-percent-journal.json > forward.ndjson
```

The writer previews both Deployments before either write. Each write repeats
the dry-run with a fresh read and tests the UID, resourceVersion, container name
and exact old env entry in the same JSON Patch as the value replacement. A
status-only resourceVersion change can be rebound while UID, generation, complete
template and expected percent still match. A failed CAS stops subsequent writes.

## Inverse and partial forward

Keep the forward journal even if the forward command failed. Run `observe` to
read both live identities and template percentages. The inverse uses the actual
post-forward write responses and compares them with fresh state. In a partial
forward, it selects the confirmed changed Deployment and verifies the other
still matches its pre-forward identity and value. If a write may have been sent
and the response was lost, an unchanged Deployment can be treated as untouched
only when its resourceVersion has advanced past that attempt's equality guard.
An unresolved write or unexpected drift requires API audit and Release
reconciliation before using the writer again.

```sh
python3 "$writer" observe
python3 "$writer" inverse-preview --journal shadow-percent-journal.json > inverse-admission.json
```

Review the selected targets and the server comparisons, then execute after
Release admission:

```sh
python3 "$writer" inverse --admitted inverse-admission.json --journal shadow-percent-journal.json > inverse.ndjson
```

The journal records completed inverse writes. If primary is restored and T4
is left in `inverseInFlight`, keep the same journal and generate a fresh inverse
preview. It selects only T4 while its UID, generation, template hash and
percent 0 still match the recorded post-forward state. Primary must match
its post-inverse identity. The fresh server comparison and conditional PATCH
are required again. An earlier inverse request and its retry cannot both
apply because each tests resourceVersion and percent 0. If a write response
was lost and the live state has already changed, reconcile it with the API
audit before retrying.

## Serving verification

For a successful forward or inverse, wait for both rollouts and post the final
readback for both Deployments. T4 may be scaled to zero. Its template percentage
still needs to match the intended value.

```sh
context=gke_based-hardware_us-central1_prod-omi-gke
for deployment in prod-omi-batch-pipeline-worker prod-omi-batch-pipeline-worker-t4; do
  kubectl --context "$context" -n prod-omi-backend rollout status "deployment/$deployment" --timeout=3000s || exit 1
done
python3 "$writer" observe
```
