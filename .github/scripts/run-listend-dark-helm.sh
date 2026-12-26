#!/usr/bin/env bash
set -euo pipefail

release=prod-omi-listend
namespace=prod-omi-backend
chart=backend-go/deploy/listend

case "$1" in
  listend-dark-apply)
    image="$2"
    receiver="$3"
    source_sha="$4"
    gcloud auth configure-docker gcr.io --quiet
    bash .github/scripts/verify-listend-image.sh "$image" "$source_sha"
    bash .github/scripts/verify-listend-image.sh "$receiver" "$source_sha"

    # Initial install only. An existing release requires an independently
    # reviewed upgrade/rollback contract rather than adoption by this lane.
    chart_source_commit="$(git -C "$chart" rev-parse --verify HEAD)"
    helm install "$release" "$chart" --namespace "$namespace" \
      --set-string "chartSourceCommit=$chart_source_commit" \
      --description "SCA-8046 dark install run=$GITHUB_RUN_ID" \
      --set-string "image=$image" --set-string upstream=ws://prod-omi-backend-listen:8080 \
      --set replicaCount=0,edgePercent=0,autoscaling.enabled=false --set-string negName= \
      --atomic --wait --timeout 5m --no-hooks
    printf '%s\n' \
      "Installed $namespace/$release from $GITHUB_SHA (run $GITHUB_RUN_ID)" \
      "Relay: $image" "Paired receiver: $receiver" "Source: $source_sha" >> "$GITHUB_STEP_SUMMARY"
    kubectl --namespace "$namespace" rollout status "deployment/$release" --timeout=120s
    kubectl --namespace "$namespace" get "deployment/$release" -o json |
      jq -e --arg image "$image" '
        .spec.replicas == 0
        and (.spec.template.spec.containers | length == 1)
        and (.spec.template.spec.containers[0] |
          .image == $image and
          ([.env[] | select(.name == "LISTEND_EDGE_PERCENT") | .value] == ["0"]))
      ' >/dev/null
    echo "Verified zero replicas and edge percent zero on the pinned relay" >> "$GITHUB_STEP_SUMMARY"
    ;;
  listend-dark-rollback)
    # Only undo the untouched first revision of the named install run.
    install_run="$5"
    helm status "$release" --namespace "$namespace" -o json |
      jq -e --arg receipt "SCA-8046 dark install run=$install_run" '
        .version == 1 and .info.status == "deployed" and .info.description == $receipt
      ' >/dev/null
    kubectl --namespace "$namespace" get "deployment/$release" -o json |
      jq -e '.spec.replicas == 0 and (.status.replicas // 0) == 0' >/dev/null
    helm uninstall "$release" --namespace "$namespace" --cascade foreground --wait --timeout 5m --no-hooks
    printf 'Rolled back %s/%s (install run %s)\n' "$namespace" "$release" "$install_run" >> "$GITHUB_STEP_SUMMARY"
    ;;
  *)
    exit 1
    ;;
esac
