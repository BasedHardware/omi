#!/usr/bin/env bash
# Shared admission boundary for Android full releases and production OTA patches.
set -euo pipefail

# Production OTA patches add the store binary's source as a second argument;
# that admits a release/ota-* hotfix source. Full releases pass one argument.
if [[ $# != 1 && $# != 2 ]]; then
  echo 'Usage: admit_android_source.sh <exact-source-sha> [<patch-base-sha>]' >&2
  exit 2
fi
ANDROID_ADMISSION_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ANDROID_ADMISSION_SOURCE="$1"
ANDROID_ADMISSION_PATCH_ARGS=()
if [[ $# == 2 ]]; then
  ANDROID_ADMISSION_PATCH_ARGS=(--patch-base "$2")
fi
if [[ "$(git -C "$ANDROID_ADMISSION_ROOT" rev-parse HEAD)" != "$ANDROID_ADMISSION_SOURCE" ]]; then
  echo 'Android admission source must equal the checked-out commit.' >&2
  exit 1
fi
ANDROID_ADMISSION_PROOF="$(mktemp)"
trap 'rm -f "$ANDROID_ADMISSION_PROOF"' EXIT
python3 "$ANDROID_ADMISSION_ROOT/.github/scripts/collect_mobile_release_admission.py" \
  --platform android --sha "$ANDROID_ADMISSION_SOURCE" \
  --repository "${GITHUB_REPOSITORY:-BasedHardware/omi}" \
  --token "${GITHUB_TOKEN:-}" --output "$ANDROID_ADMISSION_PROOF" \
  ${ANDROID_ADMISSION_PATCH_ARGS[@]+"${ANDROID_ADMISSION_PATCH_ARGS[@]}"}
python3 "$ANDROID_ADMISSION_ROOT/.github/scripts/verify_mobile_release_admission.py" \
  --platform android --sha "$ANDROID_ADMISSION_SOURCE" \
  --repository "${GITHUB_REPOSITORY:-BasedHardware/omi}" \
  --proof "$ANDROID_ADMISSION_PROOF" \
  ${ANDROID_ADMISSION_PATCH_ARGS[@]+"${ANDROID_ADMISSION_PATCH_ARGS[@]}"}
