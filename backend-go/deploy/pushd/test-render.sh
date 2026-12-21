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
grep -qFx '      serviceAccountName: prod-omi-pushd' <<<"$shadow"
test "$(grep -c '^kind: ServiceAccount$' <<<"$shadow")" = 1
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

# Live settings (prod): Memorystore TLS via literal host and Python's Redis secret, read-only Firestore identity, prod database.
live="$(render --set enabled=true --set-string "image.digest=$digest" --set settings=live \
  --set redisSecret=prod-omi-backend-secrets --set firestoreServiceAccount=omi-pushd@based-hardware.iam.gserviceaccount.com)"
test "$(grep -cE 'secretKeyRef:' <<<"$live")" = 2
grep -qF '{name: REDIS_DB_HOST, value: "172.25.30.4"}' <<<"$live"
if grep -qF 'key: REDIS_DB_HOST' <<<"$live"; then
  echo "prod live settings must use literal REDIS_DB_HOST, not configMapKeyRef" >&2
  exit 1
fi
grep -qF '{name: REDIS_DB_PORT, value: "6378"}' <<<"$live"
grep -qF 'secretKeyRef: {name: "prod-omi-backend-secrets", key: "REDIS_MEMORYSTORE_AUTH"}' <<<"$live"
grep -qF '{name: REDIS_DB_TLS, value: "true"}' <<<"$live"
grep -qF 'secretKeyRef: {name: "prod-omi-backend-secrets", key: "REDIS_MEMORYSTORE_CA_CERT"}' <<<"$live"

# Default (dev) live settings stay plain TCP on 13151 with no TLS vars.
dev_live="$(helm template dev-omi-pushd "$chart" --namespace dev-omi-backend --set enabled=true \
  --set-string "image.digest=$digest" --set settings=live \
  --set redisSecret=dev-omi-backend-secrets --set firestoreServiceAccount=omi-pushd@based-hardware-dev.iam.gserviceaccount.com)"
test "$(grep -cE 'secretKeyRef:' <<<"$dev_live")" = 1
grep -qF 'configMapKeyRef: {name: "dev-omi-backend-config", key: REDIS_DB_HOST}' <<<"$dev_live"
grep -qF '{name: REDIS_DB_PORT, value: "13151"}' <<<"$dev_live"
grep -qF 'secretKeyRef: {name: "dev-omi-backend-secrets", key: "REDIS_DB_PASSWORD"}' <<<"$dev_live"
if grep -qE 'REDIS_DB_TLS|REDIS_DB_TLS_CA_CERT' <<<"$dev_live"; then
  echo "default live settings must not render TLS vars" >&2
  exit 1
fi

# Redis wiring fails closed on malformed host, port, TLS flag, or Secret keys.
fails "redisHost must be a string" --set enabled=true --set-string "image.digest=$digest" --set redisHost=true
fails "redisHost must be a valid host or IP literal" --set enabled=true --set-string "image.digest=$digest" --set-string 'redisHost=bad host'
fails "redisTLS must be true or false" --set enabled=true --set-string "image.digest=$digest" --set-string redisTLS=true
fails "redisPort must be a TCP port" --set enabled=true --set-string "image.digest=$digest" --set redisPort=0
fails "redisPort must be a TCP port" --set enabled=true --set-string "image.digest=$digest" --set redisPort=65536
fails "redisPort must be a TCP port" --set enabled=true --set-string "image.digest=$digest" --set-string redisPort=abc
fails "redisCACertKey requires redisTLS" --set enabled=true --set-string "image.digest=$digest" --set redisTLS=false
fails "redisPasswordKey must be a valid Secret key" --set enabled=true --set-string "image.digest=$digest" --set redisPasswordKey=
fails "redisPasswordKey must be a valid Secret key" --set enabled=true --set-string "image.digest=$digest" --set redisPasswordKey=..
fails "redisPasswordKey must be a valid Secret key" --set enabled=true --set-string "image.digest=$digest" --set redisPasswordKey=..bad
fails "redisPasswordKey must be a valid Secret key" --set enabled=true --set-string "image.digest=$digest" --set-string "redisPasswordKey=$(printf 'a%.0s' {1..254})"
fails "redisCACertKey must be a valid Secret key" --set enabled=true --set-string "image.digest=$digest" --set redisCACertKey=..
fails "redisCACertKey must be a valid Secret key" --set enabled=true --set-string "image.digest=$digest" --set redisCACertKey=..bad
fails "redisCACertKey must be a valid Secret key" --set enabled=true --set-string "image.digest=$digest" --set-string "redisCACertKey=$(printf 'a%.0s' {1..254})"
fails "redisCACertKey must be a string" --set enabled=true --set-string "image.digest=$digest" --set redisCACertKey=true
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
  --set redisSecret=prod-omi-backend-secrets --set custody=live --set privateCloudBucket=omi-private-cloud-sync
  --set encryptionSecret=prod-omi-backend-secrets --set-string 'recordProducerProofCoverage=pusher\,pushd')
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
fails "privateCloudBucket and encryptionSecret" "${serve[@]}" --set privateCloudBucket=
fails "privateCloudBucket and encryptionSecret" "${serve[@]}" --set encryptionSecret=
fails "recordProducerProofCoverage=pusher,pushd" "${serve[@]}" --set-string recordProducerProofCoverage=pusher
fails "recordProducerProofCoverage must be" "${serve[@]}" --set-string recordProducerProofCoverage=pushd
grep -qF '{name: RECORD_PRODUCER_PROOF_COVERAGE, value: "pusher,pushd"}' <<<"$custody"
grep -qF '{name: OMI_ENV_STAGE, value: "prod"}' <<<"$custody"
grep -qF '{name: BUCKET_PRIVATE_CLOUD_SYNC, value: "omi-private-cloud-sync"}' <<<"$custody"
grep -qF 'secretKeyRef: {name: "prod-omi-backend-secrets", key: ENCRYPTION_SECRET}' <<<"$custody"
grep -qF '{name: AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED, value: "false"}' <<<"$custody"
for key in RECORD_TOKEN_LEASE_MODE RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT RECORD_TOKEN_LEASE_SECONDS RECORD_TOKEN_LEASE_DEPLOYED_AT; do
  grep -qF "configMapKeyRef: {name: \"prod-omi-backend-config\", key: $key}" <<<"$custody"
done
fails "regionalRawLive: expected a boolean" "${serve[@]}" --set-string regionalRawLive=true
grep -qF '{name: PUSHD_DEV_WEBHOOKS, value: "shadow"}' <<<"$custody"
grep -qF '{name: PUSHD_FCM, value: "shadow"}' <<<"$custody"
grep -qF '{name: PUSHD_SPEAKER_LEARNING, value: "shadow"}' <<<"$custody"
if grep -qE 'RECORD_PRODUCER_PROOF_COVERAGE|RECORD_TOKEN_LEASE|AUDIO_CANONICAL|ENCRYPTION_SECRET|BUCKET_PRIVATE_CLOUD_SYNC|OMI_ENV_STAGE|PUSHD_FCM|PUSHD_SPEAKER_LEARNING' <<<"$shadow$live"; then
  echo "custody and serve adapter settings render only for live custody and serve mode" >&2
  exit 1
fi

# Serve-only adapters: live needs serve mode; live speaker learning needs its readback and bindings.
fails "devWebhooks=live needs mode=serve" --set enabled=true --set-string "image.digest=$digest" --set devWebhooks=live
fails "fcm must be shadow or live" --set enabled=true --set-string "image.digest=$digest" --set fcm=on
fails "live speaker learning needs" "${serve[@]}" --set speakerLearning.mode=live
learning="$(render "${serve[@]}" --set devWebhooks=live --set fcm=live --set speakerLearning.mode=live \
  --set speakerLearning.readback=approved --set speakerLearning.handlerUrl=https://sync.example/learn \
  --set speakerLearning.invokerServiceAccount=learn@example.com)"
grep -qF '{name: PUSHD_DEV_WEBHOOKS, value: "live"}' <<<"$learning"
grep -qF '{name: PUSHD_FCM, value: "live"}' <<<"$learning"
grep -qF '{name: PUSHD_SPEAKER_LEARNING_READBACK, value: "approved"}' <<<"$learning"
grep -qF '{name: SPEAKER_LEARNING_TASKS_INVOKER_SA, value: "learn@example.com"}' <<<"$learning"

# Autoscaling: the HPA owns replicas when enabled.
grep -qE '^  replicas: 0$' <<<"$custody"
if grep -qE '^kind: HorizontalPodAutoscaler$' <<<"$shadow$custody"; then
  echo "the HPA is opt-in" >&2
  exit 1
fi
scaled="$(render "${serve[@]}" --set autoscaling.enabled=true)"
grep -Fxq 'kind: HorizontalPodAutoscaler' <<<"$scaled"
grep -Fxq '  minReplicas: 8' <<<"$scaled"
grep -Fxq '  maxReplicas: 10' <<<"$scaled"
grep -Fxq '          averageUtilization: 70' <<<"$scaled"
if grep -qE '^  replicas:' <<<"$scaled"; then
  echo "an autoscaled Deployment must not pin replicas" >&2
  exit 1
fi
fails "autoscaling needs" "${serve[@]}" --set autoscaling.enabled=true --set autoscaling.minReplicas=0
fails "autoscaling needs" "${serve[@]}" --set autoscaling.enabled=true --set autoscaling.maxReplicas=7
fails "autoscaling.enabled: expected a boolean" "${serve[@]}" --set-string autoscaling.enabled=true

# The serve memory budget reads the container's memory limit through the downward API.
grep -A2 -Fx '            - name: PUSHD_POD_MEMORY_LIMIT_BYTES' <<<"$shadow" \
  | grep -Fxq '                resourceFieldRef: {containerName: pushd, resource: limits.memory}'
grep -A1 -Fx '            limits:' <<<"$shadow" | grep -Fxq '              memory: 512Mi'

# Termination grace follows the drain settings.
grep -qE 'terminationGracePeriodSeconds: 35$' <<<"$(render --set enabled=true --set-string "image.digest=$digest" \
  --set shutdownGraceSeconds=0 --set drainTimeoutSeconds=15)"

fails "live settings need redisSecret" --set enabled=true --set-string "image.digest=$digest" --set settings=live
fails "mode must be shadow, mirror or serve" --set enabled=true --set-string "image.digest=$digest" --set mode=other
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

# The prod serve overlay (row 22E) stays dark until its approvals, then renders the serve shape.
overlay=(-f "$chart/values-prod-serve.yaml" --set-string "image.digest=$digest")
fails "live app integrations need authorization approval" "${overlay[@]}"
fails "backend-sync headroom approval" "${overlay[@]}" --set appIntegrations.authorizationApproved=true
approved=("${overlay[@]}" --set appIntegrations.authorizationApproved=true --set appIntegrations.headroomApproved=true)
fails "recordProducerProofCoverage=pusher,pushd" "${approved[@]}"
approved+=(--set-string 'recordProducerProofCoverage=pusher\,pushd')
fails "live speaker learning needs" "${approved[@]}"
cutover="$(render "${approved[@]}" --set speakerLearning.readback=approved \
  --set speakerLearning.handlerUrl=https://sync.example/learn --set speakerLearning.invokerServiceAccount=learn@example.com)"
fails "serve Service requires" "${approved[@]}" --set-string sharedSecretName=
grep -qFx '  name: prod-omi-pushd-serve' <<<"$cutover"
test "$(grep -c 'pushd-serve: "true"' <<<"$cutover")" = 2
grep -qF 'secretKeyRef: {name: "prod-omi-backend-secrets", key: PUSHER_SHARED_SECRET}' <<<"$cutover"
grep -qF '{name: PUSHER_SHARED_SECRET_REQUIRED, value: "true"}' <<<"$cutover"
grep -qF '{name: PUSHD_MODE, value: "serve"}' <<<"$cutover"
grep -qF '{name: PUSHD_MAX_SESSIONS, value: "140"}' <<<"$cutover"
grep -A1 -Fx '            limits:' <<<"$cutover" | grep -Fxq '              memory: 4Gi'
grep -Fxq 'kind: Service' <<<"$cutover"
grep -Fxq 'kind: HorizontalPodAutoscaler' <<<"$cutover"
grep -Fxq '  minReplicas: 10' <<<"$cutover"
grep -Fxq '  maxReplicas: 12' <<<"$cutover"
grep -qF '{name: PUSHD_REGIONAL_RAW_LIVE, value: "on"}' <<<"$cutover"
grep -qF '{name: BUCKET_AUDIO_CANONICAL_REGIONAL, value: "omi-audio-canonical-uc1"}' <<<"$cutover"
grep -qF '{name: BUCKET_AUDIO_DERIVED, value: "omi-audio-derived-uc1"}' <<<"$cutover"
grep -qF '{name: AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT, value: "25"}' <<<"$cutover"
fails "regionalRawLiveOptIn must match" "${approved[@]}" --set regionalRawLiveOptIn=false
fails "regionalBucket must be distinct" "${approved[@]}" --set regionalBucket=omi-audio-derived-uc1
fails "regionalBucket must be distinct" "${approved[@]}" --set regionalBucket=omi-private-cloud-sync
fails "regionalRawLivePercent must be" "${approved[@]}" --set regionalRawLivePercent=101
paused="$(render "${approved[@]}" --set speakerLearning.readback=approved --set regionalRawLivePercent=0 \
  --set speakerLearning.handlerUrl=https://sync.example/learn --set speakerLearning.invokerServiceAccount=learn@example.com)"
grep -qF '{name: PUSHD_REGIONAL_RAW_LIVE, value: "on"}' <<<"$paused"
grep -qF '{name: AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT, value: "0"}' <<<"$paused"
grep -qF '{name: AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED, value: "true"}' <<<"$cutover"
grep -qF '{name: PUSHD_APP_INTEGRATIONS_AUDIENCE, value: "https://backend-sync-hhibjajaja-uc.a.run.app"}' <<<"$cutover"
for adapter in PUSHD_SETTINGS PUSHD_CUSTODY PUSHD_APP_INTEGRATIONS PUSHD_DEV_WEBHOOKS PUSHD_FCM PUSHD_SPEAKER_LEARNING; do
  grep -qF "{name: $adapter, value: \"live\"}" <<<"$cutover"
done
grep -qF '{name: REDIS_DB_HOST, value: "172.25.30.4"}' <<<"$cutover"
grep -qF '{name: REDIS_DB_PORT, value: "6378"}' <<<"$cutover"
grep -qF 'secretKeyRef: {name: "prod-omi-backend-secrets", key: "REDIS_MEMORYSTORE_AUTH"}' <<<"$cutover"
grep -qF '{name: REDIS_DB_TLS, value: "true"}' <<<"$cutover"
grep -qF 'secretKeyRef: {name: "prod-omi-backend-secrets", key: "REDIS_MEMORYSTORE_CA_CERT"}' <<<"$cutover"
fails "1Gi fits 32 sessions" "${approved[@]}" --set resources.limits.memory=1Gi

proof=(-f "$chart/values-prod-mirror.yaml" --set-string "image.digest=$digest")
rendered="$(render "${proof[@]}")"
if grep -Eq 'PUSHD_REGIONAL_RAW_LIVE|BUCKET_AUDIO_|AUDIO_CANONICAL_REGIONAL' <<<"$shadow$rendered"; then
  echo "shadow and mirror must have no regional custody configuration" >&2
  exit 1
fi
grep -qFx '      serviceAccountName: prod-omi-pushd-mirror' <<<"$rendered"
test "$(grep -c '^kind: ServiceAccount$' <<<"$rendered")" = 2
awk '/^---$/ {mirror=0}
     /^  name: prod-omi-pushd-mirror$/ {mirror=1}
     /iam.gke.io\/gcp-service-account:/ {if (!mirror) exit 1}' <<<"$rendered"
test "$(grep -cF 'iam.gke.io/gcp-service-account:' <<<"$rendered")" = 1
grep -qFx '    iam.gke.io/gcp-service-account: "omi-pushd@based-hardware.iam.gserviceaccount.com"' <<<"$rendered"
fails "mirror requires the dedicated read-only identity" "${proof[@]}" --set "firestoreServiceAccount=$runtime"
test "$(grep -c 'pushd-mirror: "true"' <<<"$rendered")" = 2
grep -qF '{name: PUSHD_MODE, value: "mirror"}' <<<"$rendered"
grep -qF 'secretKeyRef: {name: "prod-omi-backend-secrets", key: PUSHER_SHARED_SECRET}' <<<"$rendered"
grep -qF '{name: PUSHD_MAX_SESSIONS, value: "13"}' <<<"$rendered"
if grep -Eq 'ENCRYPTION_SECRET|BUCKET_PRIVATE|PUSHD_FCM|PUSHD_DEV_WEBHOOKS|PUSHD_SPEAKER_LEARNING|kind: (Ingress|HorizontalPodAutoscaler)' <<<"$rendered"; then exit 1; fi
for override in sharedSecretName= settings=fixed service.enabled=false; do
  fails "mirror requires authenticated" "${proof[@]}" --set "$override"
done
fails "mirror requires one" "${proof[@]}" --set maxSessions=14
fails "mirror forbids" "${proof[@]}" --set custody=live
fails "mirror forbids" "${proof[@]}" --set appIntegrations.mode=live
echo "pushd chart render checks passed"
