#!/usr/bin/env bash
set -euo pipefail

SCRIPT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/build_provenance_dart_defines.sh"
chmod +x "$SCRIPT"

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

parse_defines() {
  local out="$1"
  sha="$(sed -n 's/^--dart-define=OMI_GIT_SHA=//p' "$out")"
  dirty="$(sed -n 's/^--dart-define=OMI_GIT_DIRTY=//p' "$out")"
  build="$(sed -n 's/^--dart-define=OMI_BUILD_NUMBER=//p' "$out")"
}

run_script() {
  env -u BUILD_NUMBER -u OMI_BUILD_NUMBER -u CM_TAG -u CM_BUILD_ID "$@" "$SCRIPT"
}

repo="$(mktemp -d "${TMPDIR:-/tmp}/omi-provenance-git.XXXXXX")"
nogit="$(mktemp -d "${TMPDIR:-/tmp}/omi-provenance-nogit.XXXXXX")"
trap 'rm -rf "$repo" "$nogit"' EXIT

git -C "$repo" init -q
git -C "$repo" config user.name test
git -C "$repo" config user.email test@example.com
git -C "$repo" config commit.gpgsign false
printf 'tracked\n' >"$repo/tracked.txt"
git -C "$repo" add tracked.txt
git -C "$repo" commit -q -m tracked
head_sha="$(git -C "$repo" rev-parse HEAD)"

# Clean tree
out="$(mktemp)"
(
  cd "$repo"
  run_script >"$out"
)
parse_defines "$out"
[[ "$sha" == "$head_sha" ]] || fail "clean tree SHA: got $sha want $head_sha"
[[ "$dirty" == "false" ]] || fail "clean tree should not be dirty"
[[ "$build" == "local" ]] || fail "clean tree default build: got $build"

# Untracked file only — must not mark dirty (Codemagic writes untracked files)
printf 'scratch\n' >"$repo/untracked.txt"
(
  cd "$repo"
  run_script >"$out"
)
parse_defines "$out"
[[ "$dirty" == "false" ]] || fail "untracked-only tree was marked dirty"
[[ "$sha" == "$head_sha" ]] || fail "untracked-only changed SHA"
rm -f "$repo/untracked.txt"

# Modified tracked file
printf 'changed\n' >"$repo/tracked.txt"
err="$(mktemp)"
(
  cd "$repo"
  run_script >"$out" 2>"$err"
)
parse_defines "$out"
[[ "$dirty" == "true" ]] || fail "modified tracked file was not dirty"
[[ "$sha" == "$head_sha" ]] || fail "dirty tree SHA should stay HEAD, got $sha"
if grep -q 'tracked files differ from HEAD' "$err"; then
  fail "non-Codemagic dirty run printed Codemagic file list"
fi

# Codemagic dirty log names the tracked file
(
  cd "$repo"
  env -u BUILD_NUMBER -u OMI_BUILD_NUMBER -u CM_TAG CM_BUILD_ID=cm-test "$SCRIPT" >"$out" 2>"$err"
)
grep -F 'build provenance: tracked files differ from HEAD:' "$err" >/dev/null \
  || fail "Codemagic dirty run did not print the file-list header"
grep -F 'tracked.txt' "$err" >/dev/null \
  || fail "Codemagic dirty run did not name tracked.txt"
git -C "$repo" checkout -q -- tracked.txt

# BUILD_NUMBER wins
(
  cd "$repo"
  env -u OMI_BUILD_NUMBER -u CM_TAG BUILD_NUMBER=1001 "$SCRIPT" >"$out"
)
parse_defines "$out"
[[ "$build" == "1001" ]] || fail "BUILD_NUMBER: got $build"

# OMI_BUILD_NUMBER when BUILD_NUMBER unset
(
  cd "$repo"
  env -u BUILD_NUMBER -u CM_TAG OMI_BUILD_NUMBER=7 "$SCRIPT" >"$out"
)
parse_defines "$out"
[[ "$build" == "7" ]] || fail "OMI_BUILD_NUMBER: got $build"

# CM_TAG with +N
(
  cd "$repo"
  env -u BUILD_NUMBER -u OMI_BUILD_NUMBER CM_TAG='v1.0.543+992-mobile-cm' "$SCRIPT" >"$out"
)
parse_defines "$out"
[[ "$build" == "992" ]] || fail "CM_TAG +N: got $build"

# A mobile-looking tag without +N is malformed and cannot fall through to local.
if (
  cd "$repo"
  env -u BUILD_NUMBER -u OMI_BUILD_NUMBER CM_TAG='v1.0.543-mobile-cm' "$SCRIPT" >"$out" 2>"$err"
); then
  fail "accepted mobile tag without a build number"
fi
grep -F "invalid mobile release tag" "$err" >/dev/null \
  || fail "mobile tag without build did not fail loudly"
grep -F -- '--__omi_build_provenance_failure__' "$out" >/dev/null \
  || fail "malformed mobile tag did not emit Flutter-failing marker"

# Platform-specific mobile tags are exact provenance inputs.
(
  cd "$repo"
  env -u BUILD_NUMBER -u OMI_BUILD_NUMBER OMI_RELEASE_PLATFORM=ios CM_TAG='v1.2.3+456-ios-cm' "$SCRIPT" >"$out"
)
parse_defines "$out"
[[ "$build" == "456" ]] || fail "iOS tag build: got $build"

if (
  cd "$repo"
  env -u BUILD_NUMBER -u OMI_BUILD_NUMBER CM_TAG='v1.2.3+0-ios-cm' "$SCRIPT" >"$out" 2>"$err"
); then
  fail "accepted zero mobile tag build"
fi
grep -F "invalid mobile release tag" "$err" >/dev/null \
  || fail "zero mobile tag did not fail loudly"
grep -F -- '--__omi_build_provenance_failure__' "$out" >/dev/null \
  || fail "failed provenance helper did not emit Flutter-failing marker"

if (
  cd "$repo"
  env -u BUILD_NUMBER -u OMI_BUILD_NUMBER OMI_RELEASE_PLATFORM=android CM_TAG='v1.2.3+456-ios-cm' "$SCRIPT" >"$out" 2>"$err"
); then
  fail "accepted wrong-platform mobile tag"
fi
grep -F "does not match" "$err" >/dev/null \
  || fail "wrong-platform tag did not fail loudly"

# android-prod-internal may name a Play-allocated code above the tag build.
(
  cd "$repo"
  env -u OMI_BUILD_NUMBER OMI_RELEASE_PLATFORM=android CM_TAG='v1.2.3+456-android-cm' \
    BUILD_NUMBER=459 OMI_PLAY_ALLOCATED_BUILD_NUMBER=459 "$SCRIPT" >"$out"
)
parse_defines "$out"
[[ "$build" == "459" ]] || fail "Play-allocated Android build: got $build"
for case in "ios 459 459" "android 459 460" "android 455 455" "android 459 "; do
  read -r platform number allocated <<<"$case"
  if (
    cd "$repo"
    env -u OMI_BUILD_NUMBER OMI_RELEASE_PLATFORM="$platform" CM_TAG='v1.2.3+456-mobile-cm' \
      BUILD_NUMBER="$number" OMI_PLAY_ALLOCATED_BUILD_NUMBER="${allocated:-}" "$SCRIPT" >"$out" 2>"$err"
  ); then
    fail "accepted build $number for $platform tag 456 (allocated '${allocated:-}')"
  fi
done

# A failed source identity must not be silently replaced by local provenance.
if (
  cd "$repo"
  env -u BUILD_NUMBER -u OMI_BUILD_NUMBER OMI_RELEASE_SOURCE_SHA="$(printf 'b%.0s' {1..40})" "$SCRIPT" >"$out" 2>"$err"
); then
  fail "accepted mismatched source identity"
fi
grep -F "does not match checked-out HEAD" "$err" >/dev/null \
  || fail "mismatched source identity did not fail loudly"

# checkout_release_source_pin.sh detached HEAD to the pin after main moved:
# CM_COMMIT is the cloned tip, recorded as OMI_RELEASE_PIN_CLONED_TIP.
git -C "$repo" commit -q --allow-empty -m tip
tip_sha="$(git -C "$repo" rev-parse HEAD)"
git -C "$repo" checkout -q --detach "$head_sha"
(
  cd "$repo"
  run_script CM_COMMIT="$tip_sha" OMI_RELEASE_SOURCE_SHA="$head_sha" OMI_RELEASE_PIN_CLONED_TIP="$tip_sha" >"$out"
)
parse_defines "$out"
[[ "$sha" == "$head_sha" ]] || fail "pinned checkout SHA: got $sha"
# Without the recorded tip, or with a pin that is not HEAD, the mismatch still fails.
for case_env in "OMI_RELEASE_SOURCE_SHA=$head_sha" \
  "OMI_RELEASE_PIN_CLONED_TIP=$tip_sha"; do
  if (
    cd "$repo"
    run_script CM_COMMIT="$tip_sha" "$case_env" >"$out" 2>"$err"
  ); then
    fail "accepted CM_COMMIT mismatch with only $case_env"
  fi
  grep -F "CM_COMMIT does not match checked-out HEAD" "$err" >/dev/null \
    || fail "CM_COMMIT mismatch with only $case_env did not fail loudly"
done
# A recorded tip that HEAD is not an ancestor of fails too.
git -C "$repo" checkout -q --detach "$tip_sha"
if (
  cd "$repo"
  run_script CM_COMMIT="$head_sha" OMI_RELEASE_SOURCE_SHA="$tip_sha" OMI_RELEASE_PIN_CLONED_TIP="$head_sha" >"$out" 2>"$err"
); then
  fail "accepted a pin that is not an ancestor of CM_COMMIT"
fi
git -C "$repo" checkout -q --detach "$head_sha"

# Whitespace in BUILD_NUMBER fails the build
if (
  cd "$repo"
  env -u OMI_BUILD_NUMBER -u CM_TAG BUILD_NUMBER='9 9' "$SCRIPT" >"$out" 2>"$err"
); then
  fail "accepted BUILD_NUMBER with whitespace"
fi
grep -F "invalid OMI_BUILD_NUMBER='9 9'" "$err" >/dev/null \
  || fail "whitespace BUILD_NUMBER did not fail loudly"

# Not a git repo
(
  cd "$nogit"
  run_script >"$out"
)
parse_defines "$out"
[[ "$sha" == "unknown" ]] || fail "non-git SHA: got $sha"
[[ "$dirty" == "false" ]] || fail "non-git dirty: got $dirty"
[[ "$build" == "local" ]] || fail "non-git build: got $build"

echo 'build_provenance_dart_defines.sh: clean, tracked-dirty, untracked-only, non-git, and build-number sources'
