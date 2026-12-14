#!/usr/bin/env bash
set -euo pipefail
umask 077

direction=$1
project=$2
region=$3
case "$direction" in handoff|handback) ;; *) exit 1 ;; esac
test "$project" = based-hardware
test "$region" = us-central1
scope=(--project="$project" --region="$region" --quiet)
revision=$(gcloud run services describe backend-sync "${scope[@]}" --format=json |
  jq -er '[.status.traffic[] | select((.percent // 0) > 0)] |
    select(length == 1 and .[0].percent == 100) | .[0].revisionName |
    select(test("^backend-sync-[a-z0-9-]+$"))')

# The revision response contains configuration metadata, including secret
# references. Extract only the settings needed by this command.
configuration=$(gcloud run revisions describe "$revision" "${scope[@]}" --format=json | jq -cer '
  def binding($container; $name; $secret):
    [$container.env[] | select(.name == $name)] |
    select(length == 1 and .[0].valueFrom.secretKeyRef == {"name": $secret, "key": "1"}) |
    $name + "=" + $secret + ":1";
  select(.spec.serviceAccountName == "backend-runtime@based-hardware.iam.gserviceaccount.com") |
  # Sync also runs a metrics sidecar. Select the application by its immutable repository.
  ([.spec.containers[] | select(.image | test("^(gcr[.]io/based-hardware|us-docker[.]pkg[.]dev/based-hardware/gcr[.]io)/backend@sha256:[a-f0-9]{64}$"))] |
    select(length == 1) | .[0]) as $backend |
  (.metadata.annotations."run.googleapis.com/network-interfaces" | fromjson |
    select(length == 1) | .[0]) as $vpc |
  (.metadata.annotations."run.googleapis.com/vpc-access-egress" |
    select(. == "private-ranges-only" or . == "all-traffic")) as $egress |
  ([$backend.env[] |
    select(.name == "OMI_ENV_STAGE" or .name == "FIRESTORE_DATABASE_ID" or
           .name == "GO_BATCH_WORKERD_URL" or .name == "GO_BATCH_WORKERD_AUDIENCE" or
           .name == "GOOGLE_CLOUD_PROJECT" or .name == "OMI_FIRESTORE_DATA_PLANE_PROJECT" or
           .name == "OMI_FIRESTORE_DATA_PLANE_DATABASE_ID") |
    {key: .name, value: (.value | strings)}] | from_entries |
    select(.OMI_ENV_STAGE == "prod" and (.FIRESTORE_DATABASE_ID | length > 0) and
           .GO_BATCH_WORKERD_URL == "https://workerd-intake.internal.omi.me" and
           .GO_BATCH_WORKERD_AUDIENCE == .GO_BATCH_WORKERD_URL)) as $env |
  {image: $backend.image, env: $env,
   account: .spec.serviceAccountName, vpc: $vpc, egress: $egress,
   secrets: [binding($backend; "GO_BATCH_SESSION_EDGE_KEY"; "go-batch-session-edge-key"),
             binding($backend; "GO_BATCH_SESSION_UID_ALLOWLIST"; "go-batch-session-uid-allowlist")]} |
  select(.secrets | length == 2)
')
# JSON is valid YAML for the gcloud env file.
env_file=$(mktemp --suffix=.json)
trap 'unlink "$env_file"' EXIT
jq -e '.env' <<<"$configuration" > "$env_file"
network=$(jq -er '.vpc.network | strings | select(length > 0)' <<<"$configuration")
subnet=$(jq -er '.vpc.subnetwork | strings | select(length > 0)' <<<"$configuration")
tags=$(jq -r '.vpc.tags // [] | join(",")' <<<"$configuration")
tag_flag=(--clear-network-tags)
if [[ -n "$tags" ]]; then
  tag_flag=(--network-tags="$tags")
fi

# Pass only reviewed source as code. The delimiter keeps gcloud from splitting
# Python commas. Owner identity and signing material resolve within Cloud Run.
source=$(cat backend/scripts/go_batch_step0.py)
delimiter=OMI_STEP0_ARG_SEPARATOR
[[ "$source" != *"$delimiter"* ]]
gcloud run jobs deploy backend-sync-go-batch-step0 "${scope[@]}" \
  --image="$(jq -er '.image' <<<"$configuration")" \
  --service-account="$(jq -er '.account' <<<"$configuration")" \
  --network="$network" --subnet="$subnet" "${tag_flag[@]}" \
  --vpc-egress="$(jq -er '.egress' <<<"$configuration")" \
  --env-vars-file="$env_file" --set-secrets="$(jq -er '.secrets | join(",")' <<<"$configuration")" \
  --tasks=1 --parallelism=1 --max-retries=0 --task-timeout=90s \
  --workdir=/app --command=python --args="^${delimiter}^-c${delimiter}${source}${delimiter}${direction}" \
  --execute-now --wait
