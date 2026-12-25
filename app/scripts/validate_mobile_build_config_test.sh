#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
VALIDATOR="$ROOT_DIR/scripts/validate_mobile_build_config.sh"
fixture_dir="$(mktemp -d "${TMPDIR:-/tmp}/omi-mobile-build-config.XXXXXX")"
trap 'find "$fixture_dir" -delete' EXIT

printf '%s\n' \
  'API_BASE_URL=http://192.168.1.212:8000/' \
  'USE_WEB_AUTH=true' \
  'USE_AUTH_CUSTOM_TOKEN=true' >"$fixture_dir/.dev.env"

valid_output="$(
  cd "$fixture_dir"
  "$VALIDATOR" --flavor dev --profile local_dev
)"
[[ "$valid_output" == *'flavor=dev profile=local_dev'* ]]

if (
  cd "$fixture_dir"
  "$VALIDATOR" --flavor prod --profile local_dev
) 2>"$fixture_dir/mismatch.err"; then
  echo 'FAIL: accepted prod/local_dev pairing' >&2
  exit 1
fi
grep -F "requires OMI_APP_PROFILE=mobile_beta" "$fixture_dir/mismatch.err" >/dev/null

printf '%s\n' \
  'API_BASE_URL=http://192.168.1.212:8000/' \
  'USE_WEB_AUTH=false' \
  'USE_AUTH_CUSTOM_TOKEN=true' >"$fixture_dir/.dev.env"
if (
  cd "$fixture_dir"
  "$VALIDATOR" --flavor dev
) 2>"$fixture_dir/flags.err"; then
  echo 'FAIL: accepted native-auth local build without web auth' >&2
  exit 1
fi
grep -F 'USE_WEB_AUTH=true' "$fixture_dir/flags.err" >/dev/null

printf '%s\n' \
  'API_BASE_URL=https://api.omiapi.com/' \
  'USE_WEB_AUTH=true' \
  'USE_AUTH_CUSTOM_TOKEN=true' >"$fixture_dir/.env"
prod_output="$(
  cd "$fixture_dir"
  "$VALIDATOR" --flavor prod --profile mobile_beta
)"
[[ "$prod_output" == *'flavor=prod profile=mobile_beta'* ]]

rm "$fixture_dir/.env"
if (
  cd "$fixture_dir"
  "$VALIDATOR" --flavor prod --profile mobile_beta
) 2>"$fixture_dir/missing.err"; then
  echo 'FAIL: accepted a production build without its env file' >&2
  exit 1
fi
grep -F 'missing .env' "$fixture_dir/missing.err" >/dev/null

printf '%s\n' \
  'API_BASE_URL=https://api.omiapi.com/' \
  'USE_WEB_AUTH=true' \
  'USE_AUTH_CUSTOM_TOKEN=false' >"$fixture_dir/.env"
if (
  cd "$fixture_dir"
  "$VALIDATOR" --flavor prod
) 2>"$fixture_dir/custom-token.err"; then
  echo 'FAIL: accepted a build without custom-token auth' >&2
  exit 1
fi
grep -F 'USE_AUTH_CUSTOM_TOKEN=true' "$fixture_dir/custom-token.err" >/dev/null

write_env() {
  printf '%s\n' "API_BASE_URL=$2" 'USE_WEB_AUTH=true' 'USE_AUTH_CUSTOM_TOKEN=true' >"$fixture_dir/$1"
}

expect_reject() {
  local name="$1" needle="$2"
  shift 2
  if (cd "$fixture_dir" && "$VALIDATOR" "$@") 2>"$fixture_dir/$name.err"; then
    echo "FAIL: accepted $name" >&2
    exit 1
  fi
  grep -F -- "$needle" "$fixture_dir/$name.err" >/dev/null || {
    echo "FAIL: $name error lacks '$needle':" >&2
    cat "$fixture_dir/$name.err" >&2
    exit 1
  }
}

expect_accept() {
  (cd "$fixture_dir" && "$VALIDATOR" "$@") >/dev/null || {
    echo "FAIL: rejected valid config: $*" >&2
    exit 1
  }
}

# The device-crash incident: a prod build with another lane's API_BASE_URL.
for bad_url in 'https://api.omi.me/' 'http://127.0.0.1:8000/' ''; do
  write_env .env "$bad_url"
  expect_reject prod-url 'requires API_BASE_URL=https://api.omiapi.com/' --flavor prod --profile mobile_beta
  grep -F 'setup_app_env mobile_beta' "$fixture_dir/prod-url.err" >/dev/null
done
for good_url in 'https://api.omiapi.com/' 'https://api.omiapi.com'; do
  write_env .env "$good_url"
  expect_accept --flavor prod --profile mobile_beta
done

for bad_url in 'https://api.omiapi.com/' 'https://api.omi.me/' 'http://100.128.0.1:8000/' 'http://ts.net.example.com/'; do
  write_env .dev.env "$bad_url"
  expect_reject dev-url 'profile local_dev requires a loopback' --flavor dev --profile local_dev
done
for good_url in '' 'http://127.0.0.1:8000/' 'http://localhost:8000/' 'http://10.0.2.2:8000/' \
  'http://172.20.1.1:8000/' 'http://100.90.95.74:8000/' 'http://m5-mbp.tail76ea03.ts.net:8000/' 'http://[::1]:8000/'; do
  write_env .dev.env "$good_url"
  expect_accept --flavor dev --profile local_dev
done

# envied output: each char XORed with a key; mirrors envied_generator 1.3.x.
write_generated() {
  local file="$fixture_dir/lib/env/$1" url="$2" i code key keys='' data=''
  mkdir -p "$fixture_dir/lib/env"
  for ((i = 0; i < ${#url}; i++)); do
    printf -v code '%d' "'${url:i:1}"
    key=$((3000000000 + i * 7919))
    keys+="    $key,"$'\n'
    data+="    $((code ^ key)),"$'\n'
  done
  {
    echo 'final class _ProdEnv {'
    printf '  static const List<int> _enviedkeyapiBaseUrl = <int>[\n%s  ];\n\n' "$keys"
    printf '  static const List<int> _envieddataapiBaseUrl = <int>[\n%s  ];\n\n' "$data"
    echo '  static final String? apiBaseUrl = String.fromCharCodes(List<int>.generate('
    echo '    _envieddataapiBaseUrl.length,'
    echo '  ).map((int i) => _envieddataapiBaseUrl[i] ^ _enviedkeyapiBaseUrl[i]));'
    echo '}'
  } >"$file"
}

write_env .env 'https://api.omiapi.com/'
expect_reject prod-missing-generated 'build_runner clean' --flavor prod --profile mobile_beta --check-generated
write_generated prod_env.g.dart 'https://api.omi.me/'
expect_reject prod-stale-generated "bakes API_BASE_URL='https://api.omi.me'" \
  --flavor prod --profile mobile_beta --check-generated
grep -F 'build_runner clean' "$fixture_dir/prod-stale-generated.err" >/dev/null
expect_accept --flavor prod --profile mobile_beta # opt-in: wrappers validate before codegen
write_generated prod_env.g.dart 'https://api.omiapi.com/'
expect_accept --flavor prod --profile mobile_beta --check-generated

write_env .dev.env ''
printf '%s\n' 'final class _DevEnv {' '  static final String? apiBaseUrl = null;' '}' >"$fixture_dir/lib/env/dev_env.g.dart"
expect_accept --flavor dev --profile local_dev --check-generated
write_env .dev.env 'http://127.0.0.1:8000/'
expect_reject dev-stale-generated 'stale lib/env/dev_env.g.dart' --flavor dev --profile local_dev --check-generated

source "$ROOT_DIR/setup.sh" >/dev/null
if validate_flutter_profile_arg mobile_beta --dart-define=OMI_APP_PROFILE=production 2>"$fixture_dir/wrapper.err"; then
  echo 'FAIL: wrapper accepted a conflicting profile define' >&2
  exit 1
fi
grep -F "requires OMI_APP_PROFILE=mobile_beta" "$fixture_dir/wrapper.err" >/dev/null

if validate_flutter_profile_arg mobile_beta \
  --dart-define=OMI_APP_PROFILE=mobile_beta \
  --dart-define=OMI_APP_PROFILE=mobile_beta 2>"$fixture_dir/duplicate.err"; then
  echo 'FAIL: wrapper accepted duplicate profile defines' >&2
  exit 1
fi
grep -F 'pass OMI_APP_PROFILE only once' "$fixture_dir/duplicate.err" >/dev/null

echo 'validate_mobile_build_config rejects invalid flavor/profile, auth, API_BASE_URL and stale codegen'
