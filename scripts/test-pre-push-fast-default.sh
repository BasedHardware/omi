#!/usr/bin/env bash
set -euo pipefail

# The default push runs the fast gate (<60 s): changed-file formatters, diff
# whitespace, the deployment concurrency policy, the manifest's fast tier and at
# most 10 changed backend test files under a 30 s budget. OMI_PREPUSH_FULL=1
# restores the full legacy gate. This runs the real scripts/pre-push against
# stub interpreters and records what each mode invokes.

GIT_LOCAL_ENV_VARS="$(git rev-parse --local-env-vars)"
for git_env_var in $GIT_LOCAL_ENV_VARS GIT_NAMESPACE; do
  unset "$git_env_var"
done
unset GIT_LOCAL_ENV_VARS git_env_var
unset OMI_PREPUSH_FULL OMI_PREFLIGHT_ALL PRE_PUSH_PREFLIGHT_ALL PRE_PUSH_SKIP_BACKEND_UNIT_TESTS PRE_PUSH_SKIP_PR_PREFLIGHT

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/omi-pre-push-fast.XXXXXX")"
cleanup() { rm -rf "$WORK"; }
trap cleanup EXIT

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

# A fresh fixture repository has no hooks installed, so no hook override is needed.
fixture_git() {
  git -c user.name=fixture -c user.email=fixture@example.com -c init.defaultBranch=main \
    -c commit.gpgsign=false "$@"
}

LOG="$WORK/calls.log"
export STUB_LOG="$LOG"

# Every interpreter and helper the hook calls logs its argv. The CI-verified
# lookup reports "not verified" so the gate runs; the budget runner (-c) records
# how many backend test files it was handed and returns STUB_BUDGET_STATUS.
cat > "$WORK/stub-python" <<'STUB'
#!/usr/bin/env bash
printf 'python %s\n' "$*" >> "$STUB_LOG"
case "${1:-}" in
  scripts/pre_push_ci_verified.py) exit 1 ;;
  backend/scripts/people_generation_inventory.py) exit "${STUB_AUDIT_STATUS:-0}" ;;
  -c)
    printf 'budget %s files=%s\n' "$3 ${*:4}" "$(wc -l < "$BACKEND_UNIT_TEST_FILE_LIST" | tr -d ' ')" >> "$STUB_LOG"
    exit "${STUB_BUDGET_STATUS:-0}"
    ;;
esac
for arg in "$@"; do
  case "$prev" in --output|--reason-output|--focused-output) : > "$arg" ;; esac
  prev="$arg"
done
exit 0
STUB
chmod +x "$WORK/stub-python"

REPO="$WORK/repo"
fixture_git init -q "$REPO"
mkdir -p "$REPO/scripts/dev-harness" "$REPO/backend/scripts" "$REPO/backend/tests/unit" \
  "$REPO/desktop/macos/scripts"
cp "$ROOT/scripts/pre-push" "$ROOT/scripts/pre-push-diff-base" "$ROOT/scripts/changed-files" "$REPO/scripts/"
cat > "$REPO/scripts/dev-harness/_resolve_python.sh" <<STUB
dev_harness_python() { printf '%s\n' "$WORK/stub-python"; }
dev_harness_canonical_python() { printf '%s\n' "$WORK/stub-python"; }
STUB
for helper in scripts/pr-preflight scripts/backend-python-format backend/scripts/needs-typecheck.sh \
  desktop/macos/scripts/check-gauntlet-evidence-at-head.sh; do
  cat > "$REPO/$helper" <<'STUB'
#!/usr/bin/env bash
printf '%s %s\n' "$0" "$*" >> "$STUB_LOG"
case "$0" in *needs-typecheck.sh) exit 1 ;; esac
exit 0
STUB
  chmod +x "$REPO/$helper"
done
echo base > "$REPO/README.md"
fixture_git -C "$REPO" add -A
fixture_git -C "$REPO" commit -qm base
fixture_git -C "$REPO" remote add origin "$WORK/origin.git"
fixture_git -C "$REPO" update-ref refs/remotes/origin/main HEAD
fixture_git -C "$REPO" checkout -qb change

i=0
while [ "$i" -lt 12 ]; do
  printf 'def test_%s():\n    pass\n' "$i" > "$REPO/backend/tests/unit/test_fast_$i.py"
  i=$((i + 1))
done
mkdir -p "$REPO/backend/utils/nested"
printf 'VALUE = 1\n' > "$REPO/backend/utils/nested/module.py"
fixture_git -C "$REPO" add -A
fixture_git -C "$REPO" commit -qm change
HEAD_SHA="$(git -C "$REPO" rev-parse HEAD)"

run_hook() {
  : > "$LOG"
  (
    cd "$REPO"
    printf 'refs/heads/change %s refs/heads/change 0000000000000000000000000000000000000000\n' "$HEAD_SHA" |
      env "$@" bash scripts/pre-push origin "$WORK/origin.git"
  ) > "$WORK/out.log" 2>&1
}

expect_log() { grep -Fq -- "$1" "$LOG" || { cat "$WORK/out.log" >&2; fail "expected call: $1"; }; }
reject_log() { ! grep -Fq -- "$1" "$LOG" || { cat "$WORK/out.log" >&2; fail "unexpected call: $1"; }; }
expect_out() { grep -Fq -- "$1" "$WORK/out.log" || { cat "$WORK/out.log" >&2; fail "expected output: $1"; }; }

# Default: fast gate.
run_hook || { cat "$WORK/out.log" >&2; fail "the fast gate failed on a clean fixture"; }
expect_out "Fast pre-push (OMI_PREPUSH_FULL=1 git push runs the full local gate)."
expect_out "Pre-push total: "
expect_log "scripts/pr-preflight --lane local --tier fast"
expect_log ".github/scripts/check_diff_hygiene.py"
expect_log ".github/scripts/check-deployment-concurrency.py"
expect_log "scripts/backend-python-format --check"
expect_log "budget 30 bash test.sh files=10"
for slow in select_backend_unit_tests.py worktree_env_doctor.py check-desktop-prod-promotion-policy.py \
  runtime_image_contracts.py needs-typecheck.sh check-gauntlet-evidence-at-head.sh test-preflight.sh; do
  reject_log "$slow"
done
expect_out "Running the first 10 of 12 changed backend test files"

# A test run past its budget is stopped and left to CI, not reported as a failure.
run_hook STUB_BUDGET_STATUS=124 || { cat "$WORK/out.log" >&2; fail "a budget timeout must not fail the push"; }
expect_out "exceeded the 30s pre-push budget"

# A real test failure still fails the push.
if run_hook STUB_BUDGET_STATUS=1; then
  fail "a failing changed backend test must fail the fast gate"
fi

# Budget and cap overrides.
run_hook PRE_PUSH_FAST_MAX_BACKEND_TEST_FILES=3 PRE_PUSH_FAST_BACKEND_TEST_SECONDS=5 ||
  fail "override run failed"
expect_log "budget 5 bash test.sh files=3"

# A stale People inventory must stop even a push over the changed-test cap.
if run_hook STUB_AUDIT_STATUS=1; then
  fail "the fast gate accepted a stale People inventory"
fi
expect_log "backend/scripts/people_generation_inventory.py"

# OMI_PREPUSH_FULL=1: the legacy gate, full manifest tier, selector-driven backend tests.
run_hook OMI_PREPUSH_FULL=1 || { cat "$WORK/out.log" >&2; fail "the full gate failed on a clean fixture"; }
reject_log "--tier fast"
expect_log "scripts/pr-preflight --lane local --tier all"
expect_log "worktree_env_doctor.py"
expect_log "select_backend_unit_tests.py"
expect_log "backend/scripts/people_generation_inventory.py"
expect_log "check-desktop-prod-promotion-policy.py"
grep -Fq "Fast pre-push" "$WORK/out.log" && fail "OMI_PREPUSH_FULL=1 must not run the fast gate"
expect_out "Pre-push total: "

echo "PASS: default pre-push runs the fast gate; OMI_PREPUSH_FULL=1 runs the full gate."
