#!/usr/bin/env bash
set -euo pipefail

chart="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
digest="sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
render() {
  helm template prod-omi-workerd "$chart" --namespace prod-omi-backend \
    -f "$chart/values-prod.yaml" --set-string "image.digest=$digest" \
    "$@"
}

disabled="$(render --set migration.enabled=false)"
enabled="$(render --set migration.enabled=true)"
[[ "$disabled" == *'terminationGracePeriodSeconds: 65'* ]] ||
  { echo 'workerd requires 65s for drain, claim release and shutdown' >&2; exit 1; }
for fragment in 'kind: Job'; do
  if [[ "$disabled" == *"$fragment"* || "$enabled" != *"$fragment"* ]]; then
    echo "Unexpected boolean switch behavior for $fragment" >&2
    exit 1
  fi
done

# SCA-6184: the database switch renders only when set, and only in prod. Prod values select omi-uc1.
[[ "$(render --set-string firestoreDatabaseId=)" != *FIRESTORE_DATABASE_ID* ]] ||
  { echo 'an unset firestoreDatabaseId rendered FIRESTORE_DATABASE_ID' >&2; exit 1; }
[[ "$disabled" == *'{name: FIRESTORE_DATABASE_ID, value: "omi-uc1"}'* ]] ||
  { echo 'prod values did not render FIRESTORE_DATABASE_ID=omi-uc1' >&2; exit 1; }
if helm template dev-omi-workerd "$chart" --namespace dev-omi-backend --set-string "image.digest=$digest" \
    --set-string firestoreDatabaseId=omi-uc1 >/dev/null 2>&1; then
  echo 'firestoreDatabaseId rendered outside prod' >&2; exit 1
fi

# Dark installs leave the listener absent. An armed render must bind both
# Firestore selectors and expose only the internal TLS service.
[[ "$disabled" != *ERASE_PORT* && "$disabled" != *'-erase'* ]]
erase=(--set erase.enabled=true --set-string erase.loadBalancerIP=10.0.0.42
  --set-string erase.tlsSecret=workerd-erase-fixture --set-string erase.audience=fixture
  --set-string erase.callerSubject=123456)
erase_render="$(render "${erase[@]}")"
for fragment in 'networking.gke.io/load-balancer-type: "Internal"' 'targetPort: erase' \
    'secretName: "workerd-erase-fixture"' '{name: ERASE_FIRESTORE_DATABASE, value: "omi-uc1"}' \
    '{name: FIRESTORE_DATABASE_ID, value: "omi-uc1"}'; do
  [[ "$erase_render" == *"$fragment"* ]] || { echo "erase render missing $fragment" >&2; exit 1; }
done
if render "${erase[@]}" --set-string firestoreDatabaseId= >/dev/null 2>&1 ||
   render "${erase[@]}" --set-string erase.tlsSecret= >/dev/null 2>&1; then
  echo 'erase render accepted incomplete protected configuration' >&2
  exit 1
fi

# Batch intake is prod-only, private, and can coexist with erase.
[[ "$disabled" != *REDIS_DB_HOST* && "$disabled" != *INTAKE_PORT* && "$disabled" != *GO_BATCH_SESSION_EDGE_KEY* && "$disabled" != *'-intake'* ]]
intake=(--set intake.enabled=true --set-string intake.loadBalancerIP=172.16.160.90
  --set-string intake.tlsSecret=prod-omi-workerd-intake-tls --set-string intake.edgeSecret=prod-omi-workerd-batch-edge
  --set-string intake.bucket=based-hardware-batch-pipeline-staging --set-string intake.namespace=batch_pipeline_prod
  --set-string intake.computeAudience=https://workerd-intake.internal.omi.me
  --set-string intake.computeSubject=123456 --set-string intake.privacySubject=654321
  --set-string intake.summaryQueue=projects/based-hardware/locations/us-central1/queues/enrichment
  --set-string intake.summaryHandler=https://fixture.run.app/v2/enrichment/run
  --set-string intake.summaryInvoker=fixture@based-hardware.iam.gserviceaccount.com)
intake_render="$(render "${erase[@]}" "${intake[@]}")"
# Intake must preserve the queue inputs admitted by the workerd install workflow.
for key in WORKER_FINALIZATION_GATEWAY_ENABLED OMI_LLM_GATEWAY_URL OMI_LLM_GATEWAY_SERVICE_TOKEN; do
  [[ "$disabled" != *"$key"* && "$intake_render" != *"$key"* ]] ||
    { echo "unexpected gateway binding $key" >&2; exit 1; }
done
for fragment in 'name: prod-omi-workerd-intake' 'loadBalancerIP: "172.16.160.90"' 'targetPort: intake' 'targetPort: erase' \
    'secretName: "prod-omi-workerd-intake-tls"' 'name: "prod-omi-workerd-batch-edge"' 'key: GO_BATCH_SESSION_EDGE_KEY' \
    'name: INTAKE_PORT, value: "10443"' 'name: GO_BATCH_SESSION_NAMESPACE, value: "batch_pipeline_prod"' \
    'configMapKeyRef: {name: prod-omi-backend-config, key: REDIS_DB_HOST}' 'name: REDIS_DB_PORT, value: "13151"' \
    'secretKeyRef: {name: prod-omi-backend-secrets, key: REDIS_DB_PASSWORD}' 'name: OMI_FLAGS_FIRESTORE_DATABASE, value: "omi-flags"' \
    'https://fixture.run.app/v2/enrichment/run' 'GO_BATCH_COMPUTE_AUDIENCE' 'GO_BATCH_PRIVACY_SUBJECT' 'GO_BATCH_SESSION_SUMMARY_INVOKER'; do
  [[ "$intake_render" == *"$fragment"* ]] || { echo "intake render missing $fragment" >&2; exit 1; }
done
[[ "$(grep -c 'networking.gke.io/load-balancer-type: "Internal"' <<<"$intake_render")" == 2 ]]
# SCA-4373: the vendor keys are required, so a pod missing one never starts without its route.
for key in MODULATE_API_KEY SONIOX_API_KEY; do
  [[ "$intake_render" == *"key: $key"* ]] || { echo "intake render missing $key" >&2; exit 1; }
done
# Only the leave-out list may be missing at the start: without it workerd runs, and hands out no audio to save.
[[ "$(grep -B3 'optional: true' <<<"$intake_render" | tr -s ' \n' ' ')" == *'secretName: "playback-leave-out" defaultMode: 0440 optional: true '* &&
   "$(grep -c 'optional: true' <<<"$intake_render")" == 1 ]] || { echo 'intake render mounts an optional secret key' >&2; exit 1; }
if render "${intake[@]}" --set-string intake.edgeSecret= >/dev/null 2>&1 ||
   render "${intake[@]}" --set-string intake.privacySubject=123456 >/dev/null 2>&1 ||
   render --set-string intake.enabled=false >/dev/null 2>&1 ||
   helm template dev-omi-workerd "$chart" --namespace dev-omi-backend --set-string "image.digest=$digest" \
     "${intake[@]}" >/dev/null 2>&1; then
  echo 'intake accepted invalid protected configuration' >&2
  exit 1
fi

# SCA-9678: prod admits native Record and emits route depth only with intake on; both are closed-valued.
# SCA-10220: prod vendor slots stay above the binary default, which cannot keep up at 100% Go.
for fragment in '{name: GO_BATCH_VENDOR_CONCURRENCY, value: "24+7"}' '{name: GO_BATCH_SESSION_NATIVE_RECORD, value: "on"}' '{name: GO_BATCH_ROUTE_METRICS_ENABLED, value: "true"}'; do
  [[ "$intake_render" == *"$fragment"* ]] || { echo "intake render missing $fragment" >&2; exit 1; }
done
quiet="$(render "${intake[@]}" --set-string intake.nativeRecord= --set-string intake.routeMetrics=)"
[[ "$quiet" != *GO_BATCH_SESSION_NATIVE_RECORD* && "$quiet" != *GO_BATCH_ROUTE_METRICS_ENABLED* ]] ||
  { echo 'empty nativeRecord/routeMetrics still rendered their env' >&2; exit 1; }
if render "${intake[@]}" --set-string intake.nativeRecord=true >/dev/null 2>&1 ||
   render "${intake[@]}" --set-string intake.routeMetrics=on >/dev/null 2>&1; then
  echo 'intake accepted a nativeRecord/routeMetrics value the binary would not read' >&2; exit 1
fi

# SCA-10393: the second transcriber is on in the binary; the chart renders only an explicit choice.
[[ "$intake_render" != *GO_BATCH_GPU_SECOND_TRANSCRIBER* ]] || { echo 'default intake pinned the second transcriber switch' >&2; exit 1; }
[[ "$(render "${intake[@]}" --set-string intake.gpuSecondTranscriber=off)" == *'{name: GO_BATCH_GPU_SECOND_TRANSCRIBER, value: "off"}'* ]] ||
  { echo 'second transcriber kill switch did not render' >&2; exit 1; }
if render "${intake[@]}" --set-string intake.gpuSecondTranscriber=false >/dev/null 2>&1; then
  echo 'intake accepted a second transcriber value the binary would not read' >&2; exit 1
fi

# SCA-7612: keeping settled audio is on in the binary; the chart renders only an explicit choice.
# SCA-10393: recovery is off in the chart's own values; only values-prod.yaml selects the count, which sends nothing.
chart_default="$(helm template prod-omi-workerd "$chart" --namespace prod-omi-backend --set-string "image.digest=$digest" \
  --set-string environment=prod --set-string firestoreDatabaseId=omi-uc1 "${intake[@]}")"
[[ "$chart_default" == *'{name: GO_BATCH_CHUNK_RECOVERY, value: "off"}'* ]] || { echo 'recovery must default off' >&2; exit 1; }
[[ "$intake_render" == *'{name: GO_BATCH_CHUNK_RECOVERY, value: "count"}'* ]] || { echo 'prod must count older failures and enable the final try after two errors' >&2; exit 1; }
[[ "$(render "${intake[@]}" --set intake.chunkRecovery=50)" == *'{name: GO_BATCH_CHUNK_RECOVERY, value: "50"}'* ]] || { echo 'recovery refused a limit' >&2; exit 1; }
! render "${intake[@]}" --set-string intake.chunkRecovery=on >/dev/null 2>&1 || { echo 'recovery accepted a value without a limit' >&2; exit 1; }
[[ "$intake_render" != *GO_BATCH_KEEP_STAGED_AUDIO* ]] || { echo 'default intake pinned the staged audio switch' >&2; exit 1; }
[[ "$(render "${intake[@]}" --set-string intake.keepStagedAudio=off)" == *'{name: GO_BATCH_KEEP_STAGED_AUDIO, value: "off"}'* ]] ||
  { echo 'staged audio kill switch did not render' >&2; exit 1; }
if render "${intake[@]}" --set-string intake.keepStagedAudio=false >/dev/null 2>&1; then
  echo 'intake accepted a staged audio value the binary would not read' >&2; exit 1
fi
[[ "$chart_default" != *GO_BATCH_SAVE_SESSION_AUDIO* ]] || { echo 'default intake pinned the audio save switch' >&2; exit 1; }
[[ "$intake_render" == *'{name: GO_BATCH_SAVE_SESSION_AUDIO, value: "off"}'* ]] || { echo 'prod must keep audio saving off' >&2; exit 1; }
[[ "$(render "${intake[@]}" --set-string intake.saveSessionAudio=off)" == *'{name: GO_BATCH_SAVE_SESSION_AUDIO, value: "off"}'* ]] ||
  { echo 'audio save kill switch did not render' >&2; exit 1; }
[[ "$intake_render" != *GO_BATCH_REPEAT_CHECK_ENABLED* ]] || { echo 'default intake pinned the repeat check switch' >&2; exit 1; }
[[ "$(render "${intake[@]}" --set-string intake.repeatCheck=off)" == *'{name: GO_BATCH_REPEAT_CHECK_ENABLED, value: "off"}'* ]] ||
  { echo 'repeat check kill switch did not render' >&2; exit 1; }
! render "${intake[@]}" --set-string intake.repeatCheck=false >/dev/null 2>&1 || { echo 'intake accepted a repeat check value the binary would not read' >&2; exit 1; }

[[ "$intake_render" == *'GO_BATCH_AUDIO_SAVER_KEY'*'name: "go-playback-saver"'* ]] || { echo 'prod must give workerd the saver key' >&2; exit 1; }
if render "${intake[@]}" --set-string intake.saveSessionAudio=pull_listed,intake.audioSaverSecret= >/dev/null 2>&1; then
  echo 'pull accepted without saver key binding' >&2; exit 1
fi
! render "${intake[@]}" --set-string intake.saveSessionAudio=pull >/dev/null 2>&1 || { echo 'legacy pull accepted' >&2; exit 1; }
[[ "$chart_default" != *audio-leave-out* && "$chart_default" != *GO_BATCH_AUDIO_LEAVE_OUT_FILE* ]] ||
  { echo 'default intake pinned the leave-out list' >&2; exit 1; }
[[ "$intake_render" == *'secretName: "playback-leave-out"'* && "$intake_render" == *GO_BATCH_AUDIO_LEAVE_OUT_FILE* ]] ||
  { echo 'prod must mount the leave-out list' >&2; exit 1; }
listed=$(render "${intake[@]}" --set-string intake.audioLeaveOutSecret=test-list)
for fragment in 'fsGroup: 65532' 'secretName: "test-list"' 'defaultMode: 0440' 'key: entries, path: entries' \
  'name: audio-leave-out, mountPath: /var/run/workerd-audio, readOnly: true' \
  'name: GO_BATCH_AUDIO_LEAVE_OUT_FILE, value: "/var/run/workerd-audio/entries"'; do
  [[ "$listed" == *"$fragment"* ]] || { echo "missing $fragment" >&2; exit 1; }
done
[[ "$listed" != *subPath:* && "$listed" == *'GO_BATCH_SAVE_SESSION_AUDIO, value: "off"'* ]]
for mode in on ''; do  # Both ask Python for every session. workerd would refuse to start.
  ! render "${intake[@]}" --set-string intake.audioLeaveOutSecret=test-list,intake.saveSessionAudio="$mode" >/dev/null 2>&1 ||
    { echo "the leave-out list rendered with saving '$mode'" >&2; exit 1; }
done
pull=$(render "${intake[@]}" --set-string intake.saveSessionAudio=pull_listed,intake.audioSaverSecret=saver)
[[ "$pull" == *'GO_BATCH_AUDIO_SAVER_KEY'* && "$pull" == *'GO_BATCH_SAVE_SESSION_AUDIO, value: "pull_listed"'* ]] ||
  { echo 'pull configuration missing' >&2; exit 1; }

# SCA-10726: workerd reads the multipart transcript switch and cohort the Python backend reads. Prod renders
# neither until Release turns them on, together, after SCA-2520.
[[ "$intake_render" != *CONVERSATIONS_V3_MULTIPART_WRITE* && "$disabled" != *CONVERSATIONS_V3_MULTIPART_WRITE* ]] ||
  { echo 'default render pinned the multipart transcript switch' >&2; exit 1; }
multipart="$(render "${intake[@]}" --set-string intake.multipartWrites=on --set-string intake.multipartWriteCohort=uid:fixture)"
for fragment in '{name: CONVERSATIONS_V3_MULTIPART_WRITES, value: "on"}' \
    '{name: CONVERSATIONS_V3_MULTIPART_WRITE_COHORT, value: "uid:fixture"}'; do
  [[ "$multipart" == *"$fragment"* ]] || { echo "multipart render missing $fragment" >&2; exit 1; }
done
# As workerd-install renders it: values-prod.yaml, then the release values. A value in a values file
# reaches the pod; without one neither variable renders.
multipart_values="$(mktemp)"
printf 'intake:\n  multipartWrites: "on"\n  multipartWriteCohort: "uid:fixture"\n' > "$multipart_values"
multipart_release="$(render "${intake[@]}" -f "$multipart_values")"
rm -f "$multipart_values"
[[ "$multipart_release" == *'{name: CONVERSATIONS_V3_MULTIPART_WRITES, value: "on"}'* &&
   "$multipart_release" == *'{name: CONVERSATIONS_V3_MULTIPART_WRITE_COHORT, value: "uid:fixture"}'* ]] ||
  { echo 'a values-file multipart switch did not reach the pod' >&2; exit 1; }
if render "${intake[@]}" --set-string intake.multipartWrites=on >/dev/null 2>&1 ||
   render "${intake[@]}" --set-string intake.multipartWrites=true --set-string intake.multipartWriteCohort=all >/dev/null 2>&1; then
  echo 'intake accepted a multipart switch without a cohort or a value the chart does not allow' >&2; exit 1
fi

# A cohort of user IDs comes from the runtime secret. The pod starts without the key and then admits nobody.
cohort_secret="$(render "${intake[@]}" --set-string intake.multipartWrites=on --set intake.multipartWriteCohortSecret=true)"
[[ "$(grep -A5 'name: CONVERSATIONS_V3_MULTIPART_WRITE_COHORT' <<<"$cohort_secret" | tr -s ' \n' ' ')" == \
   *'secretKeyRef: name: prod-omi-workerd-runtime key: CONVERSATIONS_V3_MULTIPART_WRITE_COHORT optional: true'* ]] ||
  { echo 'the multipart cohort did not come from the runtime secret' >&2; exit 1; }
if render "${intake[@]}" --set intake.multipartWriteCohortSecret=true --set-string intake.multipartWriteCohort=all >/dev/null 2>&1; then
  echo 'intake accepted two multipart cohorts' >&2; exit 1
fi

# SCA-9476: intake projects the monitored image revision by default. The kill
# switch removes the projection but must leave the pod's monitoring label intact.
measured="$(render "${intake[@]}")"
unmeasured="$(render "${intake[@]}" --set intake.summaryCohort=false)"
[[ "$disabled" == "$(render --set migration.enabled=false --set intake.summaryCohort=false)" ]] ||
  { echo 'summary switch changed a non-intake install' >&2; exit 1; }
for fragment in '- name: summary-cohort' 'downwardAPI:' '- path: revision' \
    "fieldPath: metadata.labels['omi_image_revision']" \
    'name: summary-cohort, mountPath: /var/run/workerd-summary, readOnly: true'; do
  [[ "$measured" == *"$fragment"* && "$intake_render" == *"$fragment"* ]] ||
    { echo "default intake missing $fragment" >&2; exit 1; }
done
for manifest in "$unmeasured" "$disabled" "$erase_render"; do
  [[ "$manifest" != *summary-cohort* && "$manifest" != *'/var/run/workerd-summary'* ]] ||
    { echo 'summary projection present with measurement or intake disabled' >&2; exit 1; }
done
for manifest in "$measured" "$unmeasured" "$disabled" "$erase_render"; do
  [[ "$manifest" == *"omi_image_revision: \"${digest:7:40}\""* ]] ||
    { echo 'missing or incorrect workerd revision label' >&2; exit 1; }
done
if result="$(render "${intake[@]}" --set-string intake.summaryCohort=false 2>&1)" ||
    [[ "$result" != *'intake.summaryCohort must be boolean'* ]]; then
  echo 'expected boolean validation for intake.summaryCohort' >&2; exit 1
fi

# The workerd-install "Admit isolated claims" preflight must let these settings change on a
# running worker, and still refuse any other env change.
workflow="$(git -C "$chart" rev-parse --show-toplevel)/.github/workflows/gcp_backend.yml"
claims_jq="$(awk '/--arg admission "\$LISTENER_ADMISSION"/{on=1; next} on && /^          '"'"' "\$RUNNER_TEMP\/live.json"/{exit} on' "$workflow")"
[[ "$claims_jq" == *'(claims == ($target[0] | claims))'* ]] || { echo 'could not extract the claims preflight' >&2; exit 1; }
pod() {
  jq -n --argjson extra "$1" '{spec:{replicas:2,template:{spec:{serviceAccountName:"prod-omi-workerd",containers:[{
    name:"workerd", image:"gcr.io/based-hardware/workerd@sha256:0", env:([
      {name:"DATABASE_URL",valueFrom:{secretKeyRef:{name:"prod-omi-workerd-runtime",key:"DATABASE_URL"}}},
      {name:"WORKERS",value:"4"},{name:"INTAKE_PORT",value:"10443"}] + $extra)}]}}}}'
}
claims_ok() {
  jq -e --slurpfile target <(pod "$2") --arg image "gcr.io/based-hardware/workerd@sha256:0" --arg admission "" \
    --argjson identity '{"rendered_sha256":"x"}' "$claims_jq" <(pod "$1") >/dev/null 2>&1
}
toggles='[{"name":"GO_BATCH_SESSION_NATIVE_RECORD","value":"on"},{"name":"GO_BATCH_ROUTE_METRICS_ENABLED","value":"true"},{"name":"GO_BATCH_VENDOR_CONCURRENCY","value":"6"}]'
claims_ok '[]' "$toggles" || { echo 'claims preflight refused adding the running-worker settings' >&2; exit 1; }
claims_ok "$toggles" '[]' || { echo 'claims preflight refused removing the running-worker settings' >&2; exit 1; }
claims_ok "$toggles" "${toggles/\"6\"/\"24+7\"}" || { echo 'claims preflight refused splitting the vendor slots' >&2; exit 1; }
off_switch='[{"name":"GO_BATCH_CHUNK_RECOVERY","value":"off"},{"name":"GO_BATCH_GPU_SECOND_TRANSCRIBER","value":"off"},{"name":"GO_BATCH_KEEP_STAGED_AUDIO","value":"off"},{"name":"GO_BATCH_SAVE_SESSION_AUDIO","value":"off"},{"name":"GO_BATCH_REPEAT_CHECK_ENABLED","value":"off"}]'
claims_ok '[]' "$off_switch" && claims_ok "$off_switch" '[]' ||
  { echo 'claims preflight refused the running-worker kill switches' >&2; exit 1; }
# SCA-10741: the audio saver's key may be bound on a running worker, but only from its own Secret.
saver_env='[{"name":"GO_BATCH_AUDIO_SAVER_KEY","valueFrom":{"secretKeyRef":{"name":"go-playback-saver","key":"GO_BATCH_AUDIO_SAVER_KEY"}}}]'
claims_ok '[]' "$saver_env" && claims_ok "$saver_env" '[]' ||
  { echo 'claims preflight refused the audio saver key' >&2; exit 1; }
! claims_ok '[]' "${saver_env/go-playback-saver/other-secret}" ||
  { echo 'claims preflight admitted the audio saver key from another Secret' >&2; exit 1; }
# So may the path of its leave-out list, but only the one the chart mounts.
list_env='[{"name":"GO_BATCH_AUDIO_LEAVE_OUT_FILE","value":"/var/run/workerd-audio/entries"}]'
claims_ok '[]' "$list_env" && claims_ok "$list_env" '[]' ||
  { echo 'claims preflight refused the leave-out list' >&2; exit 1; }
! claims_ok '[]' "${list_env/workerd-audio/other}" ||
  { echo 'claims preflight admitted a leave-out list from another path' >&2; exit 1; }
# SCA-10726: Release may set or clear the multipart transcript switch and cohort on a running worker.
multipart_env='[{"name":"CONVERSATIONS_V3_MULTIPART_WRITES","value":"on"},{"name":"CONVERSATIONS_V3_MULTIPART_WRITE_COHORT","value":"uid:fixture"}]'
claims_ok '[]' "$multipart_env" && claims_ok "$multipart_env" '[]' ||
  { echo 'claims preflight refused the multipart transcript switch' >&2; exit 1; }
multipart_secret="${multipart_env/'"value":"uid:fixture"'/'"valueFrom":{"secretKeyRef":{"name":"prod-omi-workerd-runtime","key":"CONVERSATIONS_V3_MULTIPART_WRITE_COHORT","optional":true}}'}"
[[ "$multipart_secret" == *secretKeyRef* ]] && claims_ok '[]' "$multipart_secret" && claims_ok "$multipart_secret" '[]' ||
  { echo 'claims preflight refused the multipart cohort secret' >&2; exit 1; }
! claims_ok '[]' '[{"name":"GO_BATCH_UNLISTED","value":"3"}]' ||
  { echo 'claims preflight admitted an unlisted env change' >&2; exit 1; }
! claims_ok '[]' '[{"name":"SHUTDOWN_SECONDS","value":"9"}]' ||
  { echo 'claims preflight admitted a listed claim input change' >&2; exit 1; }

transition="$chart/check-intake-transition.sh"
off='{}'
# Release values supply the listener fields. Helm get values --all also includes chart defaults.
on='{"intake":{
  "enabled":true, "loadBalancerIP":"172.16.160.90",
  "tlsSecret":"prod-omi-workerd-intake-tls", "edgeSecret":"prod-omi-workerd-batch-edge",
  "bucket":"based-hardware-batch-pipeline-staging", "namespace":"batch_pipeline_prod",
  "computeAudience":"https://workerd-intake.internal.omi.me", "computeSubject":"123456", "privacySubject":"654321",
  "summaryQueue":"projects/based-hardware/locations/us-central1/queues/enrichment",
  "summaryHandler":"https://fixture.run.app/v2/enrichment/run", "summaryInvoker":"fixture@based-hardware.iam.gserviceaccount.com"
}}'
live="$(jq '.intake.vendorConcurrency = ""' <<<"$on")"
bash "$transition" install "" "$live" "$on"
bash "$transition" rollback "" "$live" "$on"
bash "$transition" restore "" "$on" "$live"
for field in $(jq -r '.intake | keys[]' <<<"$on"); do
  changed="$(jq --arg field "$field" '.intake[$field] |= if $field == "enabled" then false else . + "-changed" end' <<<"$on")"
  if bash "$transition" install "" "$live" "$changed" >/dev/null 2>&1 ||
     bash "$transition" rollback "" "$live" "$changed" >/dev/null 2>&1; then
    echo "intake transition allowed a change to $field" >&2
    exit 1
  fi
done
changed="$(jq '.intake.computeSubject = "789012"' <<<"$on")"
bash "$transition" install "" "$off" "$on"
bash "$transition" install "" "$on" "$on"
bash "$transition" rollback "" "$on" "$on"
bash "$transition" rollback true "$on" "$off"
bash "$transition" restore "" "$on" "$on"
bash "$transition" restore "" "$on" "$off"
if bash "$transition" install "" "$on" "$off" >/dev/null 2>&1 ||
   bash "$transition" rollback "" "$on" "$off" >/dev/null 2>&1 ||
   bash "$transition" rollback true "$off" "$on" >/dev/null 2>&1 ||
   bash "$transition" restore "" "$on" "$changed" >/dev/null 2>&1; then
  echo 'intake transition allowed unsafe enable, removal or change' >&2
  exit 1
fi

# SCA-9488: the deploy workflow reads the Job through `kubectl create --dry-run=client` without -n,
# which fills a missing namespace with "default" and then fails `kubectl -n prod-omi-backend create`.
# kubectl keeps a namespace the manifest sets, so the Job must carry the release namespace itself.
# (kubectl is not run here: client dry-run still needs API discovery from a live cluster.)
migration="$(render --set migration.enabled=true --show-only templates/migration.yaml)"
grep -qE '^  namespace: prod-omi-backend$' <<<"$migration" ||
  { echo 'migration Job does not set metadata.namespace to the release namespace' >&2; exit 1; }

for switch in migration.enabled; do
  if result="$(render --set-string "$switch=false" 2>&1)" ||
      [[ "$result" != *"$switch:"* || "$result" != *boolean* ]]; then
    echo "Expected a boolean validation error for $switch" >&2
    echo "$result" >&2
    exit 1
  fi
done

# SCA-3883 release identity: stable for the same inputs, sensitive to each of them, and
# refuses rather than guessing.
identity="$chart/release-identity.sh"
other="sha256:$(printf '%064d' 2)"
first="$("$identity" --digest "$digest")"
[[ "$first" == "$("$identity" --digest "$digest")" ]] || { echo 'release identity is not stable' >&2; exit 1; }
[[ "$first" == *"\"backend_go_tree\":\"$(git -C "$chart" rev-parse HEAD:backend-go)\""* ]] ||
  { echo 'release identity does not report the backend-go tree' >&2; exit 1; }
rendered_of() { sed -E 's/.*"rendered_sha256":"([a-f0-9]{64})".*/\1/' <<<"$1"; }
head_commit="$(git -C "$chart" rev-parse HEAD)"
default_render="$(render --set-string "chartSourceCommit=$head_commit")"
render_hash() { printf '%s' "$1" | shasum -a 256 | cut -d' ' -f1; }
[[ "$(rendered_of "$first")" == "$(render_hash "$default_render")" ]] ||
  { echo 'default release identity no longer matches the prod workerd render' >&2; exit 1; }
[[ "$first" == "$("$identity" --digest "$digest" --chart deploy/workerd --release prod-omi-workerd)" ]] ||
  { echo 'explicit workerd flags differ from the default identity' >&2; exit 1; }
[[ "$(rendered_of "$first")" != "$(rendered_of "$("$identity" --digest "$other")")" ]] ||
  { echo 'release identity ignores the digest' >&2; exit 1; }
release_values="$(mktemp)"
trap 'rm -f "$release_values"' EXIT
printf 'firestoreServiceAccount: workerd@based-hardware.iam.gserviceaccount.com\n' > "$release_values"
[[ "$(rendered_of "$first")" != "$(rendered_of "$("$identity" --digest "$digest" -f "$release_values")")" ]] ||
  { echo 'release identity ignores Release values' >&2; exit 1; }
[[ "$first" == *'"helm_version":"v'* ]] || { echo 'release identity omits the helm version' >&2; exit 1; }
# The no -f form must also work under macOS /bin/bash 3.2 (empty arrays under set -u). Linux CI
# runs bash 5, so this case is exercised only on macOS developer machines.
[[ "$(/bin/bash "$identity" --digest "$digest")" == "$first" ]] ||
  { echo 'release identity differs under /bin/bash' >&2; exit 1; }
for bad in '--digest sha256:abc' "--digest $digest --ref no-such-ref" "--digest $digest -f /nonexistent.yaml" \
    "--digest $digest --verify-image invalid.invalid/workerd"; do
  # shellcheck disable=SC2086
  if "$identity" $bad >/dev/null 2>&1; then echo "release identity accepted: $bad" >&2; exit 1; fi
done

# A synthetic commit changes the default chart values and puts a copy of the original chart at
# another path. The identity must report that tree and render the selected chart from it.
repo_root="$(git -C "$chart" rev-parse --show-toplevel)"
index="$(mktemp)"
trap 'rm -f "$release_values" "$index"' EXIT
GIT_INDEX_FILE="$index" git -C "$repo_root" read-tree "$head_commit"
alt_chart=backend-go/deploy/identity-fixture
GIT_INDEX_FILE="$index" git -C "$repo_root" read-tree --prefix="$alt_chart/" "$head_commit:backend-go/deploy/workerd"
changed_blob="$( (git -C "$repo_root" show "$head_commit:backend-go/deploy/workerd/values-prod.yaml"; printf '# identity fixture\nreplicaCount: 3\n') |
  git -C "$repo_root" hash-object -w --stdin)"
GIT_INDEX_FILE="$index" git -C "$repo_root" update-index --cacheinfo "100644,$changed_blob,backend-go/deploy/workerd/values-prod.yaml"
# A fixed identity: CI runners have no git user, and the fixture commit is never pushed.
fixture_commit="$(GIT_AUTHOR_NAME=fixture GIT_AUTHOR_EMAIL=fixture@invalid GIT_COMMITTER_NAME=fixture \
  GIT_COMMITTER_EMAIL=fixture@invalid git -C "$repo_root" commit-tree "$(GIT_INDEX_FILE="$index" git -C "$repo_root" write-tree)" -p "$head_commit" -m identity-fixture)"
fixture="$("$identity" --digest "$digest" --ref "$fixture_commit")"
[[ "$fixture" == *"\"backend_go_tree\":\"$(git -C "$repo_root" rev-parse "$fixture_commit:backend-go")\""* ]] ||
  { echo 'release identity does not follow --ref' >&2; exit 1; }
# Hold the stamp constant so a different commit alone cannot satisfy the values check.
original_at_fixture="$(render --set-string "chartSourceCommit=$fixture_commit")"
[[ "$(rendered_of "$fixture")" != "$(render_hash "$original_at_fixture")" ]] ||
  { echo 'release identity renders the working copy instead of the --ref tree' >&2; exit 1; }
alt="$("$identity" --digest "$digest" --ref "$fixture_commit" --chart "$alt_chart")"
[[ "$(rendered_of "$alt")" == "$(render_hash "$original_at_fixture")" ]] ||
  { echo 'release identity ignores the selected chart from --ref' >&2; exit 1; }
renamed="$("$identity" --digest "$digest" --ref "$fixture_commit" --chart "$alt_chart" --release prod-omi-identity-fixture)"
renamed_render="$(helm template prod-omi-identity-fixture "$chart" --namespace prod-omi-backend \
  -f "$chart/values-prod.yaml" --set-string "image.digest=$digest" --set-string "chartSourceCommit=$fixture_commit")"
[[ "$(rendered_of "$renamed")" == "$(render_hash "$renamed_render")" ]] ||
  { echo 'release identity ignores the selected release name' >&2; exit 1; }
# At install time the checkout must equal --ref: HEAD's worktree is not the fixture commit.
"$identity" --digest "$digest" --check-worktree >/dev/null ||
  { echo 'release identity refused a clean checkout' >&2; exit 1; }
if "$identity" --digest "$digest" --ref "$fixture_commit" --check-worktree >/dev/null 2>&1; then
  echo 'release identity accepted a checkout that differs from --ref' >&2; exit 1
fi

# --verify-image with a stub docker: accept a matching tree label, refuse a mismatch, accept an
# unlabelled legacy image only when its revision is exactly the --ref commit.
stub="$(mktemp -d)"
trap 'rm -rf "$release_values" "$index" "$stub"' EXIT
cat > "$stub/docker" <<'STUB'
#!/usr/bin/env bash
case "$*" in
  *omi.workerd.backend-go-tree*) printf '%s\n' "$STUB_TREE" ;;
  *org.opencontainers.image.revision*) printf '%s\n' "$STUB_REVISION" ;;
  *) exit 1 ;;
esac
STUB
chmod +x "$stub/docker"
head_tree="$(git -C "$repo_root" rev-parse HEAD:backend-go)"
verify() { PATH="$stub:$PATH" STUB_TREE="$1" STUB_REVISION="$2" "$identity" --digest "$digest" --verify-image gcr.io/x/workerd >/dev/null 2>&1; }
verify "$head_tree" '' || { echo 'verify-image refused a matching tree label' >&2; exit 1; }
if verify "$(printf '%040d' 7)" ''; then echo 'verify-image accepted a mismatching tree' >&2; exit 1; fi
verify '<no value>' "$head_commit" || { echo 'verify-image refused a legacy image of the exact commit' >&2; exit 1; }
if verify '<no value>' "$fixture_commit"; then echo 'verify-image accepted a legacy image of another commit' >&2; exit 1; fi
if verify '' ''; then echo 'verify-image accepted an image with neither label' >&2; exit 1; fi

echo 'workerd chart render and release identity checks passed'
