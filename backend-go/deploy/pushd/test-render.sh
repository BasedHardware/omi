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

grep -qF '{name: PUSHD_MAX_SESSIONS, value: "1000"}' <<<"$shadow"

# Upgrades reusing pre-Service values must preserve the exact dark Deployment.
upgrade="$(render --is-upgrade --set enabled=true --set-string "image.digest=$digest" --set service=null)"
test "$upgrade" = "$shadow"

# Mirror routing and trigger authentication are independent opt-ins.
test -z "$(render --set service.enabled=true --set sharedSecretName=mirror)"
fails "service.enabled: expected a boolean" --set-string service.enabled=false
mirror=(--set enabled=true --set-string "image.digest=$digest" --set service.enabled=true)
service="$(render "${mirror[@]}" --show-only templates/service.yaml)"
grep -Fxq 'kind: Service' <<<"$service"
grep -Fxq '  name: prod-omi-pushd' <<<"$service"
grep -Fxq '  type: ClusterIP' <<<"$service"
grep -A2 -Fx '  selector:' <<<"$service" | grep -Fxq '    app.kubernetes.io/name: pushd'
grep -A2 -Fx '  selector:' <<<"$service" | grep -Fxq '    app.kubernetes.io/instance: prod-omi-pushd'
grep -Fxq '      port: 8080' <<<"$service"
grep -Fxq '      targetPort: http' <<<"$service"
if grep -Eq 'annotations:|[nN]odePort|LoadBalancer|secretKeyRef|PUSHER_SHARED_SECRET' <<<"$(render "${mirror[@]}")"; then
  echo "mirror routing must stay internal and credential-free by default" >&2
  exit 1
fi
authenticated="$(render "${mirror[@]}" --set sharedSecretName=mirror)"
test "$(grep -cF 'secretKeyRef:' <<<"$authenticated")" = 1
grep -A2 -Fx '            - name: PUSHER_SHARED_SECRET' <<<"$authenticated" |
  grep -Fq 'secretKeyRef: {name: "mirror", key: PUSHER_SHARED_SECRET}'

# Live settings: Redis from one Secret, read-only Firestore identity, prod database.
live="$(render --set enabled=true --set-string "image.digest=$digest" --set settings=live \
  --set redisSecret=prod-omi-pushd-redis --set firestoreServiceAccount=omi-pushd@based-hardware.iam.gserviceaccount.com)"
test "$(grep -cE 'secretKeyRef:' <<<"$live")" = 5
# Only the TLS keys are optional: a Secret without them keeps plain TCP.
test "$(grep -cF 'optional: true' <<<"$live")" = 2
grep -qF 'secretKeyRef: {name: "prod-omi-pushd-redis", key: REDIS_DB_TLS, optional: true}' <<<"$live"
grep -qF 'secretKeyRef: {name: "prod-omi-pushd-redis", key: REDIS_DB_TLS_CA_CERT, optional: true}' <<<"$live"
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
fails "512Mi fits 13 sessions" "${serve[@]}"
fails "512Mi fits 13 sessions" "${serve[@]}" --set maxSessions=14
fails "positive integer maxSessions" "${serve[@]}" --set maxSessions=0
fails "positive integer maxSessions" "${serve[@]}" --set maxSessions=1.5
fails "whole Mi or Gi" "${serve[@]}" --set resources.limits.memory=512M
fails "1Gi fits 32 sessions" "${serve[@]}" --set resources.limits.memory=1Gi --set maxSessions=33
render "${serve[@]}" --set resources.limits.memory=1Gi --set maxSessions=32 >/dev/null
serve+=(--set maxSessions=13)
custody="$(render "${serve[@]}" --set firestoreServiceAccount=reader@example.com)"
grep -qF '{name: PUSHD_CUSTODY, value: "live"}' <<<"$custody"
grep -qE 'terminationGracePeriodSeconds: 90$' <<<"$custody"
grep -qE 'terminationGracePeriodSeconds: 65$' <<<"$(render "${serve[@]}" --set shutdownGraceSeconds=0 --set drainTimeoutSeconds=15)"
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
