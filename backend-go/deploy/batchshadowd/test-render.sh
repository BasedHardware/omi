#!/usr/bin/env bash
set -euo pipefail

chart="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
digest="sha256:$(printf '%064d' 1)"
render() {
  helm template prod-omi-batchshadow "$chart" --namespace prod-omi-backend \
    -f "$chart/values-prod.yaml" "$@"
}

disabled_dev="$(helm template dev-omi-batchshadow "$chart")"
disabled_prod="$(render)"
test -z "$disabled_dev"
test -z "$disabled_prod"
migration="$(render --set migration.enabled=true --set-string "image.digest=$digest" \
  --show-only templates/migration.yaml)"
migration_identity="$(render --set migration.enabled=true --set-string "image.digest=$digest" \
  --show-only templates/migration-serviceaccount.yaml)"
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

rg -q '^kind: ServiceAccount$' <<<"$migration_identity"
rg -q '^  name: prod-omi-batchshadow-migrate$' <<<"$migration_identity"
rg -q '^automountServiceAccountToken: false$' <<<"$migration_identity"
if rg -qi 'iam[.]gke[.]io|kind: (Role|ClusterRole)' <<<"$migration_identity"; then
  echo "migration identity must have no GCP binding or RBAC grants" >&2
  exit 1
fi
rg -q 'serviceAccountName: prod-omi-batchshadow-migrate$' <<<"$migration"
rg -q 'automountServiceAccountToken: false$' <<<"$migration"
other_digest="sha256:$(printf 'a%063d' 2)"
other_migration="$(render --set migration.enabled=true --set-string "image.digest=$other_digest" \
  --show-only templates/migration.yaml)"
migration_name="$(sed -n 's/^  name: //p' <<<"$migration")"
other_migration_name="$(sed -n 's/^  name: //p' <<<"$other_migration")"
test -n "$migration_name"
test -n "$other_migration_name"
test "$migration_name" != "$other_migration_name"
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
rg -q 'name: BATCH_SHADOW_POLL_SECONDS, value: "600"' <<<"$deployment"
rg -q 'name: BATCH_SHADOW_FIRESTORE_READS_PER_HOUR, value: "2000"' <<<"$deployment"
rg -q 'name: BATCH_SHADOW_FIRESTORE_READS_PER_DAY, value: "36000"' <<<"$deployment"

if rejected="$(helm template prod-omi-workerd "$chart" --namespace prod-omi-backend \
  -f "$chart/values-prod.yaml" --set enabled=true --set-string "image.digest=$digest" 2>&1)" ||
  [[ "$rejected" != *"release name must identify"* ]]; then
  echo "expected release-name rejection, got: $rejected" >&2
  exit 1
fi

echo "batchshadowd chart render checks passed"
