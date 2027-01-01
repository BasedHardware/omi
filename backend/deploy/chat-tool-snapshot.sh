#!/usr/bin/env bash
# Deploy only. Release must verify record-only writers at 100% and drain older
# revisions first. Use the serving backend image, network and identity.
# bash backend/deploy/chat-tool-snapshot.sh PROJECT REGION BACKEND_REVISION
# gcloud run jobs execute chat-tool-snapshot --project PROJECT --region REGION --wait
# Review counts and unavailable app IDs in job logs. After approval to migrate:
# gcloud run jobs execute chat-tool-snapshot --project PROJECT --region REGION --wait \
#   --args=-m,scripts.snapshot_chat_tool_grants,--mode,apply
# Repeat count/apply until eligible and retry are zero. Investigate unavailable
# apps and get David's approval for any unchanged-tool loss before enforcement.
set -euo pipefail
project=${1:?project required}
region=${2:?region required}
revision=${3:?serving backend revision required}
scope=(--project="$project" --region="$region")
gcloud run services describe backend "${scope[@]}" --format=json |
  jq -e --arg rev "$revision" 'any(.status.traffic[]; .revisionName == $rev and .percent == 100)' >/dev/null

manifest=$(mktemp)
trap 'rm -f "$manifest"' EXIT
gcloud run revisions describe "$revision" "${scope[@]}" --format=json |
  jq -e '
    (.metadata.annotations | with_entries(select(.key |
      test("^run[.]googleapis[.]com/(network-interfaces|vpc-access-connector|vpc-access-egress)$")))) as $network |
    [.spec.containers[0].env[] | select(.name |
      test("^(REDIS_DB_.*|ENCRYPTION_SECRET|GOOGLE_CLOUD_PROJECT|GCLOUD_PROJECT|FIRESTORE_DATABASE_ID|OMI_FIRESTORE_.*|OMI_CUSTOMER_DATA_PROJECT|FIREBASE_AUTH_PROJECT_ID)$"))] as $env |
    select(.status.imageDigest | contains("@sha256:")) |
    select(.spec.serviceAccountName and any($env[]; .name == "REDIS_DB_HOST") and
           any($env[]; .name == "ENCRYPTION_SECRET") and any($env[]; .name == "FIRESTORE_DATABASE_ID")) |
    {
      apiVersion:"run.googleapis.com/v1", kind:"Job", metadata:{name:"chat-tool-snapshot"},
      spec:{template:{metadata:{annotations:$network}, spec:{taskCount:1, parallelism:1, template:{spec:{
        serviceAccountName:.spec.serviceAccountName, maxRetries:0, timeoutSeconds:"86400",
        containers:[{image:.status.imageDigest, command:["python"], args:["-m","scripts.snapshot_chat_tool_grants","--mode","count"],
                     env:$env, resources:{limits:{cpu:"1",memory:"2Gi"}}}]
      }}}}}
    }' > "$manifest"
gcloud run jobs replace "$manifest" "${scope[@]}"
