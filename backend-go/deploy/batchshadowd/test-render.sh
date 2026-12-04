#!/usr/bin/env bash
set -euo pipefail

chart="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
digest="sha256:$(printf '%064d' 1)"
render() {
  helm template prod-omi-batchshadow "$chart" --namespace prod-omi-backend \
    -f "$chart/values-prod.yaml" "$@"
}

test -z "$(helm template dev-omi-batchshadow "$chart")"
test -z "$(render)"
migration="$(render --set migration.enabled=true --set-string "image.digest=$digest" \
  --show-only templates/migration.yaml)"
deployment="$(render --set enabled=true --set-string "image.digest=$digest" \
  --set-string 'extraEnv[0].name=ENCRYPTION_SECRET' --set-string 'extraEnv[1].name=SONIOX_API_KEY')"

for manifest in "$migration" "$deployment"; do
  if rg -qi 'ENCRYPTION_SECRET|API_KEY|BUCKET_|LLM_GATEWAY|WORKER_.*_ENABLED|OBJECT_LAKE_KMS_KEY|STUB_URL|prod-omi-workerd-runtime|envFrom:' <<<"$manifest"; then
    echo "render includes a forbidden credential or writer setting" >&2
    exit 1
  fi
  rg -q "gcr.io/based-hardware/workerd@$digest" <<<"$manifest"
  test "$(rg -c 'secretKeyRef:' <<<"$manifest")" = 1
  rg -q 'key: DATABASE_URL' <<<"$manifest"
done

rg -q 'kind: Job' <<<"$migration"
rg -q 'command: \["/batchshadowd", "migrate"\]' <<<"$migration"
rg -q 'name: prod-omi-batchshadow-migrator' <<<"$migration"
rg -q 'kind: Deployment' <<<"$deployment"
rg -q 'kind: PodMonitoring' <<<"$deployment"
rg -q 'replicas: 1' <<<"$deployment"
rg -q 'command: \["/batchshadowd", "serve"\]' <<<"$deployment"
rg -q 'serviceAccountName: prod-omi-batchshadow$' <<<"$deployment"
rg -q 'iam.gke.io/gcp-service-account: "omi-batch-shadow@based-hardware.iam.gserviceaccount.com"' <<<"$deployment"
rg -q 'name: prod-omi-batchshadow-runtime' <<<"$deployment"
rg -q 'secretName: prod-omi-batchshadow-cohort' <<<"$deployment"
rg -q 'BATCH_SHADOW_FIRESTORE_READS_PER_DAY' <<<"$deployment"

if helm template prod-omi-workerd "$chart" --namespace prod-omi-backend \
  -f "$chart/values-prod.yaml" --set enabled=true --set-string "image.digest=$digest" >/dev/null 2>&1; then
  echo "render accepted the serving workerd release name" >&2
  exit 1
fi

echo "batchshadowd chart render checks passed"
