#!/usr/bin/env bash
set -euo pipefail

action="$1"
disarmed="$2"
live="$3"
target="$4"

jq -e -n --arg action "$action" --arg disarmed "$disarmed" --argjson live "$live" --argjson target "$target" '
  def enabled: .intake.enabled as $value | if $value == null then false else $value end;
  # Compare the listener inputs from Release values. Helm also returns worker tuning such as vendorConcurrency.
  def listener: .intake | {
    enabled, loadBalancerIP, tlsSecret, edgeSecret, bucket, namespace,
    computeAudience, computeSubject, privacySubject, summaryQueue, summaryHandler, summaryInvoker
  };
  ($live | enabled) as $was_enabled |
  ($target | enabled) as $will_enable |
  if ($was_enabled | type) != "boolean" or ($will_enable | type) != "boolean" then false
  elif $will_enable then
    if $was_enabled then ($live | listener) == ($target | listener)
    else $action == "install" end
  else
    ($was_enabled | not) or $action == "restore" or ($action == "rollback" and $disarmed == "true")
  end
' >/dev/null || {
  echo '::error::Refusing to change a live Batch intake listener or re-enable it through rollback. Complete Batch custody handback and disarm before rolling back to listener-off.' >&2
  exit 1
}
