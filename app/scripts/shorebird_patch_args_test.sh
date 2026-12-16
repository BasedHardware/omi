#!/usr/bin/env bash
set -euo pipefail
script="$(cd "$(dirname "$0")" && pwd)/shorebird_patch_args.sh"
fixture="$(mktemp -d)"
trap 'rm -rf "$fixture"' EXIT
mkdir "$fixture/source"
cd "$fixture/source"
git init -q
commit() { git -c user.name=test -c user.email=test@example.org commit --allow-empty -qm fixture; }
tag() { git -c user.name=test -c user.email=test@example.org tag -a "$CM_TAG" -m "$1"; }
refuse() {
  if bash "$script" "$@" >/dev/null 2>&1; then
    echo "Unexpectedly accepted $CM_TAG for $*" >&2
    exit 1
  fi
}
commit
base="$(git rev-parse HEAD)"
flags="--dart-define=OMI_GIT_SHA=$base --dart-define=OMI_GIT_DIRTY=true --dart-define=OMI_BUILD_NUMBER=1111"
mkdir -p app/lib app/changelog
echo 'void main() {}' >app/lib/main.dart
echo '{}' >app/changelog/test.json
git add app
commit
good="$(git rev-parse HEAD)"
for platform in ios android; do
  export CM_TAG="v1.2.3+1111-r1-$platform-patch-cm"
  note="Omi OTA base $platform 1.2.3+1111 $flags"
  tag "$note"
  [[ "$(bash "$script" "$platform")" == "--release-version=1.2.3+1111 --build-name=1.2.3 --build-number=1111 --dart-define=OMI_SHOREBIRD=true $flags" ]]
  [[ "$(bash "$script" "$platform" --print-base-sha)" == "$base" ]]
  refuse "$platform" --print-base
  refuse "$platform" --print-base-sha extra
  CM_TAG="v1.2.3+1111-r2-$platform-patch-cm"
  tag "$note --allow-native-diffs"
  refuse "$platform"
  refuse "$platform" --print-base-sha
  CM_TAG="v1.2.3+1111-r3-$platform-patch-cm"
  tag "${note%1111}1112"
  refuse "$platform"
  CM_TAG="v1.2.3+1111-r4-$platform-patch-cm"
  git tag "$CM_TAG"
  refuse "$platform"
done
# Codemagic checks out tags at depth one. Fetching the base by SHA alone
# does not reconnect the shallow boundary, even if the object is present.
for platform in ios android; do
  CM_TAG="v1.2.3+1111-r1-$platform-patch-cm"
  clone="$fixture/clone-$platform"
  git -c advice.detachedHead=false clone -q --no-local --depth 1 --branch "$CM_TAG" "$fixture/source" "$clone"
  (
    cd "$clone"
    [[ "$(git rev-parse --is-shallow-repository)" == true ]]
    if [[ "$platform" == android ]]; then
      git fetch -q --depth 1 --no-tags origin "$base"
    fi
    [[ "$(bash "$script" "$platform" --print-base-sha)" == "$base" ]]
    git merge-base --is-ancestor "$base" HEAD
    [[ "$(git rev-parse HEAD)" == "$good" ]]
  )
done

CM_TAG=v1.2.3+1111-r1-ios-patch-cm
refuse android
CM_TAG=v1.2.3+1111-r1-mobile-patch-cm
refuse ios

# Each case starts from the store base plus a Dart change, adds one path, and
# tags the result for both platforms: "both", "ios", "android" or "none" says
# which patch builds may accept it.
revision=10
expect() {
  local allowed="$1" path="$2" platform
  git checkout -q -B "case-$revision" "$good"
  mkdir -p "$(dirname "$path")"
  echo changed >"$path"
  git add -A
  commit
  for platform in ios android; do
    CM_TAG="v1.2.3+1111-r$revision-$platform-patch-cm"
    tag "Omi OTA base $platform 1.2.3+1111 $flags"
    if [[ "$allowed" == both || "$allowed" == "$platform" ]]; then
      [[ "$(bash "$script" "$platform" --print-base-sha)" == "$base" ]] || {
        echo "Rejected $path for $platform" >&2
        exit 1
      }
    else
      refuse "$platform"
      refuse "$platform" --print-base-sha
    fi
  done
  revision=$((revision + 1))
}
expect both app/scripts/shorebird_patch_args.sh
expect both app/scripts/admit_android_source.sh
expect both app/scripts/build_provenance_dart_defines.sh
expect both app/scripts/mobile_release_identity.py
expect none app/scripts/install_shorebird.sh
expect none app/scripts/install_release_firebase_config.sh
expect none app/scripts/generate_ios_custom_config.sh
expect none app/scripts/tool.sh
expect both app/AGENTS.md
expect both app/README.md
expect both app/docs/notes.md
expect both app/web/index.html
expect both app/macos/Runner/Info.plist
expect both app/linux/CMakeLists.txt
expect both app/windows/runner/main.cpp
expect ios app/android/build.gradle
expect android app/ios/Podfile
expect none app/pubspec.yaml
expect none app/pubspec.lock
expect none app/assets/images/logo.png
expect none app/shorebird.yaml
expect none app/lib/l10n/app_en.arb
expect none app/setup/release-firebase/GoogleService-Info.plist
expect none app/packages/plugin/pubspec.yaml

# A main-based tag can sit farther from the store base.
git checkout -q -B longer "$good"
commit
commit
CM_TAG=v1.2.3+1111-r98-android-patch-cm
tag "Omi OTA base android 1.2.3+1111 $flags"
git -c advice.detachedHead=false clone -q --no-local --depth 1 --branch "$CM_TAG" . "$fixture/long"
(
  cd "$fixture/long"
  [[ "$(bash "$script" android --print-base-sha)" == "$base" ]]
  git merge-base --is-ancestor "$base" HEAD
)

# A base that exists but is not an ancestor of the patch cannot be spoofed.
git checkout -q -B unrelated "$base"
echo other >unrelated.txt
git add -A
commit
unrelated="$(git rev-parse HEAD)"
git checkout -q -B spoof "$good"
commit
for platform in ios android; do
  CM_TAG="v1.2.3+1111-r99-$platform-patch-cm"
  tag "Omi OTA base $platform 1.2.3+1111 ${flags/$base/$unrelated}"
  refuse "$platform"
  refuse "$platform" --print-base-sha
done
git -c advice.detachedHead=false clone -q --no-local --depth 1 --branch "$CM_TAG" . "$fixture/spoof"
(
  cd "$fixture/spoof"
  git fetch -q --no-tags origin "$unrelated"
  refuse android --print-base-sha
)
echo "Patch identity and rejection checks passed."
