#!/usr/bin/env bash
# Finish a checkout that actions/checkout started and could not complete.
# Retries the fetch and checkout with backoff inside RECOVERY_SECONDS, and
# succeeds only when HEAD is the requested commit and the tree is complete.
# macOS runners may run this with bash 3.2.
set -uo pipefail

ref="${CHECKOUT_REF:-}"
depth="${FETCH_DEPTH:-1}"
filter="${FETCH_FILTER:-}"
patterns="${SPARSE_PATTERNS:-}"
cone_mode="${SPARSE_CONE_MODE:-true}"
submodules="${SUBMODULES:-false}"
budget="${RECOVERY_SECONDS:-480}"

reject() {
  echo "::error::retrying-checkout: $1"
  exit 2
}

target_sha=""
branch=""
if [[ "$ref" =~ ^[0-9a-f]{40}$ ]]; then
  target_sha="$ref"
else
  branch="${ref#refs/heads/}"
  if [[ "$branch" == refs/* ]] || ! git check-ref-format --branch "$branch" >/dev/null 2>&1; then
    reject "ref must be a 40-hex commit SHA or a branch, got '${ref}'"
  fi
fi
[[ "$depth" =~ ^(0|[1-9][0-9]*)$ ]] || reject "fetch-depth must be a whole number, got '${depth}'"
[[ "$budget" =~ ^[1-9][0-9]*$ ]] || reject "recovery-seconds must be a positive whole number, got '${budget}'"
[[ "$cone_mode" =~ ^(true|false)$ ]] || reject "sparse-checkout-cone-mode must be true or false, got '${cone_mode}'"
[[ "$submodules" =~ ^(true|false|recursive)$ ]] || reject "submodules must be true, false or recursive, got '${submodules}'"

if [ "${1:-}" = --validate ]; then
  exit 0
fi

git_dir="$(git rev-parse --absolute-git-dir)" \
  || reject "actions/checkout left no repository to recover"

# actions/checkout makes every sparse checkout a blobless clone by default.
if [ -z "$filter" ] && [ -n "$patterns" ]; then
  filter=blob:none
fi

fetch_args=(--prune --no-recurse-submodules --no-tags)
if [ -n "$filter" ]; then
  fetch_args+=("--filter=$filter")
fi
if [ "$depth" != 0 ]; then
  fetch_args+=("--depth=$depth")
fi
fetch_args+=(origin)
if [ "$depth" = 0 ]; then
  fetch_args+=('+refs/heads/*:refs/remotes/origin/*' '+refs/tags/*:refs/tags/*')
elif [ -n "$branch" ]; then
  fetch_args+=("+refs/heads/${branch}:refs/remotes/origin/${branch}")
fi
# The SHA is its own refspec: a pull request or merge group commit is on no
# branch or tag.
if [ -n "$target_sha" ]; then
  fetch_args+=("$target_sha")
fi

materialize() {
  if [ -n "$patterns" ]; then
    if [ "$cone_mode" = true ]; then
      printf '%s\n' "$patterns" | sed '/^[[:space:]]*$/d' | git sparse-checkout set --cone --stdin || return 1
    else
      printf '%s\n' "$patterns" | sed '/^[[:space:]]*$/d' | git sparse-checkout set --no-cone --stdin || return 1
    fi
  fi
  if [ -n "$branch" ]; then
    git checkout --progress --force -B "$branch" "refs/remotes/origin/${branch}" || return 1
  else
    git checkout --progress --force --detach "$target_sha" || return 1
    [ "$(git rev-parse HEAD)" = "$target_sha" ] || return 1
  fi
  case "$submodules" in
    true) git submodule sync && git submodule update --init --force || return 1 ;;
    recursive) git submodule sync --recursive && git submodule update --init --force --recursive || return 1 ;;
  esac
  # --quiet exits 0 only for a complete tree; differences (1) and errors (>1)
  # both retry.
  git diff --quiet HEAD --
}

deadline=$(( SECONDS + budget ))
attempt=0
retry_delay=10
while :; do
  attempt=$(( attempt + 1 ))
  echo "::notice::checkout recovery attempt ${attempt}"
  # A killed checkout leaves locks that block every retry.
  rm -f "$git_dir/index.lock" "$git_dir/shallow.lock" "$git_dir/config.lock" \
    "$git_dir/HEAD.lock" "$git_dir/info/sparse-checkout.lock"
  # Checked on every attempt: a fetch that completed the history before its
  # checkout failed would make a repeated --unshallow fatal.
  unshallow=""
  if [ "$depth" = 0 ] && [ "$(git rev-parse --is-shallow-repository)" = true ]; then
    unshallow=--unshallow
  fi
  if git -c protocol.version=2 fetch ${unshallow:+"$unshallow"} "${fetch_args[@]}" && materialize; then
    exit 0
  fi
  remaining=$(( deadline - SECONDS ))
  if (( remaining <= 0 )); then
    break
  fi
  sleep_for=$retry_delay
  if (( sleep_for >= remaining )); then
    # Leave time for another attempt.
    sleep_for=$(( remaining / 2 ))
  fi
  if (( sleep_for < 1 )); then
    sleep_for=1
  fi
  echo "::warning::checkout attempt ${attempt} failed; ${remaining}s of recovery budget left, retrying in ${sleep_for}s"
  sleep "$sleep_for"
  retry_delay=$(( retry_delay * 2 ))
  if (( retry_delay > 60 )); then
    retry_delay=60
  fi
done
echo "::error::checkout still fails after ${attempt} attempts in ${SECONDS}s; see the git error above"
exit 1
