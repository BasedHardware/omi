#!/usr/bin/env bash
# Write app/.env from Codemagic environment variables. Run from app/.
set -euo pipefail

case "${1:-}" in
  ios | macos) intercom_key=INTERCOM_IOS_API_KEY ;;
  android) intercom_key=INTERCOM_ANDROID_API_KEY ;;
  *)
    echo "usage: write_app_env.sh ios|android|macos" >&2
    exit 2
    ;;
esac

# ProdEnv compiles these in, so a blank one ships a silently broken build.
required=(POSTHOG_API_KEY INTERCOM_APP_ID "$intercom_key" GOOGLE_CLIENT_ID GOOGLE_CLIENT_SECRET)
# Not ProdEnv fields: a Codemagic group without them must not fail the build.
optional=(OPENAI_API_KEY INSTABUG_API_KEY ONESIGNAL_APP_ID GROWTHBOOK_API_KEY GOOGLE_MAPS_API_KEY GEMINI_API_KEY)

tmp="$(mktemp .env.XXXXXX)"
trap 'rm -f "$tmp"' EXIT

quote="'"
escaped="\\'"
for name in "${required[@]}" "${optional[@]}"; do
  value="${!name:-}"
  value="${value#"${value%%[![:space:]]*}"}"
  value="${value%"${value##*[![:space:]]}"}"
  if [[ -z "$value" ]]; then
    if [[ " ${required[*]} " == *" $name "* ]]; then
      echo "ERROR: required environment variable $name is unset or empty." >&2
      exit 1
    fi
    continue
  fi
  # Envied reads single-quoted values literally (only \' is unescaped); it cannot
  # represent a line break or a trailing backslash.
  if [[ "$value" == *$'\n'* || "$value" == *$'\r'* || "$value" == *\\ ]]; then
    echo "ERROR: $name contains a line break or ends with a backslash." >&2
    exit 1
  fi
  printf "%s='%s'\n" "$name" "${value//$quote/$escaped}" >>"$tmp"
done

mv "$tmp" .env
