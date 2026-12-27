#!/usr/bin/env bash
set -euo pipefail

platform="${1:?platform}"
version="${2:?version}"
build="${3:?build}"
shift 3
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ && "$build" =~ ^[1-9][0-9]*$ ]] || exit 2
args=()
case "$platform" in
  ios)
    # 3.44.9 aborts if a worker engine cannot load a patch (shorebirdtech/shorebird#3851).
    # The fallback to the base snapshot must ship in the store binary.
    flutter_version=1e52a892ab205ac8e6a0f3305efb206a2a08ff55 # Shorebird 3.50.2
    args+=("--export-options-plist=$HOME/export_options.plist")
    ;;
  android)
    flutter_version=3.44.5
    args+=(--artifact aab)
    ;;
  *) exit 2 ;;
esac
bash scripts/install_shorebird.sh
# Preserve the store binary's compiler flags for each patch. Patch identity
# comes from the running patch number and Shorebird's source revision.
printf 'Omi OTA base %s %s+%s %s\n' "$platform" "$version" "$build" "$*"
"$HOME/.shorebird/bin/shorebird" release "$platform" --flutter-version="$flutter_version" \
  --flavor prod --patch-signing --build-name="$version" --build-number="$build" \
  "${args[@]}" --dart-define=OMI_SHOREBIRD=true "$@"
