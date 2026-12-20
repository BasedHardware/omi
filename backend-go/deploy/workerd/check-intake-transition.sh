#!/usr/bin/env bash
set -euo pipefail

action="$1"
disarmed="$2"
live="$3"
target="$4"

jq -e -n --arg action "$action" --arg disarmed "$disarmed" --arg approved "${WORKERD_INTAKE_APPROVED_DIGEST:-}" --argjson live "$live" --argjson target "$target" '
  def enabled: .intake.enabled as $value | if $value == null then false else $value end;
  # Compare the listener inputs from Release values. Helm also returns worker tuning such as vendorConcurrency.
  def listener: .intake | {
    enabled, loadBalancerIP, tlsSecret, edgeSecret, bucket, namespace,
    computeAudience, computeSubject, privacySubject, summaryQueue, summaryHandler, summaryInvoker
  };
  ($live | enabled) as $was_enabled |
  ($target | enabled) as $will_enable |
  def pin: .intake.approvedDigest | if . == null then "" else . end;
  # Guard all reconnections across install, explicit rollback and failed-install restore.
  # Only a disarmed listener-off rollback may leave the pinned cohort.
  if $approved != "" and (
    ($approved | test("^sha256:[a-f0-9]{64}$") | not) or
    $will_enable != true or ($target | pin) != $approved or
    ($action != "install" and $target.image.digest != $approved)
  ) then false
  elif $approved == "" and (($target | pin) != "" or
    (($live | pin) != "" and ($action != "rollback" or $disarmed != "true" or $will_enable != false))) then false
  elif ($was_enabled | type) != "boolean" or ($will_enable | type) != "boolean" then false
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
