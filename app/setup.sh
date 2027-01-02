#!/bin/bash
#
# Set up the Omi Mobile Project(iOS/Android).
#
# Prerequisites (stable versions, use these or higher):
#
# Common for all developers:
# - Flutter SDK (v3.44.5)
# - Opus Codec: https://opus-codec.org
#
# For iOS Developers:
# - Xcode (v16.4)
# - CocoaPods (v1.16.2)
#
# For Android Developers:
# - Android Studio (Iguana | 2024.3)
# - Android SDK Platform (API 35)
# - JDK (v21)
# - Gradle (v8.10)
# - NDK (28.2.13676358)
#
# Usages:
# - $bash setup.sh ios
# - $bash setup.sh android

set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$APP_DIR/scripts/use_flutter.sh"
use_app_flutter "$APP_DIR"

echo "👋 Yo folks! Welcome to the OMI Mobile Project - We're hiring! Join us on Discord: http://discord.omi.me"
echo "Prerequisites (stable versions, use these or higher):"
echo ""
echo "Common for all developers:"
echo "- Flutter SDK (v3.44.5)"
echo "- Opus Codec: https://opus-codec.org"
echo ""
echo "For iOS Developers:"
echo "- Xcode (v16.4)"
echo "- CocoaPods (v1.16.2)"
echo ""
echo "For Android Developers:"
echo "- Android Studio (Iguana | 2024.3)"
echo "- Android SDK Platform (API 36)"
echo "- JDK (v21)"
echo "- Gradle (v8.10)"
echo "- NDK (28.2.13676358)"
echo ""
echo "Usages:"
echo "- bash setup.sh ios"
echo "- bash setup.sh android"
echo "- bash setup.sh ios beta   # explicit production-data dogfood build"
echo "- bash setup.sh android beta   # explicit production-data dogfood build"
echo "- OMI_MOBILE_BUILD_MODE=profile bash setup.sh ios   # AOT build that opens from the Home Screen without flutter run"
echo "- OMI_AUTH_CALLBACK_SCHEME=omi-preview bash setup.sh ios [beta]   # iOS dev/beta build with paired native + Dart callback scheme"
echo "- Production-profile iOS preview (coexists with App Store omi://): set AUTH_CALLBACK_SCHEME=omi-preview in ios/Flutter/Custom.xcconfig, then run:"
echo "    flutter run --flavor prod --dart-define=OMI_APP_PROFILE=production --dart-define=OMI_AUTH_CALLBACK_SCHEME=omi-preview"
echo ""

LOCAL_DEV_HOST="${OMI_DEV_HOST:-127.0.0.1}"
LOCAL_API_BASE_URL="${OMI_LOCAL_API_BASE_URL:-http://${LOCAL_DEV_HOST}:8000/}"
ANDROID_DEV_HOST="${OMI_ANDROID_DEV_HOST:-${OMI_DEV_HOST:-10.0.2.2}}"
ANDROID_LOCAL_API_BASE_URL="${OMI_LOCAL_API_BASE_URL:-http://${ANDROID_DEV_HOST}:8000/}"
BETA_API_BASE_URL="${OMI_BETA_API_BASE_URL:-https://api.omiapi.com/}"

# Maps OMI_MOBILE_BUILD_MODE (debug|profile|release, default debug) to the
# `flutter run` flag. Debug builds are JIT, and iOS 14+ only lets Flutter
# tooling start a JIT Dart VM on a physical device: FlutterEngine init returns
# nil, the storyboard FlutterViewController has no engine, and the first Swift
# plugin crashes on a nil registrar the moment the app is opened from the Home
# Screen with `flutter run` gone. profile/release builds are AOT and open on
# their own, at the cost of hot reload.
function mobile_build_mode_flag() {
  local mode="${OMI_MOBILE_BUILD_MODE:-debug}"
  case "$mode" in
    debug) ;;
    profile) echo "--profile" ;;
    release) echo "--release" ;;
    *)
      echo "ERROR: OMI_MOBILE_BUILD_MODE must be debug, profile, or release (got '${mode}')." >&2
      return 1
      ;;
  esac
}

# Printed when a dev debug build is about to land on a physical iPhone, so the
# "works under flutter run, dead from the Home Screen" symptom is explained
# before the developer walks away from the Mac with it.
function warn_ios_debug_build_untethered() {
  echo "⚠️  Installing a DEBUG build on a physical iPhone. iOS only lets Flutter tooling" >&2
  echo "   start a debug (JIT) Dart VM, so this build runs while flutter run is attached;" >&2
  echo "   opened from the Home Screen without it, it shows an engine-unavailable notice" >&2
  echo "   instead of running. For a build that opens on its own (no hot reload):" >&2
  echo "     OMI_MOBILE_BUILD_MODE=profile bash setup.sh ios" >&2
}

######################################
# Generate device suffix from hostname
function generate_device_suffix() {
  # Use hostname or a hash of it as suffix; a session harness (or two
  # checkouts on one host) can inject a unique per-session suffix instead.
  if [[ -n "${OMI_DEVICE_SUFFIX:-}" ]]; then
    echo "${OMI_DEVICE_SUFFIX}"
    return
  fi
  # Use hostname or a hash of it as suffix
  HOSTNAME=$(hostname -s | tr '[:upper:]' '[:lower:]' | tr -cd '[:alnum:]')
  echo "${HOSTNAME}"
}

######################################
# Validate and normalize custom iOS OAuth callback scheme
######################################
function normalize_auth_callback_scheme() {
  local raw="${1:-}"
  raw="${raw#"${raw%%[![:space:]]*}"}"
  raw="${raw%"${raw##*[![:space:]]}"}"
  if [[ -z "$raw" ]]; then
    return 0
  fi
  local normalized
  normalized=$(printf '%s' "$raw" | tr '[:upper:]' '[:lower:]')
  if [[ ! "$normalized" =~ ^[a-z][a-z0-9+.-]*$ ]]; then
    echo "ERROR: OMI_AUTH_CALLBACK_SCHEME='$raw' is not a valid custom URL scheme (expected ^[A-Za-z][A-Za-z0-9+.-]*$)." >&2
    return 1
  fi
  case "$normalized" in
    http|https|javascript|data|vbscript|file|blob|filesystem|about)
      echo "ERROR: OMI_AUTH_CALLBACK_SCHEME='$raw' is a forbidden redirect scheme." >&2
      return 1
      ;;
  esac
  echo "$normalized"
}

######################################
# Generate custom configs for iOS
######################################
function generate_ios_custom_config() {
  local config_name="${1:-Dev}"
  local default_scheme="omi-dev"
  if [[ "$config_name" == "Prod" ]]; then
    default_scheme="omi-beta"
  fi
  # Note: OMI_AUTH_CALLBACK_SCHEME pairs the native iOS CFBundleURLSchemes entry
  # in Custom.xcconfig with the Dart redirect URI passed via --dart-define.
  local env_scheme=""
  if [[ -n "${OMI_AUTH_CALLBACK_SCHEME:-}" ]]; then
    env_scheme=$(normalize_auth_callback_scheme "$OMI_AUTH_CALLBACK_SCHEME") || return 1
  fi
  local callback_scheme="${env_scheme:-${2:-$default_scheme}}"
  bash scripts/generate_ios_custom_config.sh "ios/Config/${config_name}/GoogleService-Info.plist" ios/Flutter

  if [[ "$config_name" == "Dev" ]]; then
    # Keep ordinary local builds installable beside the App Store build.
    local suffix
    suffix=$(generate_device_suffix)
    echo "APP_BUNDLE_IDENTIFIER=com.friend-app-with-wearable.ios12-${suffix}" >> ios/Flutter/Custom.xcconfig
    echo "AUTH_CALLBACK_SCHEME=${callback_scheme}" >> ios/Flutter/Custom.xcconfig
    # The prebuilt/placeholder GoogleService-Info.plist (setup_firebase) carries the
    # stock unsuffixed BUNDLE_ID. Firebase's native SDK validates that field against
    # the running app's actual bundle identifier at Firebase.initializeApp() and
    # refuses to start if they don't match. Runner/GoogleService-Info.plist is what
    # Xcode actually bundles (project.pbxproj references that path directly, not
    # Config/Dev/); patch both so on-disk copies stay consistent.
    local suffixed_bundle_id="com.friend-app-with-wearable.ios12-${suffix}"
    /usr/libexec/PlistBuddy -c "Set :BUNDLE_ID ${suffixed_bundle_id}" "ios/Config/${config_name}/GoogleService-Info.plist"
    /usr/libexec/PlistBuddy -c "Set :BUNDLE_ID ${suffixed_bundle_id}" ios/Runner/GoogleService-Info.plist
  else
    # Beta uses a distinct bundle/callback identity and must be provisioned
    # explicitly by the developer's Apple team.
    echo "APP_BUNDLE_IDENTIFIER=${OMI_MOBILE_BETA_BUNDLE_ID:-com.friend-app-with-wearable.ios12.beta}" >> ios/Flutter/Custom.xcconfig
    echo "AUTH_CALLBACK_SCHEME=${callback_scheme}" >> ios/Flutter/Custom.xcconfig
  fi
}

######################################
# Setup Firebase with prebuilt configs
######################################
function setup_firebase() {
  mkdir -p android/app/src/dev/ android/app/src/prod/ ios/Config/Dev/ ios/Config/Prod/ ios/Runner/
  cp lib/firebase_options_local.dart lib/firebase_options_dev.dart
  cp lib/firebase_options_local.dart lib/firebase_options_prod.dart
  cp setup/prebuilt/google-services-local.json android/app/src/dev/google-services.json
  cp setup/prebuilt/google-services-local.json android/app/src/prod/google-services.json
  cp setup/prebuilt/GoogleService-Info-Local.plist ios/Config/Dev/GoogleService-Info.plist
  cp setup/prebuilt/GoogleService-Info-Local.plist ios/Config/Prod/GoogleService-Info.plist
  cp setup/prebuilt/GoogleService-Info-Local.plist ios/Runner/GoogleService-Info.plist
}

##########################################
# Setup Firebase with Service Account Json
##########################################
function setup_firebase_with_service_account_ios() {
  dart pub global activate flutterfire_cli
  flutterfire config \
    --platforms=ios \
    --out=lib/firebase_options_prod.dart \
    --ios-bundle-id=${OMI_MOBILE_BETA_BUNDLE_ID:-com.friend-app-with-wearable.ios12.beta} \
    --ios-out=ios/Config/Prod/ \
    --service-account="$FIREBASE_SERVICE_ACCOUNT_KEY" \
    --project="based-hardware" \
    --ios-target="Runner" \
    --yes
}

function setup_firebase_with_service_account_android() {
  dart pub global activate flutterfire_cli
  flutterfire config \
    --platforms=android \
    --out=lib/firebase_options_prod.dart \
    --android-app-id=com.friend.ios \
    --android-out=android/app/src/prod/ \
    --service-account="$FIREBASE_SERVICE_ACCOUNT_KEY" \
    --project="based-hardware" \
    --yes
}

######################################
# Setup provisioning profile
######################################
function setup_provisioning_profile() {
    # Only install fastlane if it doesn't exist
    if ! command -v fastlane &> /dev/null; then
        echo "Installing fastlane..."
        brew install fastlane
    fi

    MATCH_PASSWORD=omi fastlane match development --readonly \
        --app_identifier com.friend-app-with-wearable.ios12.development \
        --git_url "git@github.com:BasedHardware/omi-community-certs.git"
}


#################
# Set up App .env
#################
function setup_app_env() {
  local profile="${1:-local_dev}"
  local configured_api_base_url="${2:-}"
  local env_file='.dev.env'
  local api_base_url="${configured_api_base_url:-$LOCAL_API_BASE_URL}"
  if [[ "$profile" == "mobile_beta" ]]; then
    env_file='.env'
    api_base_url="$BETA_API_BASE_URL"
  fi

  # Keep developer-owned settings and comments intact. These are the only keys
  # owned by setup, so update them in place and replace the file atomically.
  local temp_file source_file="/dev/null"
  if [[ -f "$env_file" ]]; then source_file="$env_file"; fi
  temp_file=$(mktemp "${env_file}.tmp.XXXXXX")
  if ! awk \
    -v api_base_url="$api_base_url" \
    'BEGIN { api_written = 0; web_auth_written = 0; custom_token_written = 0 }
     /^[[:space:]]*API_BASE_URL[[:space:]]*=/ {
       if (!api_written) { print "API_BASE_URL=" api_base_url; api_written = 1 }
       next
     }
     /^[[:space:]]*USE_WEB_AUTH[[:space:]]*=/ {
       if (!web_auth_written) { print "USE_WEB_AUTH=true"; web_auth_written = 1 }
       next
     }
     /^[[:space:]]*USE_AUTH_CUSTOM_TOKEN[[:space:]]*=/ {
       if (!custom_token_written) { print "USE_AUTH_CUSTOM_TOKEN=true"; custom_token_written = 1 }
       next
     }
     { print }
     END {
       if (!api_written) print "API_BASE_URL=" api_base_url
       if (!web_auth_written) print "USE_WEB_AUTH=true"
       if (!custom_token_written) print "USE_AUTH_CUSTOM_TOKEN=true"
     }' \
    "$source_file" 2>/dev/null >"$temp_file"; then
    rm -f "$temp_file"
    return 1
  fi
  if ! mv "$temp_file" "$env_file"; then
    rm -f "$temp_file"
    return 1
  fi
}

function validate_flutter_profile_arg() {
  local expected_profile="$1"
  shift
  local arg requested_profile profile_arg_count=0
  for arg in "$@"; do
    if [[ "$arg" == --dart-define=OMI_APP_PROFILE=* ]]; then
      profile_arg_count=$((profile_arg_count + 1))
      requested_profile="${arg#--dart-define=OMI_APP_PROFILE=}"
      if [[ "$requested_profile" != "$expected_profile" ]]; then
        echo "ERROR: this flavor requires OMI_APP_PROFILE=$expected_profile, got '$requested_profile'." >&2
        return 1
      fi
    fi
  done
  if [[ "$profile_arg_count" -gt 1 ]]; then
    echo "ERROR: pass OMI_APP_PROFILE only once; the wrapper supplies the required value." >&2
    return 1
  fi
}

function prepare_mobile_build_env() {
  local flavor="$1"
  local configured_api_base_url="${2:-}"
  local profile api_base_url
  case "$flavor" in
    dev)
      profile='local_dev'
      api_base_url="$LOCAL_API_BASE_URL"
      ;;
    prod)
      profile='mobile_beta'
      api_base_url="$BETA_API_BASE_URL"
      ;;
    *)
      echo "ERROR: unsupported mobile flavor '$flavor' (expected dev or prod)." >&2
      return 1
      ;;
  esac
  if [[ "$flavor" == 'dev' && -n "$configured_api_base_url" ]]; then
    api_base_url="$configured_api_base_url"
  fi
  setup_app_env "$profile" "$api_base_url" || return 1
  scripts/validate_mobile_build_config.sh --flavor "$flavor" --profile "$profile" || return 1
}

# Bake git SHA + build number into the binary. Missing dart-defines become
# 'unknown' in Dart; local dirty trees get OMI_GIT_DIRTY=true.
# Prints one --dart-define per line. Bash 3.2 (macOS /bin/bash) has no namerefs.
function build_provenance_define_lines() {
  local script_dir script
  script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  script="$script_dir/scripts/build_provenance_dart_defines.sh"
  if [[ -x "$script" ]]; then
    "$script"
  fi
}

# #######################
# Set up Android Keystore
# #######################
function setup_keystore_android() {
  cp setup/prebuilt/key.properties android/
}

# #####
# Build
# #####
function run_build_android() {
  local flavor="${1:-dev}"
  local profile='local_dev'
  local api_base_url="$ANDROID_LOCAL_API_BASE_URL"
  local emulator_host="$ANDROID_DEV_HOST"
  case "$flavor" in
    dev) ;;
    prod)
      profile='mobile_beta'
      api_base_url="$BETA_API_BASE_URL"
      emulator_host=''
      ;;
    *)
      echo "ERROR: unsupported mobile flavor '$flavor' (expected dev or prod)." >&2
      return 1
      ;;
  esac
  prepare_mobile_build_env "$flavor" "$api_base_url"
  local mode_flag
  mode_flag=$(mobile_build_mode_flag) || return 1
  local flutter_args=(
    --flavor "$flavor"
    "--dart-define=OMI_APP_PROFILE=$profile"
    "--dart-define=OMI_API_BASE_URL=$api_base_url"
  )
  if [[ -n "$emulator_host" ]]; then
    flutter_args+=("--dart-define=OMI_FIREBASE_AUTH_EMULATOR_HOST=$emulator_host")
  fi
  if [[ -n "$mode_flag" ]]; then
    flutter_args+=("$mode_flag")
  fi
  local provenance_def
  while IFS= read -r provenance_def; do
    [[ -n "$provenance_def" ]] && flutter_args+=("$provenance_def")
  done < <(build_provenance_define_lines)
  # Note: OMI_AUTH_CALLBACK_SCHEME is iOS-only (paired with iOS Custom.xcconfig to
  # resolve App Store app scheme collisions). Android intent-filters use static
  # flavor schemes (omi-dev/omi-beta) and do not take dynamic scheme defines.
  flutter pub get \
    && dart run build_runner build \
    && flutter run "${flutter_args[@]}"
}

# #####################################
# iOS prerequisite and device selection
# #####################################

# True if $1 (a dotted version, e.g. "16.4") is >= $2. Relies on `sort -V`,
# which Apple's /usr/bin/sort on macOS supports (verified; this is iOS-only
# tooling, so a non-macOS sort is not a concern).
function _version_at_least() {
  local have="$1" want="$2"
  [ "$(printf '%s\n%s\n' "$want" "$have" | sort -V | head -n1)" = "$want" ]
}

# Named checks with remedies, matching the harness's own pattern
# (scripts/dev-harness's `Cannot start; missing prerequisites:` block) instead
# of letting a missing/outdated tool surface as a confusing downstream failure
# several minutes into a build.
function check_ios_prerequisites() {
  local missing=()

  local flutter_version
  flutter_version=$(flutter --version 2>/dev/null | grep -oE '^Flutter [0-9]+\.[0-9]+\.[0-9]+' | awk '{print $2}')
  if [[ -z "$flutter_version" ]]; then
    missing+=("Flutter SDK (v3.44.5 or later) — install from https://docs.flutter.dev/get-started/install")
  elif ! _version_at_least "$flutter_version" "3.44.5"; then
    missing+=("Flutter ${flutter_version} found, but v3.44.5 or later is required — run: flutter upgrade")
  fi

  if ! command -v xcodebuild &>/dev/null; then
    missing+=("Xcode (v16.4 or later) — install from the App Store, then run: sudo xcode-select --switch /Applications/Xcode.app")
  else
    local xcode_version
    xcode_version=$(xcodebuild -version 2>/dev/null | awk '/^Xcode/ {print $2; exit}')
    if [[ -z "$xcode_version" ]]; then
      # xcodebuild is on PATH but produced no version line — an unaccepted
      # license or missing components, not a real "Xcode is fine" signal.
      # Left unchecked, this passes the gate silently and surfaces as a
      # confusing failure deep into the build, exactly what this check exists
      # to prevent.
      missing+=("xcodebuild is on PATH but not usable (license not accepted or components missing) — run: sudo xcodebuild -license accept && sudo xcodebuild -runFirstLaunch")
    elif ! _version_at_least "$xcode_version" "16.4"; then
      missing+=("Xcode ${xcode_version} found, but v16.4 or later is required — update via the App Store")
    fi
  fi

  if ! command -v pod &>/dev/null; then
    missing+=("CocoaPods (v1.16.2 or later) — install with: sudo gem install cocoapods")
  else
    local pod_version
    pod_version=$(pod --version 2>/dev/null)
    if [[ -n "$pod_version" ]] && ! _version_at_least "$pod_version" "1.16.2"; then
      missing+=("CocoaPods ${pod_version} found, but v1.16.2 or later is required — update with: brew upgrade cocoapods (Homebrew) or sudo gem install cocoapods (gem)")
    fi
  fi

  if ! command -v jq &>/dev/null; then
    missing+=("jq (used to select an iOS build destination) — install with: brew install jq")
  fi

  if [[ "${#missing[@]}" -gt 0 ]]; then
    echo "❌ Cannot build for iOS; missing prerequisites:" >&2
    local item
    for item in "${missing[@]}"; do
      echo "   - ${item}" >&2
    done
    return 1
  fi
}

# Picks the iOS destination `flutter run -d` should target, instead of leaving
# Flutter to fall back to whatever else it finds (macOS desktop, on a machine
# with no simulator runtime and only a wirelessly-paired phone visible) and
# reporting an error about a platform the developer never asked for.
function select_ios_device() {
  local devices_json
  devices_json=$(flutter devices --machine 2>/dev/null) || {
    echo "❌ Could not query connected devices (flutter devices --machine failed)." >&2
    return 1
  }

  local ios_devices
  ios_devices=$(echo "$devices_json" | jq -c '[.[] | select(.targetPlatform == "ios")]')
  local count
  count=$(echo "$ios_devices" | jq 'length')

  # Explicit non-interactive selection (mobile-session harnesses, CI, nested
  # agents): pin the exact device id instead of enumerating and prompting.
  # Fails precisely when the pinned device is absent rather than falling back
  # to another destination.
  local pinned="${OMI_IOS_DEVICE_ID:-}"
  if [[ -n "$pinned" ]]; then
    if echo "$ios_devices" | jq -e --arg id "$pinned" 'any(.[]; .id == $id)' >/dev/null; then
      echo "$pinned"
      return 0
    fi
    echo "❌ OMI_IOS_DEVICE_ID='$pinned' matches no connected iOS device or simulator." >&2
    echo "   Available: $(echo "$ios_devices" | jq -r 'map("\(.id) \(.name)") | join(", ")')" >&2
    return 1
  fi

  if [[ "$count" -eq 0 ]]; then
    echo "❌ No iOS device or simulator found." >&2
    echo "   Boot a simulator (open -a Simulator) or connect a physical device, then retry." >&2
    return 1
  fi

  if [[ "$count" -eq 1 ]]; then
    echo "$ios_devices" | jq -r '.[0].id'
    return 0
  fi

  echo "⚠️  Multiple iOS destinations found. Choose one:" >&2
  local i=0 line
  while IFS= read -r line; do
    i=$((i + 1))
    echo "   $i) $line" >&2
  done < <(echo "$ios_devices" | jq -r '.[] | "\(.name) (\(.id))"')

  # Never block on read without a TTY, or a non-interactive run (CI, nested
  # automation) hangs indefinitely instead of failing with a usable message.
  if [[ ! -t 0 ]]; then
    echo "   ❌ No terminal available to choose a device." >&2
    echo "      Disconnect the extras, or boot only the simulator you want, and re-run." >&2
    return 1
  fi

  local choice
  read -rp "   Enter number [1-${count}]: " choice
  if [[ "$choice" =~ ^[0-9]+$ ]] && [ "$choice" -ge 1 ] && [ "$choice" -le "$count" ]; then
    echo "$ios_devices" | jq -r ".[$((choice - 1))].id"
    return 0
  fi
  echo "❌ Invalid selection." >&2
  return 1
}

# True if $1 is the id of a physical iOS device rather than a simulator, per
# `flutter devices --machine`'s own "emulator" field.
function _ios_device_is_physical() {
  local device_id="$1"
  local devices_json
  devices_json=$(flutter devices --machine 2>/dev/null) || return 1
  local emulator
  emulator=$(echo "$devices_json" | jq -r --arg id "$device_id" '.[] | select(.id == $id) | .emulator')
  [[ "$emulator" == "false" ]]
}

# The CocoaPods CDN fails transiently ("Error in the HTTP2 framing layer"). Retry, and after the
# first failure drop --repo-update: the local specs repo can already resolve this Podfile.lock.
function pod_install_with_retry() {
  local attempt
  for attempt in 1 2 3; do
    if [[ "$attempt" == 1 ]]; then
      pod install --repo-update && return 0
    else
      pod install && return 0
    fi
    echo "⚠️  pod install failed (attempt $attempt of 3)." >&2
    [[ "$attempt" == 3 ]] || sleep "${OMI_POD_RETRY_DELAY_S:-5}"
  done
  return 1
}

# This Mac's address on the local network, for a phone to reach the local stack.
function detect_mac_lan_host() {
  local iface addr
  for iface in en0 en1; do
    addr=$(ipconfig getifaddr "$iface" 2>/dev/null || true)
    if [[ -n "$addr" ]]; then
      echo "$addr"
      return 0
    fi
  done
  return 1
}

# A phone build against the local stack only works if the stack answers at the address baked into
# the build. Probe it from this Mac, so a stack started without OMI_DEV_HOST (loopback only) fails
# here instead of producing an app that hangs on its loading screen. This proves the Mac reaches it,
# not the phone (a phone on another network still cannot).
function check_local_stack_reachable() {
  local host="$1" api_base_url="$2"
  if [[ "${OMI_SKIP_LOCAL_STACK_CHECK:-}" == 1 ]]; then
    return 0
  fi
  local auth_port="${OMI_FIREBASE_AUTH_EMULATOR_PORT:-9099}"
  if ! curl -s -o /dev/null --max-time 3 "$api_base_url" \
    || ! curl -s -o /dev/null --max-time 3 "http://${host}:${auth_port}/"; then
    echo "❌ The local stack does not answer (backend ${api_base_url}, Auth emulator ${host}:${auth_port})." >&2
    echo "   Start it for a phone with: OMI_DEV_HOST=${host} make dev-up" >&2
    echo "   (without OMI_DEV_HOST it listens on loopback only). OMI_SKIP_LOCAL_STACK_CHECK=1 builds anyway." >&2
    return 1
  fi
}

# #########
# Build iOS
# #########
function run_build_ios() {
  local flavor="${1:-dev}"
  shift || true
  local profile='local_dev'
  local api_base_url="$LOCAL_API_BASE_URL"
  case "$flavor" in
    dev) ;;
    prod)
      profile='mobile_beta'
      api_base_url="$BETA_API_BASE_URL"
      ;;
    *)
      echo "ERROR: unsupported mobile flavor '$flavor' (expected dev or prod)." >&2
      return 1
      ;;
  esac
  validate_flutter_profile_arg "$profile" "$@" || return 1
  prepare_mobile_build_env "$flavor" "$api_base_url" || return 1
  local flutter_args=("--dart-define=OMI_APP_PROFILE=$profile")
  local arg
  for arg in "$@"; do
    # The wrapper owns this invariant and injects exactly one profile define.
    if [[ "$arg" == --dart-define=OMI_APP_PROFILE=* ]]; then
      continue
    fi
    flutter_args+=("$arg")
  done
  check_ios_prerequisites || return 1
  local mode_flag
  mode_flag=$(mobile_build_mode_flag) || return 1
  if [[ -n "$mode_flag" ]]; then
    flutter_args+=("$mode_flag")
  fi
  local provenance_def
  while IFS= read -r provenance_def; do
    [[ -n "$provenance_def" ]] && flutter_args+=("$provenance_def")
  done < <(build_provenance_define_lines)
  if [[ -n "${OMI_AUTH_CALLBACK_SCHEME:-}" ]]; then
    local normalized_callback_scheme
    normalized_callback_scheme=$(normalize_auth_callback_scheme "$OMI_AUTH_CALLBACK_SCHEME") || return 1
    if [[ -n "$normalized_callback_scheme" ]]; then
      local has_callback_define=0
      for arg in "${flutter_args[@]}"; do
        if [[ "$arg" == --dart-define=OMI_AUTH_CALLBACK_SCHEME=* ]]; then
          has_callback_define=1
          break
        fi
      done
      if [[ $has_callback_define -eq 0 ]]; then
        flutter_args+=("--dart-define=OMI_AUTH_CALLBACK_SCHEME=${normalized_callback_scheme}")
      fi
    fi
  fi
  local device_id
  device_id=$(select_ios_device) || return 1
  local physical_device=0
  if _ios_device_is_physical "$device_id"; then
    physical_device=1
  fi
  if [[ "$flavor" == "dev" && "$physical_device" == 1 ]]; then
    # 127.0.0.1 on the phone is the phone itself: use this Mac's LAN address when none is set.
    local device_host="${OMI_DEV_HOST:-}"
    if [[ -z "$device_host" ]] && device_host=$(detect_mac_lan_host); then
      echo "ℹ️  Physical device and OMI_DEV_HOST unset: building against this Mac at ${device_host}." >&2
    fi
    case "$device_host" in
      "" | 127.* | localhost | ::1)
        echo "❌ A physical device cannot reach a local stack at '${device_host:-127.0.0.1}'." >&2
        echo "   Set OMI_DEV_HOST to this Mac's LAN or Tailscale address for both setup.sh and make dev-up." >&2
        return 1
        ;;
    esac
    # Only the build's defines change; app/.dev.env stays loopback for hermetic tests
    # (Env.apiBaseUrl prefers the define).
    local api_base_url="${OMI_LOCAL_API_BASE_URL:-http://${device_host}:8000/}"
    check_local_stack_reachable "$device_host" "$api_base_url" || return 1
    local rewritten=()
    for arg in "${flutter_args[@]}"; do
      case "$arg" in
        --dart-define=OMI_API_BASE_URL=* | --dart-define=OMI_FIREBASE_AUTH_EMULATOR_HOST=*) ;;
        *) rewritten+=("$arg") ;;
      esac
    done
    flutter_args=("${rewritten[@]}"
      "--dart-define=OMI_API_BASE_URL=$api_base_url"
      "--dart-define=OMI_FIREBASE_AUTH_EMULATOR_HOST=$device_host")
  fi
  if [[ "$flavor" == "dev" && -z "$mode_flag" && "$physical_device" == 1 ]]; then
    warn_ios_debug_build_untethered
  fi
  flutter pub get \
    && pushd ios && pod_install_with_retry && popd \
    && dart run build_runner build \
    && flutter run --flavor "$flavor" -d "$device_id" "${flutter_args[@]}"
}


if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
case "${1}" in
  ios)
    if [[ "${2:-}" == "beta" ]]; then
      if [[ -z "${FIREBASE_SERVICE_ACCOUNT_KEY:-}" ]]; then
        echo "ios beta requires FIREBASE_SERVICE_ACCOUNT_KEY so the production Firebase app config can be generated." >&2
        exit 1
      fi
      prepare_mobile_build_env prod \
        && setup_firebase \
        && setup_firebase_with_service_account_ios \
        && generate_ios_custom_config Prod \
        && run_build_ios prod --dart-define=OMI_APP_PROFILE=mobile_beta
    else
      prepare_mobile_build_env dev \
        && setup_firebase \
        && bash scripts/generate_ios_dev_info_plist.sh \
        && generate_ios_custom_config Dev \
        && run_build_ios dev \
          --dart-define=OMI_API_BASE_URL="$LOCAL_API_BASE_URL" \
          --dart-define=OMI_FIREBASE_AUTH_EMULATOR_HOST="$LOCAL_DEV_HOST"
    fi
    ;;
  android)
    if [[ "${2:-}" == "beta" ]]; then
      if [[ -z "${FIREBASE_SERVICE_ACCOUNT_KEY:-}" ]]; then
        echo "android beta requires FIREBASE_SERVICE_ACCOUNT_KEY so the production Firebase app config can be generated." >&2
        exit 1
      fi
      prepare_mobile_build_env prod \
        && setup_keystore_android \
        && setup_firebase \
        && setup_firebase_with_service_account_android \
        && run_build_android prod
    else
      prepare_mobile_build_env dev \
        && setup_keystore_android \
        && setup_firebase \
        && run_build_android dev
    fi
    ;;
  *)
    echo "Unexpected platform '${1}'" >&2
    exit 1
    ;;
esac
fi
