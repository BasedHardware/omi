#!/usr/bin/env bash
# Validate the complete manual dispatch before the job with prod credentials.
set -euo pipefail

if [[ "$GITHUB_EVENT_NAME" != workflow_dispatch || "$GITHUB_REF" != refs/heads/main ||
      "$GITHUB_RUN_ATTEMPT" != 1 || ! "$GITHUB_SHA" =~ ^[0-9a-f]{40}$ ||
      "$GITHUB_WORKFLOW_SHA" != "$GITHUB_SHA" ]]; then
  echo "Listend requires a first-attempt main dispatch pinned to the workflow commit" >&2
  exit 1
fi

if ! jq -e --arg sha "$GITHUB_SHA" '
  .inputs as $i
  | {
      environment: "prod", branch: "main", expected_sha: $sha,
      break_glass_lock: "false", gateway_feature_mode: "chart-default",
      chat_agent_route: "chart-default", allow_direct_model_exception: "chart-default",
      control_sha: "",
      image_tag: "", image_reference: "", helm_revision: "",
      stt_service_models: "", translation_service_models: "", listen_edge_image_digest: "",
      listend_source_sha: "", listend_image: "", listend_receiver_image: "",
      listend_install_run: "", listend_guard: "", mode: ""
    } as $defaults
  | ($i | type == "object")
  and (($i | keys) - ($defaults | keys) == [])
  and ($i.environment == "prod" and $i.branch == "main" and $i.expected_sha == $sha)
  and ((($defaults + $i) | del(.mode, .helm_revision, .listend_source_sha, .listend_image,
                               .listend_receiver_image, .listend_install_run, .listend_guard)) ==
       ($defaults | del(.mode, .helm_revision, .listend_source_sha, .listend_image,
                         .listend_receiver_image, .listend_install_run, .listend_guard)))
  and (if $i.mode == "listend-edge-one" or $i.mode == "listend-edge-zero" then
         ("^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}:[1-9][0-9]{0,18}:[1-9][0-9]{9}:[a-f0-9]{32}:[a-f0-9]{64}" as $arm
          | if $i.mode == "listend-edge-one" then
              (($defaults + $i).helm_revision == "" and ($i.listend_guard | test($arm + "\\z")))
            else ($i.listend_guard | test($arm + ":[1-9][0-9]{0,19}:[a-f0-9]{40}\\z")) end)
       else ($defaults + $i).listend_guard == "" end)
  and (if $i.mode == "listend-edge-one" or $i.mode == "listend-edge-zero" or $i.mode == "listend-image" then
         ($i.mode == "listend-edge-one" or ($i.helm_revision | test("^[1-9][0-9]{0,8}\\z")))
         and ($i.listend_source_sha | test("^[0-9a-f]{40}\\z"))
         and ($i.listend_image | test("^gcr[.]io/based-hardware/listend@sha256:[0-9a-f]{64}\\z"))
         and (($defaults + $i) | .listend_receiver_image == "" and .listend_install_run == "")
       elif ($defaults + $i).helm_revision != "" then false
       elif $i.mode == "listend-dark-apply" then
         (($i.listend_source_sha // "") | test("^[0-9a-f]{40}$"))
         and (($i.listend_image // "") | test("^gcr\\.io/based-hardware/listend@sha256:[0-9a-f]{64}$"))
         and (($i.listend_receiver_image // "") | test("^gcr\\.io/based-hardware/backend@sha256:[0-9a-f]{64}$"))
         and (($i.listend_install_run // "") == "")
       elif $i.mode == "listend-dark-rollback" then
         (($i.listend_install_run // "") | test("^[1-9][0-9]{0,19}$"))
         and (($i.listend_source_sha // "") == "" and ($i.listend_image // "") == ""
              and ($i.listend_receiver_image // "") == "")
       else false
       end)
' "$GITHUB_EVENT_PATH" >/dev/null; then
  echo "Listend dispatch is outside the pinned listend contract" >&2
  exit 1
fi
