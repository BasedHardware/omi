#!/usr/bin/env bash
# Render checks for the pushd chart: run `bash deploy/pushd/test-render.sh` from backend-go.
set -euo pipefail

chart="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
digest="sha256:$(printf '%064d' 1)"
render() {
  helm template prod-omi-pushd "$chart" --namespace prod-omi-backend -f "$chart/values-prod.yaml" "$@"
}
fails() {
  local want="$1"
  shift
  local out
  if out="$(render "$@" 2>&1)" || [[ "$out" != *"$want"* ]]; then
    echo "expected a render failure containing '$want', got: $out" >&2
    exit 1
  fi
}

# Off by default, in both environments.
test -z "$(helm template dev-omi-pushd "$chart" --namespace dev-omi-backend)"
test -z "$(render)"

# Enabled: zero replicas, shadow mode, fixed settings, no Service and no credential.
shadow="$(render --set enabled=true --set-string "image.digest=$digest")"
grep -qE '^kind: Deployment$' <<<"$shadow"
grep -qE '^kind: PodMonitoring$' <<<"$shadow"
grep -qE '^  replicas: 0$' <<<"$shadow"
grep -qF '{name: PUSHD_MODE, value: "shadow"}' <<<"$shadow"
grep -qF '{name: PUSHD_SETTINGS, value: "fixed"}' <<<"$shadow"
grep -qF '{name: PUSHD_CUSTODY, value: "off"}' <<<"$shadow"
grep -qF '{name: PUSHD_APP_INTEGRATIONS, value: "off"}' <<<"$shadow"
grep -qF "gcr.io/based-hardware/workerd@$digest" <<<"$shadow"
grep -qF 'command: ["/pushd"]' <<<"$shadow"
grep -qF 'command: ["/pushd", "drain"]' <<<"$shadow"
grep -qF 'httpGet: {path: /ready, port: http}' <<<"$shadow"
grep -qF 'httpGet: {path: /health, port: http}' <<<"$shadow"
grep -qF '{port: http, path: /metrics, interval: 15s}' <<<"$shadow"
grep -qE 'terminationGracePeriodSeconds: 60$' <<<"$shadow"
if grep -qE '^kind: (Service|Ingress)$|secretKeyRef|iam[.]gke[.]io|FIRESTORE_|REDIS_|PUSHD_DEV_WEBHOOKS|PUSHD_APP_INTEGRATIONS_URL|PUSHD_APP_INTEGRATIONS_AUDIENCE' <<<"$shadow"; then
  echo "a shadow render must expose no Service and carry no credential or store setting" >&2
  exit 1
fi

# Live settings: Redis from one Secret, read-only Firestore identity, prod database.
live="$(render --set enabled=true --set-string "image.digest=$digest" --set settings=live \
  --set redisSecret=prod-omi-pushd-redis --set firestoreServiceAccount=omi-pushd@based-hardware.iam.gserviceaccount.com)"
test "$(grep -cE 'secretKeyRef:' <<<"$live")" = 3
grep -qF '{name: FIRESTORE_PROJECT, value: "based-hardware"}' <<<"$live"
grep -qF '{name: FIRESTORE_DATABASE_ID, value: "omi-uc1"}' <<<"$live"
grep -qF 'iam.gke.io/gcp-service-account: "omi-pushd@based-hardware.iam.gserviceaccount.com"' <<<"$live"
grep -qF '{name: PUSHD_CUSTODY, value: "off"}' <<<"$live"
if grep -q PUSHD_SHADOW_ <<<"$live"; then
  echo "live settings must not render shadow settings" >&2
  exit 1
fi

# Live custody uses the writer identity even when a settings reader is configured.
runtime=pushd-runtime@based-hardware.iam.gserviceaccount.com
serve=(--set enabled=true --set-string "image.digest=$digest" --set mode=serve --set settings=live
  --set redisSecret=prod-omi-pushd-redis --set custody=live)
custody="$(render "${serve[@]}" --set firestoreServiceAccount=reader@example.com)"
grep -qF '{name: PUSHD_CUSTODY, value: "live"}' <<<"$custody"
grep -qFx '      serviceAccountName: prod-omi-pushd' <<<"$custody"
grep -qFx "    iam.gke.io/gcp-service-account: \"$runtime\"" <<<"$custody"
test "$(grep -cF 'iam.gke.io/gcp-service-account:' <<<"$custody")" = 1
test "$(render "${serve[@]}")" = "$custody"
fails "live custody needs" "${serve[@]}" --set mode=shadow
fails "live custody needs" "${serve[@]}" --set settings=fixed
fails "redisSecret" "${serve[@]}" --set redisSecret=
fails "custodyServiceAccount" "${serve[@]}" --set custodyServiceAccount= --set firestoreServiceAccount=reader@example.com
fails "custody must be off or live" "${serve[@]}" --set custody=other

# The serve memory budget reads the container's memory limit through the downward API.
grep -A2 -Fx '            - name: PUSHD_POD_MEMORY_LIMIT_BYTES' <<<"$shadow" \
  | grep -Fxq '                resourceFieldRef: {containerName: pushd, resource: limits.memory}'
grep -A1 -Fx '            limits:' <<<"$shadow" | grep -Fxq '              memory: 512Mi'

# Termination grace follows the drain settings.
grep -qE 'terminationGracePeriodSeconds: 35$' <<<"$(render --set enabled=true --set-string "image.digest=$digest" \
  --set shutdownGraceSeconds=0 --set drainTimeoutSeconds=15)"

fails "live settings need redisSecret" --set enabled=true --set-string "image.digest=$digest" --set settings=live
fails "mode must be shadow or serve" --set enabled=true --set-string "image.digest=$digest" --set mode=other
fails "appIntegrations.mode must be off or live" --set enabled=true --set-string "image.digest=$digest" --set appIntegrations.mode=on
fails "live app integrations need URL and OIDC audience" --set enabled=true --set-string "image.digest=$digest" --set appIntegrations.mode=live
fails "live app integrations need authorization approval" --set enabled=true --set-string "image.digest=$digest" \
  --set appIntegrations.mode=live --set appIntegrations.url=https://backend-sync.example/internal/pushd/realtime-integrations \
  --set appIntegrations.audience=https://backend-sync.example
fails "image.digest must pin" --set enabled=true
fails "replicas must not be negative" --set enabled=true --set-string "image.digest=$digest" --set replicas=-1
if out="$(helm template dev-omi-pushd "$chart" --namespace dev-omi-backend --set enabled=true \
  --set-string "image.digest=$digest" --set firestoreDatabaseId=omi-uc1 2>&1)" ||
  [[ "$out" != *"allowed only in prod"* ]]; then
  echo "expected a dev production-database rejection, got: $out" >&2
  exit 1
fi
if out="$(helm template prod-omi-pusher "$chart" --namespace prod-omi-backend -f "$chart/values-prod.yaml" \
  --set enabled=true --set-string "image.digest=$digest" 2>&1)" || [[ "$out" != *"release name must identify"* ]]; then
  echo "expected a release-name rejection, got: $out" >&2
  exit 1
fi

echo "pushd chart render checks passed"
