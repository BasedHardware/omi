#!/usr/bin/env bash
# Read the original compiler flags from the annotated patch tag. A new patch
# commit must not change the store binary's Git SHA or build-number defines.
# With --print-base-sha, run the same checks and print only the store build's
# source SHA, which patch admission uses to prove a release/ota-* hotfix.
set -euo pipefail
platform="${1:?platform}"
[[ "$platform" == ios || "$platform" == android ]] || exit 2
mode="${2:-args}"
[[ $# -le 2 && ( "$mode" == args || "$mode" == --print-base-sha ) ]] || exit 2
pattern="^v([0-9]+\\.[0-9]+\\.[0-9]+)\\+([1-9][0-9]{0,9})-r[1-9][0-9]*-$platform-patch-cm$"
if [[ ! "${CM_TAG:?missing patch tag}" =~ $pattern ]]; then
  echo "Expected vX.Y.Z+BUILD-rN-$platform-patch-cm" >&2
  exit 2
fi
version="${BASH_REMATCH[1]}"
build="${BASH_REMATCH[2]}"
((build <= 2100000000)) || exit 2
ref="refs/tags/$CM_TAG"
[[ "$(git cat-file -t "$ref")" == tag && "$(git rev-parse "$ref^{commit}")" == "$(git rev-parse HEAD)" ]] || exit 1
note="$(git for-each-ref --format='%(contents:subject)' "$ref")"
prefix="Omi OTA base $platform $version+$build "
flags="${note#"$prefix"}"
pattern='^--dart-define=OMI_GIT_SHA=([a-f0-9]{40}) --dart-define=OMI_GIT_DIRTY=(true|false) --dart-define=OMI_BUILD_NUMBER=([0-9]+)$'
if [[ "$flags" == "$note" || ! "$flags" =~ $pattern || "${BASH_REMATCH[3]}" != "$build" ]]; then
  echo "Use the exact Omi OTA base line from the matching store build as the tag subject" >&2
  exit 2
fi
base="${BASH_REMATCH[1]}"
# Codemagic clones tags at depth one. Fetching just the base object leaves
# HEAD disconnected. A release/ota-* candidate needs exactly one parent.
if ! git merge-base --is-ancestor "$base" HEAD 2>/dev/null &&
    [[ "$(git rev-parse --is-shallow-repository)" == true ]]; then
  tip="$(git rev-parse HEAD)"
  git fetch --no-tags --deepen=1 origin "$tip"
  # A patch on main can span several merges.
  if ! git merge-base --is-ancestor "$base" HEAD 2>/dev/null &&
      [[ "$(git rev-parse --is-shallow-repository)" == true ]]; then
    git fetch --no-tags --unshallow origin "$tip"
  fi
fi
# The patch must descend from the store build, or the diff below proves nothing.
if ! git merge-base --is-ancestor "$base" HEAD; then
  echo "The store build's source is not an ancestor of this patch." >&2
  exit 1
fi
if [[ "$platform" == ios ]]; then other=android; else other=ios; fi
# Check the entire range, including other merges since the store build.
# Only inputs that cannot reach this platform's binary are exempt: Dart code,
# tests, docs, release tooling the patch build only validates with or never
# runs, desktop/web targets and the other platform's native project. Other
# app/scripts (toolchain, Firebase and iOS config, env checks), pubspec,
# assets, packages, ARB files, setup/ and this platform's native project stay
# guarded. Shorebird also compares the binary after compilation.
if ! git diff --quiet --no-renames "$base" HEAD -- ':(top)app' \
    ':(top,exclude,glob)app/lib/**/*.dart' ':(top,exclude)app/test' \
    ':(top,exclude)app/integration_test' ':(top,exclude)app/changelog' ':(top,exclude)app/docs' \
    ':(top,exclude,glob)app/scripts/shorebird_patch_args*.sh' ':(top,exclude)app/scripts/admit_android_source.sh' \
    ':(top,exclude,glob)app/scripts/build_provenance_dart_defines*.sh' ':(top,exclude,glob)app/scripts/mobile_*.py' \
    ':(top,exclude)app/AGENTS.md' \
    ':(top,exclude,glob)app/README*' ':(top,exclude)app/macos' ':(top,exclude)app/linux' \
    ':(top,exclude)app/windows' ':(top,exclude)app/web' ":(top,exclude)app/$other"; then
  echo "Non-Dart $platform inputs changed since the base. Use a store build." >&2
  exit 1
fi
if [[ "$mode" == --print-base-sha ]]; then
  printf '%s\n' "$base"
  exit 0
fi
printf '%s\n' "--release-version=$version+$build --build-name=$version --build-number=$build --dart-define=OMI_SHOREBIRD=true $flags"
