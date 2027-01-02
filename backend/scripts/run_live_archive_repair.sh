#!/usr/bin/env bash
# LIFECYCLE: permanent
# Release only. Same serving revision and network selection as run_go_batch_step0.sh.
set -euo pipefail
umask 077
job=backend-sync-live-archive
scope=(--project=based-hardware --region=us-central1 --quiet)
case "$1" in
  find) [[ $# == 5 && $2 == --since && $3 =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$ && $4 == --max-reads && $5 =~ ^[0-9]+$ ]] ;;
  plan|apply|retry-summaries|settle|undo|purge)
    args=("$1")
    shift
    if [[ ${1:-} == --reapply-undone ]]; then
      [[ ${args[0]} == plan || ${args[0]} == apply ]]
      args+=(--reapply-undone)
      shift
    fi
    [[ ${1:-} == --pick ]]
    while [[ ${1:-} == --pick ]]; do
      [[ $2 =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}Z:[0-9a-f]{16}$ ]]
      # gcloud rejects repeated elements in its comma-separated --args list.
      args+=("--pick=$2")
      shift 2
    done
    [[ $# == 0 || ( $# == 3 && $1 == --execute && $2 == --approve && $3 =~ ^[0-9a-f]{64}$ ) ]]
    set -- "${args[@]}" "$@" ;;
  *) exit 1 ;;
esac
revision=$(gcloud run services describe backend-sync "${scope[@]}" --format=json |
  jq -er '[.status.traffic[] | select((.percent // 0) > 0)] |
    select(length == 1 and .[0].percent == 100) | .[0].revisionName |
    select(test("^backend-sync-[a-z0-9-]+$"))')

# Stream configuration directly into the job. Never store an executable approval in its defaults.
gcloud run revisions describe "$revision" "${scope[@]}" --format=json |
  jq -e --arg job "$job" '
  select(.spec.serviceAccountName == "backend-runtime@based-hardware.iam.gserviceaccount.com") |
  .spec.serviceAccountName as $sa |
  ([.spec.containers[] | select(.image | test("^(gcr[.]io/based-hardware|us-docker[.]pkg[.]dev/based-hardware/gcr[.]io)/backend@sha256:[a-f0-9]{64}$"))] |
    select(length == 1) | .[0]) as $app |
  select(any($app.env[]; .name=="OMI_ENV_STAGE" and .value=="prod")) |
  select(any($app.env[]; .name=="FIRESTORE_DATABASE_ID" and .value=="omi-uc1")) |
  select(all("ENCRYPTION_SECRET","MODULATE_API_KEY"; . as $key | any($app.env[]; .name==$key and .valueFrom.secretKeyRef.name))) |
  (.metadata.annotations | with_entries(select(.key | test("^run.googleapis.com/(network-interfaces|vpc-access-egress|secrets)$"))) |
    select(."run.googleapis.com/network-interfaces" and ."run.googleapis.com/vpc-access-egress")) as $network |
  {apiVersion:"run.googleapis.com/v1",kind:"Job",metadata:{name:$job},
   spec:{template:{metadata:{annotations:$network},spec:{parallelism:1,taskCount:1,template:{spec:{
     serviceAccountName:$sa,maxRetries:0,timeoutSeconds:"3600",
     containers:[{image:$app.image,env:$app.env,command:["python"],args:["-m","scripts.repair_live_archive","plan"],
                  resources:{limits:{cpu:"2",memory:"8Gi"}}}]
   }}}}}}' | gcloud run jobs replace - "${scope[@]}"
IFS=,
gcloud run jobs execute "$job" "${scope[@]}" --wait --args="-m,scripts.repair_live_archive,$*"
