#!/usr/bin/env bash
# Read the original compiler flags from the annotated patch tag. A new patch
# commit must not change the store binary's Git SHA or build-number defines.
set -euo pipefail
platform="${1:?platform}"
[[ "$platform" == ios || "$platform" == android ]] || exit 2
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
if ! git cat-file -e "$base^{commit}" 2>/dev/null; then
  git fetch --no-tags origin "$base"
fi
# Check the entire range, including other merges since the store build.
# Shorebird also compares the binary and assets after compilation.
if ! git diff --quiet --no-renames "$base" HEAD -- ':(top)app' \
    ':(top,exclude,glob)app/lib/**/*.dart' ':(top,exclude)app/test' \
    ':(top,exclude)app/integration_test' ':(top,exclude)app/changelog' ':(top,exclude)app/docs'; then
  echo "Non-Dart mobile inputs changed since the base. Use a store build." >&2
  exit 1
fi
printf '%s\n' "--release-version=$version+$build --build-name=$version --build-number=$build --dart-define=OMI_SHOREBIRD=true $flags"
