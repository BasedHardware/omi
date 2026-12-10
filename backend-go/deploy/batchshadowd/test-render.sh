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
  if grep -qiE 'ENCRYPTION_SECRET|API_KEY|BUCKET_|LLM_GATEWAY|WORKER_.*_ENABLED|OBJECT_LAKE_KMS_KEY|STUB_URL|prod-omi-workerd-runtime|envFrom:' <<<"$manifest"; then
    echo "render includes a forbidden credential or writer setting" >&2
    exit 1
  fi
  grep -qE "gcr.io/based-hardware/workerd@$digest" <<<"$manifest"
  test "$(grep -cE 'secretKeyRef:' <<<"$manifest")" = 1
  grep -qE 'key: DATABASE_URL' <<<"$manifest"
done

grep -qE '^kind: ServiceAccount$' <<<"$migration_identity"
grep -qE '^  name: prod-omi-batchshadow-migrate$' <<<"$migration_identity"
grep -qE '^automountServiceAccountToken: false$' <<<"$migration_identity"
if grep -qiE 'iam[.]gke[.]io|kind: (Role|ClusterRole)' <<<"$migration_identity"; then
  echo "migration identity must have no GCP binding or RBAC grants" >&2
  exit 1
fi
grep -qE 'serviceAccountName: prod-omi-batchshadow-migrate$' <<<"$migration"
grep -qE 'automountServiceAccountToken: false$' <<<"$migration"
other_digest="sha256:$(printf 'a%063d' 2)"
other_migration="$(render --set migration.enabled=true --set-string "image.digest=$other_digest" \
  --show-only templates/migration.yaml)"
migration_name="$(sed -n 's/^  name: //p' <<<"$migration")"
other_migration_name="$(sed -n 's/^  name: //p' <<<"$other_migration")"
test -n "$migration_name"
test -n "$other_migration_name"
test "$migration_name" != "$other_migration_name"
grep -qE 'kind: Job' <<<"$migration"
grep -qE 'command: \["/batchshadowd", "migrate"\]' <<<"$migration"
grep -qE 'name: prod-omi-batchshadow-migrator' <<<"$migration"
grep -qE 'kind: Deployment' <<<"$deployment"
grep -qE 'kind: PodMonitoring' <<<"$deployment"
grep -qE 'replicas: 1' <<<"$deployment"
grep -qE 'command: \["/batchshadowd", "serve"\]' <<<"$deployment"
grep -qE 'serviceAccountName: prod-omi-batchshadow$' <<<"$deployment"
grep -qE 'iam.gke.io/gcp-service-account: "omi-batch-shadow@based-hardware.iam.gserviceaccount.com"' <<<"$deployment"
grep -qE 'name: prod-omi-batchshadow-runtime' <<<"$deployment"
grep -qE 'secretName: prod-omi-batchshadow-cohort' <<<"$deployment"
grep -qE 'name: BATCH_SHADOW_POLL_SECONDS, value: "600"' <<<"$deployment"
grep -qE 'name: BATCH_SHADOW_FIRESTORE_READS_PER_HOUR, value: "2000"' <<<"$deployment"
grep -qE 'name: BATCH_SHADOW_FIRESTORE_READS_PER_DAY, value: "36000"' <<<"$deployment"
# SCA-6184: prod values read omi-uc1; an emptied value (rollback) renders no database override.
grep -qF '{name: FIRESTORE_DATABASE_ID, value: "omi-uc1"}' <<<"$deployment"
if render --set enabled=true --set-string "image.digest=$digest" --set-string firestoreDatabaseId= | grep -q FIRESTORE_DATABASE_ID; then
  echo 'an emptied firestoreDatabaseId rendered FIRESTORE_DATABASE_ID' >&2
  exit 1
fi

if rejected="$(helm template prod-omi-workerd "$chart" --namespace prod-omi-backend \
  -f "$chart/values-prod.yaml" --set enabled=true --set-string "image.digest=$digest" 2>&1)" ||
  [[ "$rejected" != *"release name must identify"* ]]; then
  echo "expected release-name rejection, got: $rejected" >&2
  exit 1
fi

echo "batchshadowd chart render checks passed"
