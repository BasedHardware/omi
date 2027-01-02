#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd "$(dirname "$0")" && pwd)"
fixture_dir="$(mktemp -d)"
trap 'rm -r "$fixture_dir"' EXIT
cd "$fixture_dir"

expect_failure() {
  local expected="$1"
  local output
  if output="$("$script_dir/verify_prod_env.sh" 2>&1)"; then
    echo "FAIL: expected rejection with diagnostic '$expected'." >&2
    exit 1
  fi
  if [[ "$output" != *"$expected"* ]]; then
    echo "FAIL: unexpected diagnostic: $output" >&2
    exit 1
  fi
}

expect_failure 'missing lib/env/prod_env.g.dart'
mkdir -p lib/env
cat >lib/env/prod_env.g.dart <<'DART'
final class _ProdEnv {
  static final String? apiBaseUrl = null;
}
DART
expect_failure 'null apiBaseUrl'

generated_fixture() {
  # Envied's obfuscated shape; fields passed as arguments are compiled as null.
  local field
  echo 'final class _ProdEnv {'
  for field in apiBaseUrl posthogApiKey intercomAppId intercomIOSApiKey intercomAndroidApiKey googleClientId googleClientSecret; do
    if [[ " $* " == *" $field "* ]]; then
      echo "  static final String? $field = null;"
    else
      echo "  static const List<int> _enviedkey$field = <int>[1];"
      echo "  static final String? $field = String.fromCharCodes(_enviedkey$field);"
    fi
  done
  echo '}'
}

for field in posthogApiKey intercomAppId googleClientId googleClientSecret; do
  generated_fixture "$field" >lib/env/prod_env.g.dart
  expect_failure "null $field"
done
generated_fixture intercomIOSApiKey intercomAndroidApiKey >lib/env/prod_env.g.dart
expect_failure 'null intercomIOSApiKey and intercomAndroidApiKey'
for field in intercomIOSApiKey intercomAndroidApiKey; do
  generated_fixture "$field" >lib/env/prod_env.g.dart
  "$script_dir/verify_prod_env.sh"
done

write_env() {
  env -i PATH="$PATH" POSTHOG_API_KEY="$1" INTERCOM_APP_ID=app INTERCOM_IOS_API_KEY=ios \
    GOOGLE_CLIENT_ID=id GOOGLE_CLIENT_SECRET="it's" "$script_dir/write_app_env.sh" ios
}

if output="$(write_env '' 2>&1)"; then
  echo 'FAIL: writer accepted an empty required variable.' >&2
  exit 1
fi
[[ "$output" == *POSTHOG_API_KEY* ]] || { echo "FAIL: unexpected diagnostic: $output" >&2; exit 1; }
for bad in $'two\nlines' $'trailing\n' $'\nleading' 'trailing\'; do
  if write_env "$bad" >/dev/null 2>&1; then
    echo 'FAIL: writer accepted a value Envied cannot represent.' >&2
    exit 1
  fi
done
if compgen -G '.env*' >/dev/null; then
  echo 'FAIL: a rejected write left an env file behind.' >&2
  exit 1
fi

# Envied takes single-quoted values literally and unescapes only \'.
write_env 'ab c#d"e\f$g'
diff .env - <<'ENV'
POSTHOG_API_KEY='ab c#d"e\f$g'
INTERCOM_APP_ID='app'
INTERCOM_IOS_API_KEY='ios'
GOOGLE_CLIENT_ID='id'
GOOGLE_CLIENT_SECRET='it\'s'
ENV

# Android requires INTERCOM_ANDROID_API_KEY (not INTERCOM_IOS_API_KEY).
rm -f .env
if env -i PATH="$PATH" POSTHOG_API_KEY=ph INTERCOM_APP_ID=app INTERCOM_IOS_API_KEY=ios \
    GOOGLE_CLIENT_ID=id GOOGLE_CLIENT_SECRET=sec "$script_dir/write_app_env.sh" android >/dev/null 2>&1; then
  echo 'FAIL: android writer accepted missing INTERCOM_ANDROID_API_KEY.' >&2
  exit 1
fi
env -i PATH="$PATH" POSTHOG_API_KEY=ph INTERCOM_APP_ID=app INTERCOM_ANDROID_API_KEY=and \
  GOOGLE_CLIENT_ID=id GOOGLE_CLIENT_SECRET=sec "$script_dir/write_app_env.sh" android
diff .env - <<'ENV'
POSTHOG_API_KEY='ph'
INTERCOM_APP_ID='app'
INTERCOM_ANDROID_API_KEY='and'
GOOGLE_CLIENT_ID='id'
GOOGLE_CLIENT_SECRET='sec'
ENV

codemagic="$script_dir/../../codemagic.yaml"
if grep -Eq 'echo [A-Z_]+=\$[A-Z_]+ >> \.env' "$codemagic"; then
  echo 'FAIL: codemagic.yaml writes an unquoted secret into .env.' >&2
  exit 1
fi
writers="$(grep -Ec 'bash scripts/write_app_env\.sh (ios|android|macos)$' "$codemagic")"
steps="$(grep -c 'name: Set up App \.env$' "$codemagic")"
if [[ "$writers" != "$steps" ]]; then
  echo "FAIL: $steps .env steps but $writers use write_app_env.sh." >&2
  exit 1
fi
echo 'verify_prod_env and write_app_env passed'
