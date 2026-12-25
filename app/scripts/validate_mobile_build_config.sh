#!/usr/bin/env bash
set -euo pipefail

usage() {
  echo "usage: $0 --flavor <dev|prod> [--profile <profile>] [--env-file <path>] [--check-generated]" >&2
}

flavor=''
profile=''
env_file=''
check_generated=0
while (($#)); do
  case "$1" in
    --flavor)
      [[ $# -ge 2 ]] || { usage; exit 2; }
      flavor="$2"
      shift 2
      ;;
    --profile)
      [[ $# -ge 2 ]] || { usage; exit 2; }
      profile="$2"
      shift 2
      ;;
    --env-file)
      [[ $# -ge 2 ]] || { usage; exit 2; }
      env_file="$2"
      shift 2
      ;;
    --check-generated)
      check_generated=1
      shift
      ;;
    *)
      usage
      exit 2
      ;;
  esac
done

case "$flavor" in
  dev)
    expected_profile='local_dev'
    default_env_file='.dev.env'
    ;;
  prod)
    expected_profile='mobile_beta'
    default_env_file='.env'
    ;;
  *)
    echo "ERROR: unsupported mobile flavor '${flavor:-<missing>}' (expected dev or prod)." >&2
    exit 1
    ;;
esac

if [[ -n "$profile" && "$profile" != "$expected_profile" ]]; then
  echo "ERROR: mobile flavor '$flavor' requires OMI_APP_PROFILE=$expected_profile, got '$profile'." >&2
  exit 1
fi

env_file="${env_file:-$default_env_file}"
if [[ ! -f "$env_file" ]]; then
  echo "ERROR: missing $env_file; run setup_app_env $expected_profile before building." >&2
  exit 1
fi

read_setting() {
  local key="$1"
  awk -F= -v key="$key" '$1 == key { value = $2 } END { print value }' "$env_file"
}

for key in USE_WEB_AUTH USE_AUTH_CUSTOM_TOKEN; do
  if [[ "$(read_setting "$key")" != 'true' ]]; then
    echo "ERROR: $env_file must contain $key=true for the supported $flavor/$expected_profile mobile build." >&2
    exit 1
  fi
done

# Mirrors Env.validateStartupRouting(): a mismatch here is a launch crash on
# the device, so fail before compiling.
normalize_url() {
  local value="$1"
  value="${value#"${value%%[![:space:]]*}"}"
  value="${value%"${value##*[![:space:]]}"}"
  value="${value#[\"\']}"
  value="${value%[\"\']}"
  while [[ "$value" == */ ]]; do value="${value%/}"; done
  printf '%s' "$value"
}

# Env._isLocalDevelopmentApi: loopback, RFC 1918, 100.64.0.0/10 or *.ts.net.
is_local_development_api() {
  local url="$1" host
  [[ "$url" =~ ^https?://([^/?#]*) ]] || return 1
  host="${BASH_REMATCH[1]##*@}"
  if [[ "$host" == \[*\]* ]]; then
    host="${host#[}"
    host="${host%%]*}"
  else
    host="${host%%:*}"
  fi
  host="$(printf '%s' "$host" | tr '[:upper:]' '[:lower:]')"
  case "$host" in
    localhost | host.docker.internal | ::1 | ts.net | *.ts.net) return 0 ;;
  esac
  [[ "$host" =~ ^([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})$ ]] || return 1
  local first=$((10#${BASH_REMATCH[1]})) second=$((10#${BASH_REMATCH[2]})) octet
  for octet in "${BASH_REMATCH[@]:1}"; do
    ((10#$octet <= 255)) || return 1
  done
  ((first == 10 || first == 127)) && return 0
  ((first == 172 && second >= 16 && second <= 31)) && return 0
  ((first == 192 && second == 168)) && return 0
  ((first == 100 && second >= 64 && second <= 127)) && return 0
  return 1
}

api_base_url="$(normalize_url "$(read_setting API_BASE_URL)")"
case "$expected_profile" in
  mobile_beta)
    if [[ "$api_base_url" != 'https://api.omiapi.com' ]]; then
      echo "ERROR: $env_file has API_BASE_URL='${api_base_url}'; profile mobile_beta requires API_BASE_URL=https://api.omiapi.com/ or the app crashes at launch." >&2
      echo "  Fix: run setup_app_env mobile_beta (from app/setup.sh). Never copy another lane's $env_file." >&2
      exit 1
    fi
    ;;
  local_dev)
    # Empty is allowed: hermetic and CI builds pass OMI_API_BASE_URL instead.
    if [[ -n "$api_base_url" ]] && ! is_local_development_api "$api_base_url"; then
      echo "ERROR: $env_file has API_BASE_URL='${api_base_url}'; profile local_dev requires a loopback, private-network or *.ts.net endpoint (use --flavor prod --profile mobile_beta for https://api.omiapi.com/)." >&2
      exit 1
    fi
    ;;
esac

# envied reads the hidden env file from disk, outside build_runner's asset
# graph, so `build_runner build` can keep an old API_BASE_URL baked in after
# the env file changes. Decode the generated value and compare.
decode_generated_api_base_url() {
  awk '
    function bxor(a, b,   r, bit) {
      r = 0; bit = 1
      while (a > 0 || b > 0) {
        if ((a % 2) != (b % 2)) r += bit
        a = int(a / 2); b = int(b / 2); bit *= 2
      }
      return r
    }
    /_enviedkeyapiBaseUrl = / { if ($0 !~ /\]/) mode = "k"; found = 1; next }
    /_envieddataapiBaseUrl = / { if ($0 !~ /\]/) mode = "d"; found = 1; next }
    mode != "" && /\]/ { mode = ""; next }
    mode == "k" { gsub(/[^0-9]/, ""); if ($0 != "") key[nk++] = $0 + 0; next }
    mode == "d" { gsub(/[^0-9]/, ""); if ($0 != "") data[nd++] = $0 + 0; next }
    /String\? apiBaseUrl = null;/ { found = 1 }
    /String\? apiBaseUrl = '\''/ {
      literal = $0; sub(/^[^'\'']*'\''/, "", literal); sub(/'\''.*$/, "", literal); found = 1
    }
    END {
      if (!found) exit 3
      if (literal != "") { print literal; exit 0 }
      if (nk != nd) exit 4
      out = ""
      for (i = 0; i < nd; i++) out = out sprintf("%c", bxor(data[i], key[i]))
      print out
    }
  ' "$1"
}

if ((check_generated)); then
  generated_file="lib/env/${flavor}_env.g.dart"
  regenerate="dart run build_runner clean && dart run build_runner build --delete-conflicting-outputs"
  if [[ ! -f "$generated_file" ]]; then
    echo "ERROR: missing $generated_file; run: $regenerate" >&2
    exit 1
  fi
  if ! generated_api_base_url="$(decode_generated_api_base_url "$generated_file")"; then
    echo "ERROR: could not read API_BASE_URL from $generated_file; run: $regenerate" >&2
    exit 1
  fi
  generated_api_base_url="$(normalize_url "$generated_api_base_url")"
  if [[ "$generated_api_base_url" != "$api_base_url" ]]; then
    echo "ERROR: stale $generated_file bakes API_BASE_URL='${generated_api_base_url}' but $env_file has '${api_base_url}'." >&2
    echo "  envied does not track $env_file, so a plain build_runner build keeps the old value. Run: $regenerate" >&2
    exit 1
  fi
fi

echo "mobile build config valid: flavor=$flavor profile=$expected_profile env=$env_file"
