#!/usr/bin/env bash
set -euo pipefail
script="$(cd "$(dirname "$0")" && pwd)/shorebird_patch_args.sh"
fixture="$(mktemp -d)"
trap 'rm -rf "$fixture"' EXIT
cd "$fixture"
git init -q
commit() { git -c user.name=test -c user.email=test@example.org commit --allow-empty -qm fixture; }
tag() { git -c user.name=test -c user.email=test@example.org tag -a "$CM_TAG" -m "$1"; }
refuse() {
  if bash "$script" "$1" >/dev/null 2>&1; then
    echo "Unexpectedly accepted $CM_TAG for $1" >&2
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
for platform in ios android; do
  export CM_TAG="v1.2.3+1111-r1-$platform-patch-cm"
  note="Omi OTA base $platform 1.2.3+1111 $flags"
  tag "$note"
  [[ "$(bash "$script" "$platform")" == "--release-version=1.2.3+1111 --build-name=1.2.3 --build-number=1111 --dart-define=OMI_SHOREBIRD=true $flags" ]]
  CM_TAG="v1.2.3+1111-r2-$platform-patch-cm"
  tag "$note --allow-native-diffs"
  refuse "$platform"
  CM_TAG="v1.2.3+1111-r3-$platform-patch-cm"
  tag "${note%1111}1112"
  refuse "$platform"
  CM_TAG="v1.2.3+1111-r4-$platform-patch-cm"
  git tag "$CM_TAG"
  refuse "$platform"
done
CM_TAG=v1.2.3+1111-r1-ios-patch-cm
refuse android
mkdir -p app/android
echo changed >app/android/build.gradle
git add app
commit
refuse ios
CM_TAG=v1.2.3+1111-r5-android-patch-cm
tag "$note"
refuse android
CM_TAG=v1.2.3+1111-r1-mobile-patch-cm
refuse ios
echo "Patch identity and rejection checks passed."
