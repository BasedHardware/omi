#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
fixture_dir="$(mktemp -d "${TMPDIR:-/tmp}/omi-mobile-wrapper.XXXXXX")"
trap 'rm -rf "$fixture_dir"' EXIT

mkdir -p "$fixture_dir/scripts" "$fixture_dir/ios"
cp "$ROOT_DIR/setup.sh" "$ROOT_DIR/.fvmrc" "$fixture_dir/"
cp "$ROOT_DIR/scripts/use_flutter.sh" "$fixture_dir/scripts/"
cp "$ROOT_DIR/scripts/validate_mobile_build_config.sh" "$fixture_dir/scripts/validate_mobile_build_config.sh"
cp "$ROOT_DIR/scripts/build_provenance_dart_defines.sh" "$fixture_dir/scripts/build_provenance_dart_defines.sh"
chmod +x "$fixture_dir/scripts/validate_mobile_build_config.sh" "$fixture_dir/scripts/build_provenance_dart_defines.sh"

log_file="$fixture_dir/flutter.log"
(
  cd "$fixture_dir"
  source ./setup.sh >/dev/null

  flutter() {
    {
      printf 'flutter'
      printf ' %s' "$@"
      printf '\n'
    } >>"$log_file"
  }
  pod() {
    {
      printf 'pod'
      printf ' %s' "$@"
      printf '\n'
    } >>"$log_file"
  }
  dart() {
    {
      printf 'dart'
      printf ' %s' "$@"
      printf '\n'
    } >>"$log_file"
  }
  check_ios_prerequisites() { :; }
  select_ios_device() { printf 'TEST-DEVICE\n'; }

  run_build_ios prod
  grep -F 'flutter run --flavor prod -d TEST-DEVICE --dart-define=OMI_APP_PROFILE=mobile_beta' "$log_file" >/dev/null
  [[ "$(grep -F 'OMI_APP_PROFILE=mobile_beta' "$log_file" | tr ' ' '\n' | grep -c '^--dart-define=OMI_APP_PROFILE=')" == 1 ]]
  grep -E -- '--dart-define=OMI_GIT_SHA=' "$log_file" >/dev/null
  grep -E -- '--dart-define=OMI_BUILD_NUMBER=' "$log_file" >/dev/null
  grep -E -- '--dart-define=OMI_GIT_DIRTY=' "$log_file" >/dev/null

  if run_build_ios prod --dart-define=OMI_APP_PROFILE=production; then
    echo 'FAIL: wrapper accepted a conflicting profile define' >&2
    exit 1
  fi

  # OMI_MOBILE_BUILD_MODE: debug (default) adds no mode flag; profile/release
  # add exactly one. Regression: a dev debug build on a physical iPhone crashed
  # at launch as soon as flutter run disconnected (iOS refuses a JIT Dart VM
  # without tooling), and nothing in the wrapper offered the AOT alternative.
  : >"$log_file"
  run_build_ios dev
  grep -F 'flutter run --flavor dev -d TEST-DEVICE --dart-define=OMI_APP_PROFILE=local_dev' "$log_file" >/dev/null
  if grep -E -- '--profile|--release' "$log_file" >/dev/null; then
    echo 'FAIL: default build mode added a profile/release flag' >&2
    exit 1
  fi

  : >"$log_file"
  OMI_MOBILE_BUILD_MODE=profile run_build_ios dev
  grep -F 'flutter run --flavor dev -d TEST-DEVICE --dart-define=OMI_APP_PROFILE=local_dev --profile' "$log_file" >/dev/null

  : >"$log_file"
  OMI_MOBILE_BUILD_MODE=release run_build_android dev
  grep -E '^flutter run --flavor dev .*--release' "$log_file" >/dev/null

  : >"$log_file"
  if OMI_MOBILE_BUILD_MODE=bogus run_build_ios dev 2>/dev/null; then
    echo 'FAIL: wrapper accepted an unknown OMI_MOBILE_BUILD_MODE' >&2
    exit 1
  fi
  if grep -F 'flutter run' "$log_file" >/dev/null; then
    echo 'FAIL: wrapper ran flutter with an unknown OMI_MOBILE_BUILD_MODE' >&2
    exit 1
  fi

  # A debug build headed for a physical iPhone gets the untethered-crash
  # warning naming the fix; an AOT build does not.
  _ios_device_is_physical() { return 0; }
  curl() { return 0; } # the local stack answers at OMI_DEV_HOST
  warning_file="$fixture_dir/warning.log"
  OMI_DEV_HOST=192.168.1.2 run_build_ios dev 2>"$warning_file"
  grep -F 'OMI_MOBILE_BUILD_MODE=profile' "$warning_file" >/dev/null
  OMI_DEV_HOST=192.168.1.2 OMI_MOBILE_BUILD_MODE=profile run_build_ios dev 2>"$warning_file"
  if grep -F 'OMI_MOBILE_BUILD_MODE=profile' "$warning_file" >/dev/null; then
    echo 'FAIL: profile build still warned about the untethered debug crash' >&2
    exit 1
  fi
  # The remedy builds the dev flavor, so a beta (prod-flavor) build must not
  # be pointed at it.
  run_build_ios prod 2>"$warning_file"
  if grep -F 'OMI_MOBILE_BUILD_MODE=profile' "$warning_file" >/dev/null; then
    echo 'FAIL: prod-flavor build was given the dev-only untethered remedy' >&2
    exit 1
  fi

  # A physical-device dev build whose phone cannot reach the local stack stops before building,
  # instead of installing an app that hangs on its loading screen.
  curl() { return 7; }
  : >"$log_file"
  if OMI_DEV_HOST=192.168.1.2 run_build_ios dev 2>"$warning_file"; then
    echo 'FAIL: built for a phone that cannot reach the local stack' >&2
    exit 1
  fi
  grep -F 'OMI_DEV_HOST=192.168.1.2 make dev-up' "$warning_file" >/dev/null
  if grep -F 'flutter run' "$log_file" >/dev/null; then
    echo 'FAIL: flutter ran although the local stack was unreachable' >&2
    exit 1
  fi
  OMI_SKIP_LOCAL_STACK_CHECK=1 OMI_DEV_HOST=192.168.1.2 run_build_ios dev 2>/dev/null
  grep -F 'flutter run --flavor dev' "$log_file" >/dev/null

  # OMI_DEV_HOST unset on a physical device: this Mac's LAN address replaces 127.0.0.1 in the
  # defines the ios case passes in.
  curl() { return 0; }
  detect_mac_lan_host() { printf '10.9.8.7\n'; }
  : >"$log_file"
  (
    unset OMI_DEV_HOST
    run_build_ios dev --dart-define=OMI_API_BASE_URL=http://127.0.0.1:8000/ \
      --dart-define=OMI_FIREBASE_AUTH_EMULATOR_HOST=127.0.0.1 2>/dev/null
  )
  grep -F -- '--dart-define=OMI_API_BASE_URL=http://10.9.8.7:8000/' "$log_file" >/dev/null
  # The detected address reaches only the build: .dev.env stays loopback for hermetic tests.
  if grep -F '10.9.8.7' .dev.env >/dev/null; then
    echo 'FAIL: the detected LAN address was written into .dev.env' >&2
    exit 1
  fi
  grep -F -- '--dart-define=OMI_FIREBASE_AUTH_EMULATOR_HOST=10.9.8.7' "$log_file" >/dev/null
  if grep -F '127.0.0.1' "$log_file" >/dev/null; then
    echo 'FAIL: a physical-device build kept a loopback backend address' >&2
    exit 1
  fi

  # No LAN address and no OMI_DEV_HOST: refuse rather than build a phone app pointed at itself.
  detect_mac_lan_host() { return 1; }
  : >"$log_file"
  if (unset OMI_DEV_HOST; run_build_ios dev 2>/dev/null); then
    echo 'FAIL: built a physical-device app against a loopback local stack' >&2
    exit 1
  fi
  if grep -F 'flutter run' "$log_file" >/dev/null; then
    echo 'FAIL: flutter ran for a loopback physical-device build' >&2
    exit 1
  fi

  # A configured backend URL (another port, as mobile sessions use) is what gets probed.
  probed="$fixture_dir/probed.urls"
  : >"$probed"
  curl() {
    printf '%s\n' "${@: -1}" >>"$probed"
    return 0
  }
  : >"$log_file"
  OMI_DEV_HOST=192.168.1.2 OMI_LOCAL_API_BASE_URL=http://192.168.1.2:18000/ run_build_ios dev 2>/dev/null
  grep -Fx 'http://192.168.1.2:18000/' "$probed" >/dev/null
  if grep -F ':8000/' "$probed" | grep -v ':18000/' >/dev/null; then
    echo 'FAIL: probed port 8000 although OMI_LOCAL_API_BASE_URL names another' >&2
    exit 1
  fi
  grep -F -- '--dart-define=OMI_API_BASE_URL=http://192.168.1.2:18000/' "$log_file" >/dev/null

  # pod install retries a flaky CDN, then succeeds without --repo-update.
  pod_calls="$fixture_dir/pod.calls"
  : >"$pod_calls"
  pod() {
    printf '%s\n' "$*" >>"$pod_calls"
    [[ "$(wc -l <"$pod_calls")" -ge 2 ]]
  }
  OMI_POD_RETRY_DELAY_S=0 pod_install_with_retry 2>/dev/null
  [[ "$(sed -n 1p "$pod_calls")" == 'install --repo-update' ]]
  [[ "$(sed -n 2p "$pod_calls")" == 'install' ]]
  : >"$pod_calls"
  pod() {
    printf '%s\n' "$*" >>"$pod_calls"
    return 1
  }
  if OMI_POD_RETRY_DELAY_S=0 pod_install_with_retry 2>/dev/null; then
    echo 'FAIL: pod_install_with_retry reported success after three failures' >&2
    exit 1
  fi
  [[ "$(wc -l <"$pod_calls" | tr -d ' ')" == 3 ]]
  [[ "$(sed -n 3p "$pod_calls")" == 'install' ]]
)

echo 'mobile build wrapper injects one required profile, rejects conflicts, honors OMI_MOBILE_BUILD_MODE, and guards phone builds'
