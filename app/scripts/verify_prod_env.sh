#!/usr/bin/env bash
set -euo pipefail

generated_env='lib/env/prod_env.g.dart'

if [[ ! -f "$generated_env" ]]; then
  echo "ERROR: missing $generated_env. Run dart run build_runner build from app/." >&2
  exit 1
fi

# Succeeds when the field is compiled as null; any grep failure aborts the check.
is_null() {
  local status=0
  grep -Eq "(^|[[:space:]])$1[[:space:]]*=[[:space:]]*null[[:space:]]*;" "$generated_env" || status=$?
  if ((status > 1)); then
    echo "ERROR: could not check $1 in $generated_env." >&2
    exit 1
  fi
  return "$status"
}

fail_null() {
  echo "ERROR: $generated_env has a null $1. Set $2 in app/.env, run dart run build_runner clean, then regenerate." >&2
  exit 1
}

for field in apiBaseUrl:API_BASE_URL posthogApiKey:POSTHOG_API_KEY intercomAppId:INTERCOM_APP_ID \
  googleClientId:GOOGLE_CLIENT_ID googleClientSecret:GOOGLE_CLIENT_SECRET; do
  if is_null "${field%:*}"; then
    fail_null "${field%:*}" "${field#*:}"
  fi
done

if is_null intercomIOSApiKey && is_null intercomAndroidApiKey; then
  fail_null 'intercomIOSApiKey and intercomAndroidApiKey' 'INTERCOM_IOS_API_KEY or INTERCOM_ANDROID_API_KEY'
fi
