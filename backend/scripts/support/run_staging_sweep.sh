#!/usr/bin/env bash
# Support VM only. Keep the metadata identity token out of argv and logs.
set -euo pipefail
url="${OMI_SUPPORT_API_URL:?set the support service URL}"
if [[ -n "${SUPPORT_ID_TOKEN_HELPER:-}" ]]; then
  token="$("$SUPPORT_ID_TOKEN_HELPER" "$url")"
else
  token="$(curl -fsS --max-time 10 -H 'Metadata-Flavor: Google' -G \
  --data-urlencode "audience=$url" --data-urlencode 'format=full' \
  http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/identity)"
fi
printf 'Authorization: Bearer %s\n' "$token" | curl -fsS --max-time 3500 \
  -H @- -H 'Content-Type: application/json' \
  -H 'X-Support-Ticket: SCA-10490' -H 'X-Support-Reason: daily session staging preservation' \
  -H "X-Support-Actor: ${SUPPORT_SWEEP_ACTOR:?set the approving operator}" \
  -H 'X-Support-Agent: support-staging-sweep' \
  --data '{"apply":true}' "$url/v1/support/session-staging/sweep"
