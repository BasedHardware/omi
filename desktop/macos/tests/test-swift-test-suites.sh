#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MACOS_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
RUNNER="$MACOS_DIR/scripts/swift-test-suites.sh"

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

TMPDIR="$(mktemp -d)"
cleanup() {
  rm -rf "$TMPDIR"
}
trap cleanup EXIT

mkdir -p "$TMPDIR/tests" "$TMPDIR/bin"
mkdir -p "$TMPDIR/package/.build/debug"
touch "$TMPDIR/package/.build/debug/test-bundle-placeholder"
cat >"$TMPDIR/tests/AlphaTests.swift" <<'SWIFT'
import XCTest
final class AlphaTests: XCTestCase {
    func testOne() {}
}
SWIFT
cat >"$TMPDIR/tests/BetaTests.swift" <<'SWIFT'
import XCTest
final class BetaTests: XCTestCase {
    func testOne() {}
}
SWIFT
cat >"$TMPDIR/tests/ChatDiscoverabilityTests.swift" <<'SWIFT'
import XCTest
final class ChatDiscoverabilityTests: XCTestCase {
    func testAgentControlCapabilitiesMatchCanonicalManifest() {}
    func testDesktopCapabilitiesExistInAgentToolDeclarations() {}
    func testDesktopPromptDistinguishesDelegationFromFloatingPills() {}
}
SWIFT
cat >"$TMPDIR/tests/APIClientRoutingTests.swift" <<'SWIFT'
import XCTest
final class APIClientRoutingTests: XCTestCase {
    func testDeleteConversationRoutesToPython() {}
}
SWIFT
cat >"$TMPDIR/tests/ActionItemsFTSRepairTests.swift" <<'SWIFT'
import XCTest
final class ActionItemsFTSRepairTests: XCTestCase {
    func testRepairToleratesMissingActionItemsFTSShadowTable() {}
}
SWIFT
cat >"$TMPDIR/tests/PiMonoWiringTests.swift" <<'SWIFT'
import XCTest
final class PiMonoWiringTests: XCTestCase {
    func testLocalAgentProviderDetectorMissingPromptIsUserFacing() {}
}
SWIFT
cat >"$TMPDIR/tests/AuthRefreshResilienceTests.swift" <<'SWIFT'
import XCTest
final class AuthRefreshResilienceTests: XCTestCase {
    func testOne() {}
}
SWIFT
cat >"$TMPDIR/tests/AuthTokenStorageTests.swift" <<'SWIFT'
import XCTest
final class AuthTokenStorageTests: XCTestCase {
    func testOne() {}
}
SWIFT
# Never listed in OMI_SWIFT_TEST_SERIAL_SUITES below: the runner must derive its
# sequential membership from the owner-authority fixture it drives.
cat >"$TMPDIR/tests/OwnerAuthorityAdopterTests.swift" <<'SWIFT'
import XCTest
final class OwnerAuthorityAdopterTests: XCTestCase {
    private var ownerFixture: RuntimeOwnerAuthorityTestFixture!
    func testOne() {}
}
SWIFT

cat >"$TMPDIR/bin/xcrun" <<'SH'
#!/usr/bin/env bash
set -euo pipefail

echo "$*" >>"$FAKE_XCRUN_LOG"
if [ "$*" = "swift --version" ]; then
  echo "Apple Swift version ${FAKE_SWIFT_VERSION:-6.3.3} (fixture)"
  exit 0
fi
# The runner batches suites into ONE invocation carrying a repeated `--filter`,
# so this fixture must behave like SwiftPM: collect every filtered suite, and
# let any one of them decide the invocation's verdict.
suites=()
previous=""
for arg in "$@"; do
  if [ "$previous" = "--filter" ]; then
    suites+=("${arg%/}")
  fi
  previous="$arg"
done
suite="${suites[0]:-}"

has_suite() {
  local candidate
  for candidate in ${suites[@]+"${suites[@]}"}; do
    if [ "$candidate" = "$1" ]; then
      return 0
    fi
  done
  return 1
}

scratch_path=""
previous=""
for arg in "$@"; do
  if [ "$previous" = "--scratch-path" ]; then
    scratch_path="$arg"
    break
  fi
  previous="$arg"
done

if [[ "$*" == *"swift test"* ]]; then
  if [ -z "$scratch_path" ]; then
    echo "suite missing isolated scratch path" >&2
    exit 64
  fi
  # One row per filtered suite: the isolation assertions below are per suite and
  # must hold whether that suite ran alone or inside a batch.
  for filtered_suite in ${suites[@]+"${suites[@]}"}; do
    printf '%s\t%s\t%s\t%s\t%s\n' "$filtered_suite" "$scratch_path" "$HOME" "$CFFIXED_USER_HOME" "$TMPDIR" \
      >>"$FAKE_XCRUN_SCRATCH_LOG"
  done
  active_dir="$FAKE_XCRUN_SYNC_DIR/active"
  mkdir -p "$active_dir"
  active_marker="$active_dir/$$"
  trap 'rm -f "$active_marker"' EXIT
  touch "$active_marker"

  # Two workers are concurrent when two suite processes are alive at once.
  # Do not rendezvous on specific suite names: xargs -P 2 starts the first two
  # suites alphabetically, which are not guaranteed to be AlphaTests/BetaTests.
  active_count="$(find "$active_dir" -mindepth 1 -maxdepth 1 | wc -l | tr -d ' ')"
  if { has_suite AuthRefreshResilienceTests || has_suite AuthTokenStorageTests \
    || has_suite OwnerAuthorityAdopterTests \
    || has_suite TasksStoreOwnerBoundaryTests || has_suite TasksStoreEmptyCloudReconcileTests; } \
    && [ "$active_count" -ge 2 ]; then
    touch "$FAKE_XCRUN_SYNC_DIR/serial-overlap"
  fi
  if [ "$active_count" -ge 2 ]; then
    touch "$FAKE_XCRUN_SYNC_DIR/overlap-proven"
  fi

  # Hold the worker briefly so a fast peer suite cannot finish before overlap
  # is observed when only two suites are in flight.
  sleep 0.1
fi

if has_suite AlphaTests; then
  echo "alpha failed"
  exit 42
fi

if has_suite CrasherTests; then
  suite=CrasherTests
  # What SwiftPM actually emits when the xctest host dies on a signal: the
  # signal line and nothing else. The crash reporter writes the frames.
  if [ -z "${FAKE_XCRUN_SKIP_CRASH_REPORT:-}" ]; then
    mkdir -p "$OMI_SWIFT_TEST_CRASH_REPORT_DIR"
    printf 'fixture crash report for %s\nThread 0 Crashed: SwiftUI layout frame\n' "$suite" \
      >"$OMI_SWIFT_TEST_CRASH_REPORT_DIR/xctest-fixture.ips"
  fi
  echo "error: Exited with unexpected signal code 11"
  exit 1
fi

if [ -n "${FAKE_XCRUN_HANG_SUITE:-}" ] && has_suite "$FAKE_XCRUN_HANG_SUITE"; then
  sleep 30 &
  child_pid=$!
  echo "$child_pid" >"$FAKE_XCRUN_HANG_CHILD_PID_PATH"
  wait "$child_pid"
fi

if [ -n "${FAKE_XCRUN_LOCKWAIT_SUITE:-}" ] && has_suite "$FAKE_XCRUN_LOCKWAIT_SUITE"; then
  # Park on the shared SwiftPM build lock (its wait message is the last log line)
  # for longer than the run budget, then proceed — the runner must not charge
  # this queue time against the per-suite timeout.
  echo "Another instance of SwiftPM is already running using '.build', waiting until that process has finished execution..."
  sleep "${FAKE_XCRUN_LOCKWAIT_SECONDS:-5}"
fi

if [ -n "${FAKE_XCRUN_SLOW_SUITE:-}" ] && has_suite "$FAKE_XCRUN_SLOW_SUITE"; then
  # Real work, not a hang: an invocation carrying this suite must be allowed to
  # finish under the budget the runner gave it.
  sleep "${FAKE_XCRUN_SLOW_SECONDS:-4}"
fi

# Optional XCTest-shaped per-suite timing blocks, so the duration-harvest
# summary can be exercised hermetically. Includes the "All tests" aggregate
# wrapper, which the harvest must not record as a suite. Only test
# invocations emit it — `swift build` (prebuild) never does. One suite can
# carry a large duration (FAKE_XCRUN_SLOW_TIMING_SUITE) to exercise the
# PR-lane slow-suite ratchet.
if [ -n "${FAKE_XCRUN_XCTEST_TIMING:-}" ] && [ "${#suites[@]}" -gt 0 ]; then
  for filtered_suite in ${suites[@]+"${suites[@]}"}; do
    echo "Test Suite '$filtered_suite' passed at 2026-09-08 00:00:00.000."
    if [ "${filtered_suite}" = "${FAKE_XCRUN_SLOW_TIMING_SUITE:-}" ]; then
      echo "	 Executed 2 tests, with 0 failures (0 unexpected) in 500.000 (999.000) seconds"
    else
      echo "	 Executed 2 tests, with 0 failures (0 unexpected) in 0.100 (0.250) seconds"
    fi
  done
  # Adversarial timing output larger than a pipe buffer. These are diagnostic
  # rows, not extra invocations: the real runner must drain its sorted report
  # even though it displays only 25 entries.
  if [ "${FAKE_XCRUN_EXTRA_TIMINGS:-0}" -gt 0 ]; then
    for ((timing_index = 0; timing_index < FAKE_XCRUN_EXTRA_TIMINGS; timing_index++)); do
      printf "Test Suite 'TimingBufferPressure%0100dTests' passed at 2026-10-12 00:00:00.000.\n" "$timing_index"
      printf '\t Executed 2 tests, with 0 failures (0 unexpected) in 0.100 (0.250) seconds\n'
    done
  fi
  echo "Test Suite 'All tests' passed at 2026-09-08 00:00:00.000."
  echo "	 Executed 4 tests, with 0 failures (0 unexpected) in 0.400 (0.900) seconds"
fi

# A filter that matches nothing exits 0 and reports zero tests.
if [ -n "${FAKE_XCRUN_EMPTY_SUITE:-}" ] && has_suite "$FAKE_XCRUN_EMPTY_SUITE"; then
  echo "	 Executed 0 tests, with 0 failures (0 unexpected) in 0.000 (0.000) seconds"
  exit 0
fi

for filtered_suite in ${suites[@]+"${suites[@]}"}; do
  echo "$filtered_suite passed"
done
if [ "${#suites[@]}" -gt 0 ]; then
  echo "	 Executed ${#suites[@]} tests, with 0 failures (0 unexpected) in 0.100 (0.200) seconds"
fi
SH
chmod +x "$TMPDIR/bin/xcrun"

export PATH="$TMPDIR/bin:$PATH"
export FAKE_XCRUN_LOG="$TMPDIR/xcrun.log"
export FAKE_XCRUN_SCRATCH_LOG="$TMPDIR/xcrun-scratch.log"
export FAKE_XCRUN_SYNC_DIR="$TMPDIR/xcrun-sync"
export OMI_SWIFT_TEST_DISCOVERY_ROOT="$TMPDIR/tests"
export OMI_SWIFT_TEST_PACKAGE_PATH="$TMPDIR/package"
export OMI_SWIFT_TEST_CRASH_REPORT_DIR="$TMPDIR/crash-reports"
export OMI_SWIFT_TEST_SUITE_WORKERS=2
export OMI_SWIFT_TEST_SERIAL_SUITES="AuthRefreshResilienceTests AuthTokenStorageTests"
# A batch's budget is the per-suite budget plus this allowance per additional
# suite. The fixture's suites are instant, and the timeout sections below assert
# on a 1s budget, so give a batch exactly the per-suite budget here: otherwise a
# batch carrying the hanging suite would outlive the budget under test and the
# timeout path would never be exercised.
export OMI_SWIFT_TEST_SUITE_BATCH_PER_SUITE_SECONDS=0
mkdir -p "$FAKE_XCRUN_SYNC_DIR"

if "$RUNNER" >"$TMPDIR/runner.out" 2>"$TMPDIR/runner.err"; then
  fail "runner unexpectedly succeeded despite AlphaTests failure"
fi

if [ ! -f "$FAKE_XCRUN_SYNC_DIR/overlap-proven" ]; then
  fail "runner did not execute suites concurrently with two workers"
fi
if ! grep -q -- "--- FAILED: AlphaTests ---" "$TMPDIR/runner.out"; then
  fail "runner did not print the failed suite heading"
fi
if ! grep -q "alpha failed" "$TMPDIR/runner.out"; then
  fail "runner did not preserve the failed suite log"
fi
if ! grep -q "Ran 9 Swift suites in isolation with 2 worker(s)." "$TMPDIR/runner.out"; then
  fail "runner did not report suite count and worker count"
fi
# Batching is the whole speed fix: a worker must put its suites into one
# SwiftPM invocation carrying a repeated `--filter`.
if ! awk '/swift test/ { if (gsub(/--filter/, "&") > 1) found = 1 } END { exit found ? 0 : 1 }' \
  "$FAKE_XCRUN_LOG"; then
  fail "runner never batched suites into a single SwiftPM invocation"
fi
# ...and a red batch must not smear its verdict across its members: only the
# suite that actually fails in isolation may be reported failed.
if ! grep -q -- "--- BATCH " "$TMPDIR/runner.out"; then
  fail "runner did not announce the failing batch's per-suite re-run"
fi
failed_headings="$(grep -c -- "--- FAILED: " "$TMPDIR/runner.out" | tr -d ' ')"
if [ "$failed_headings" != "1" ]; then
  fail "failing batch was attributed to $failed_headings suites; only AlphaTests fails in isolation"
fi
if [ -f "$FAKE_XCRUN_SYNC_DIR/serial-overlap" ]; then
  fail "shared-auth-domain suites overlapped another suite"
fi
derived_serial_scratch="$(awk -F '\t' '$1 == "OwnerAuthorityAdopterTests" {print $2}' \
  "$FAKE_XCRUN_SCRATCH_LOG")"
if [ -z "$derived_serial_scratch" ]; then
  fail "runner did not execute the owner-authority fixture suite"
fi
case "$derived_serial_scratch" in
  */serial-*.build) ;;
  *) fail "runner did not derive sequential execution from the owner-authority fixture" ;;
esac

# The two production helper surfaces below mutate the same process-global auth
# domain without naming RuntimeOwnerAuthorityTestFixture in their callers. A
# source-only derivation that recognizes only the fixture misses both sides of
# the #12039 race: MemoryAtlas changes auth_userId while Kernel projection is
# installing its temporary harness owner.
cat >"$TMPDIR/tests/OwnerAuthorityAdopterTests.swift" <<'SWIFT'
import XCTest
final class OwnerAuthorityAdopterTests: XCTestCase {
    func testOne() {
        RewindStorageTestIsolation.signInForTests(userId: "fixture-owner")
    }
}
SWIFT
: >"$FAKE_XCRUN_SCRATCH_LOG"
rm -f "$FAKE_XCRUN_SYNC_DIR/serial-overlap"
if "$RUNNER" >"$TMPDIR/storage-auth-runner.out" 2>"$TMPDIR/storage-auth-runner.err"; then
  fail "storage auth fixture run unexpectedly succeeded despite AlphaTests failure"
fi
storage_auth_scratch="$(awk -F '\t' '$1 == "OwnerAuthorityAdopterTests" {print $2}' \
  "$FAKE_XCRUN_SCRATCH_LOG")"
case "$storage_auth_scratch" in
  */serial-*.build) ;;
  *) fail "runner did not serialize the hidden Rewind storage auth mutation" ;;
esac
if [ -f "$FAKE_XCRUN_SYNC_DIR/serial-overlap" ]; then
  fail "Rewind storage auth mutation overlapped another suite"
fi

cat >"$TMPDIR/tests/OwnerAuthorityAdopterTests.swift" <<'SWIFT'
import XCTest
final class OwnerAuthorityAdopterTests: XCTestCase {
    func testOne() async {
        await RuntimeOwnerIdentity.withAutomationOwnerIfMissing("fixture-owner") {}
    }
}
SWIFT
: >"$FAKE_XCRUN_SCRATCH_LOG"
rm -f "$FAKE_XCRUN_SYNC_DIR/serial-overlap"
if "$RUNNER" >"$TMPDIR/temporary-owner-runner.out" 2>"$TMPDIR/temporary-owner-runner.err"; then
  fail "temporary-owner fixture run unexpectedly succeeded despite AlphaTests failure"
fi
temporary_owner_scratch="$(awk -F '\t' '$1 == "OwnerAuthorityAdopterTests" {print $2}' \
  "$FAKE_XCRUN_SCRATCH_LOG")"
case "$temporary_owner_scratch" in
  */serial-*.build) ;;
  *) fail "runner did not serialize temporary automation-owner transitions" ;;
esac
if [ -f "$FAKE_XCRUN_SYNC_DIR/serial-overlap" ]; then
  fail "temporary automation-owner transition overlapped another suite"
fi
cat >"$TMPDIR/tests/OwnerAuthorityAdopterTests.swift" <<'SWIFT'
import XCTest
final class OwnerAuthorityAdopterTests: XCTestCase {
    func testOne() {
        UserDefaults.standard.set("fixture-owner", forKey: .authUserId)
    }
}
SWIFT
: >"$FAKE_XCRUN_SCRATCH_LOG"
rm -f "$FAKE_XCRUN_SYNC_DIR/serial-overlap"
if "$RUNNER" >"$TMPDIR/auth-defaults-runner.out" 2>"$TMPDIR/auth-defaults-runner.err"; then
  fail "direct auth UserDefaults fixture run unexpectedly succeeded despite AlphaTests failure"
fi
auth_defaults_scratch="$(awk -F '\t' '$1 == "OwnerAuthorityAdopterTests" {print $2}' \
  "$FAKE_XCRUN_SCRATCH_LOG")"
case "$auth_defaults_scratch" in
  */serial-*.build) ;;
  *) fail "runner did not derive sequential execution from a direct auth UserDefaults mutation" ;;
esac
if [ -f "$FAKE_XCRUN_SYNC_DIR/serial-overlap" ]; then
  fail "direct auth UserDefaults mutation overlapped another suite"
fi

# The task-store suites mutate the same production-standard owner defaults
# domain through a local `defaults` alias, so the derivation above (which
# matches only a literal `UserDefaults.standard.set/removeObject`) cannot see
# them. They must be listed explicitly in the runner's default serial cluster;
# otherwise they rejoin the parallel pool and race the auth cluster on hosted
# cfprefsd (SCA-2064 / SCA-2068). Unset the fixture override so the runner's
# own default list is what is under test.
cat >"$TMPDIR/tests/TasksStoreOwnerBoundaryTests.swift" <<'SWIFT'
import XCTest
final class TasksStoreOwnerBoundaryTests: XCTestCase {
    func testOne() {
        let defaults = UserDefaults.standard
        defaults.set("fixture-owner", forKey: .authUserId)
    }
}
SWIFT
cat >"$TMPDIR/tests/TasksStoreEmptyCloudReconcileTests.swift" <<'SWIFT'
import XCTest
final class TasksStoreEmptyCloudReconcileTests: XCTestCase {
    func testOne() {
        let defaults = UserDefaults.standard
        defaults.removeObject(forKey: .authUserId)
    }
}
SWIFT
: >"$FAKE_XCRUN_SCRATCH_LOG"
: >"$FAKE_XCRUN_LOG"
rm -f "$FAKE_XCRUN_SYNC_DIR/serial-overlap"
unset OMI_SWIFT_TEST_SERIAL_SUITES
if "$RUNNER" >"$TMPDIR/task-store-serial-runner.out" 2>"$TMPDIR/task-store-serial-runner.err"; then
  fail "task-store serial fixture run unexpectedly succeeded despite AlphaTests failure"
fi
for task_store_suite in TasksStoreOwnerBoundaryTests TasksStoreEmptyCloudReconcileTests; do
  task_store_scratch="$(awk -F '\t' -v suite="$task_store_suite" '$1 == suite {print $2}' \
    "$FAKE_XCRUN_SCRATCH_LOG")"
  if [ -z "$task_store_scratch" ]; then
    fail "runner did not execute $task_store_suite"
  fi
  case "$task_store_scratch" in
    */serial-*.build) ;;
    *) fail "runner did not serialize $task_store_suite" ;;
  esac
  task_store_selections="$(grep -o -- "--filter $task_store_suite/" "$FAKE_XCRUN_LOG" | wc -l | tr -d ' ')"
  if [ "$task_store_selections" != "1" ]; then
    fail "$task_store_suite was selected $task_store_selections times, expected exactly once"
  fi
done
if [ -f "$FAKE_XCRUN_SYNC_DIR/serial-overlap" ]; then
  fail "task-store owner-defaults suites overlapped another suite"
fi
rm -f "$TMPDIR/tests/TasksStoreOwnerBoundaryTests.swift" \
  "$TMPDIR/tests/TasksStoreEmptyCloudReconcileTests.swift"
export OMI_SWIFT_TEST_SERIAL_SUITES="AuthRefreshResilienceTests AuthTokenStorageTests"
if ! grep -q -- "--skip ChatDiscoverabilityTests/testAgentControlCapabilitiesMatchCanonicalManifest" "$FAKE_XCRUN_LOG"; then
  fail "runner did not pass ratcheted skips to SwiftPM"
fi
scratch_paths="$(awk -F '\t' '{print $2}' "$FAKE_XCRUN_SCRATCH_LOG" | sort -u | wc -l | tr -d ' ')"
if [ "$scratch_paths" -lt 2 ]; then
  fail "parallel suites did not receive distinct SwiftPM scratch directories"
fi
runtime_homes="$(awk -F '\t' '{print $4}' "$FAKE_XCRUN_SCRATCH_LOG" | sort -u | wc -l | tr -d ' ')"
if [ "$runtime_homes" -lt 2 ]; then
  fail "parallel suites did not receive distinct Foundation runtime homes"
fi
if ! awk -F '\t' '{ expected = $4; sub(/\/home$/, "/tmp", expected); if ($5 != expected) exit 1 }' \
  "$FAKE_XCRUN_SCRATCH_LOG"; then
  fail "runner did not isolate CoreFoundation preferences and temporary files per worker"
fi

# Local runs should get the same proven suite-level parallelism as CI unless a
# diagnosis explicitly asks for fewer workers.
unset OMI_SWIFT_TEST_SUITE_WORKERS SWIFT_TEST_SUITE_WORKERS
: >"$FAKE_XCRUN_LOG"
if "$RUNNER" >"$TMPDIR/default-runner.out" 2>"$TMPDIR/default-runner.err"; then
  fail "default runner unexpectedly succeeded despite AlphaTests failure"
fi
if ! grep -q "Ran 9 Swift suites in isolation with 4 worker(s)," "$TMPDIR/default-runner.out"; then
  fail "runner did not default local suite execution to four workers"
fi

# A discovery set made entirely of serial suites still executes with one
# effective worker and must not report the misleading zero-worker summary.
export OMI_SWIFT_TEST_SERIAL_SUITES="ActionItemsFTSRepairTests AlphaTests APIClientRoutingTests AuthRefreshResilienceTests AuthTokenStorageTests BetaTests ChatDiscoverabilityTests PiMonoWiringTests"
: >"$FAKE_XCRUN_SCRATCH_LOG"
if "$RUNNER" >"$TMPDIR/all-serial-runner.out" 2>"$TMPDIR/all-serial-runner.err"; then
  fail "all-serial runner unexpectedly succeeded despite AlphaTests failure"
fi
if ! grep -q "Ran 9 Swift suites in isolation with 1 worker(s)," "$TMPDIR/all-serial-runner.out"; then
  fail "all-serial runner did not report one effective worker"
fi
if ! awk -F '\t' '
  NR == 1 { scratch = $2 }
  $2 != scratch || homes[$4]++ || temps[$5]++ { bad = 1 }
  END { exit (bad || NR != 9) }
' "$FAKE_XCRUN_SCRATCH_LOG"; then
  fail "serial suites must reuse one SwiftPM scratch with separate runtime homes and temporary directories"
fi
export OMI_SWIFT_TEST_SERIAL_SUITES="AuthRefreshResilienceTests AuthTokenStorageTests"

# ...and the same per-suite budget as CI. A smaller local default is not a
# harmless local nicety: the slowest legitimate suite needs ~245s, so a 120s
# default reported the documented local runner FAILED on a clean main.
ci_workflow="$(cd "$MACOS_DIR/../.." && pwd)/.github/workflows/desktop-swift-ci.yml"
ci_budget="$(sed -n 's/^[[:space:]]*OMI_SWIFT_TEST_SUITE_TIMEOUT_SECONDS:[[:space:]]*"\{0,1\}\([0-9][0-9]*\)"\{0,1\}[[:space:]]*$/\1/p' "$ci_workflow" | head -1)"
[ -n "$ci_budget" ] || fail "could not read OMI_SWIFT_TEST_SUITE_TIMEOUT_SECONDS from $ci_workflow"
if ! grep -q "worker(s), ${ci_budget}s per-suite budget." "$TMPDIR/default-runner.out"; then
  fail "runner default per-suite budget does not match CI's ${ci_budget}s"
fi

export OMI_SWIFT_TEST_SUITE_TIMEOUT_SECONDS=1
export FAKE_XCRUN_HANG_SUITE=BetaTests
export FAKE_XCRUN_HANG_CHILD_PID_PATH="$TMPDIR/hanging-child.pid"
if "$RUNNER" >"$TMPDIR/timeout-runner.out" 2>"$TMPDIR/timeout-runner.err"; then
  fail "timeout fixture unexpectedly succeeded"
fi
if ! grep -q -- "--- FAILED: BetaTests ---" "$TMPDIR/timeout-runner.out"; then
  fail "runner did not identify the timed-out suite"
fi
if ! grep -q "suite timed out after 1s" "$TMPDIR/timeout-runner.out"; then
  fail "runner did not report the per-suite timeout"
fi
if [ ! -s "$FAKE_XCRUN_HANG_CHILD_PID_PATH" ]; then
  fail "timeout fixture did not record its descendant process"
fi
hanging_child_pid="$(cat "$FAKE_XCRUN_HANG_CHILD_PID_PATH")"
if kill -0 "$hanging_child_pid" 2>/dev/null; then
  fail "runner left the timed-out suite's descendant process alive"
fi

# A suite parked on the shared SwiftPM build lock must not spend its run budget:
# with a 2s budget it still passes after a 5s lock wait. (AlphaTests still fails
# with exit 42, so the runner exits non-zero overall — assert on BetaTests only.)
unset FAKE_XCRUN_HANG_SUITE
export OMI_SWIFT_TEST_SUITE_TIMEOUT_SECONDS=2
export FAKE_XCRUN_LOCKWAIT_SUITE=BetaTests
export FAKE_XCRUN_LOCKWAIT_SECONDS=5
"$RUNNER" >"$TMPDIR/lockwait-runner.out" 2>"$TMPDIR/lockwait-runner.err" || true
if grep -q -- "--- FAILED: BetaTests ---" "$TMPDIR/lockwait-runner.out"; then
  fail "runner charged SwiftPM build-lock wait against the per-suite run budget"
fi

# A suite killed by a signal leaves no frames in SwiftPM's log, and the hosted
# runner's crash reports die with the machine. The runner must surface them
# next to the failing suite or a CI-only crasher stays undiagnosable (#11573).
unset FAKE_XCRUN_LOCKWAIT_SUITE FAKE_XCRUN_LOCKWAIT_SECONDS
unset OMI_SWIFT_TEST_SUITE_TIMEOUT_SECONDS
cat >"$TMPDIR/tests/CrasherTests.swift" <<'SWIFT'
import XCTest
final class CrasherTests: XCTestCase {
    func testOne() {}
}
SWIFT
if "$RUNNER" >"$TMPDIR/crash-runner.out" 2>"$TMPDIR/crash-runner.err"; then
  fail "crash fixture unexpectedly succeeded"
fi
if ! grep -q "Signal-killed Swift suites: CrasherTests" "$TMPDIR/crash-runner.out"; then
  fail "runner did not name the signal-killed suite"
fi
if ! grep -q -- "--- CRASH REPORT: " "$TMPDIR/crash-runner.out"; then
  fail "runner did not surface the crash report for a signal-killed suite"
fi
if ! grep -q "Thread 0 Crashed: SwiftUI layout frame" "$TMPDIR/crash-runner.out"; then
  fail "runner did not print the crash report's contents"
fi

# A report predating the run belongs to some earlier process; attributing it to
# this run's crasher would send the next reader after the wrong backtrace.
rm -f "$OMI_SWIFT_TEST_CRASH_REPORT_DIR/xctest-fixture.ips"
printf 'stale report\n' >"$OMI_SWIFT_TEST_CRASH_REPORT_DIR/xctest-stale.ips"
touch -t 202001010000 "$OMI_SWIFT_TEST_CRASH_REPORT_DIR/xctest-stale.ips"
export FAKE_XCRUN_SKIP_CRASH_REPORT=1
if "$RUNNER" >"$TMPDIR/stale-crash-runner.out" 2>"$TMPDIR/stale-crash-runner.err"; then
  fail "stale-report fixture unexpectedly succeeded"
fi
if grep -q "stale report" "$TMPDIR/stale-crash-runner.out"; then
  fail "runner attributed a pre-run crash report to this run"
fi
if ! grep -q "No crash reports newer than this run" "$TMPDIR/stale-crash-runner.out"; then
  fail "runner did not report the absence of a fresh crash report"
fi

# An all-green worker must pay SwiftPM's ~5s startup once, not once per suite:
# that overhead, not the tests, was ~28.7 min of the hosted macOS suite job.
# With one worker and a batch size covering the discovery set, every parallel
# suite is selected by a single `swift test` process.
unset FAKE_XCRUN_SKIP_CRASH_REPORT
mkdir -p "$TMPDIR/green-tests"
cp "$TMPDIR"/tests/*.swift "$TMPDIR/green-tests/"
rm -f "$TMPDIR/green-tests/AlphaTests.swift" "$TMPDIR/green-tests/CrasherTests.swift"
export OMI_SWIFT_TEST_DISCOVERY_ROOT="$TMPDIR/green-tests"
export OMI_SWIFT_TEST_SUITE_WORKERS=1
: >"$FAKE_XCRUN_LOG"
if ! "$RUNNER" >"$TMPDIR/batch-runner.out" 2>"$TMPDIR/batch-runner.err"; then
  fail "all-green discovery set did not pass through the batch fast path"
fi
if ! grep -q "Ran 8 Swift suites in isolation with 1 worker(s)," "$TMPDIR/batch-runner.out"; then
  fail "batch fast path did not report the whole discovery set"
fi
if ! grep -q "batches of up to 25 suite(s) per SwiftPM process" "$TMPDIR/batch-runner.out"; then
  fail "summary line does not report the batch size actually used"
fi
if grep -q -- "--- BATCH " "$TMPDIR/batch-runner.out"; then
  fail "a passing batch fell back to per-suite execution"
fi
# Five parallel suites in one invocation, plus the three sequential ones.
batch_filters="$(awk '/swift test/ { n = gsub(/--filter/, "&"); if (n > max) max = n } END { print max + 0 }' \
  "$FAKE_XCRUN_LOG")"
if [ "$batch_filters" != "5" ]; then
  fail "batch selected $batch_filters suites in one invocation, expected all 5 parallel suites"
fi
green_invocations="$(grep -c "swift test" "$FAKE_XCRUN_LOG" | tr -d ' ')"
if [ "$green_invocations" != "4" ]; then
  fail "green run used $green_invocations SwiftPM invocations, expected 1 batch + 3 sequential suites"
fi

# A green exit that executed no test must fail the suite it was meant to run.
if FAKE_XCRUN_EMPTY_SUITE=BetaTests "$RUNNER" >"$TMPDIR/empty.out" 2>"$TMPDIR/empty.err"; then
  fail "runner passed a suite that executed no tests"
fi
if ! grep -q "swift test exited 0 but executed no tests for: BetaTests" "$TMPDIR/empty.out" "$TMPDIR/empty.err"; then
  fail "runner did not name the suite that executed no tests"
fi

# A batch gets the per-suite budget PLUS an allowance for every additional suite
# it carries. Charging a batch one suite's budget would kill healthy batches as
# soon as the suite count grew, and the fallback would then re-run all of them —
# slower than never batching at all. Five suites at a 1s per-suite budget and a
# 3s allowance give the batch 13s, so a 4s suite inside it must survive.
export OMI_SWIFT_TEST_SUITE_TIMEOUT_SECONDS=1
export OMI_SWIFT_TEST_SUITE_BATCH_PER_SUITE_SECONDS=3
export FAKE_XCRUN_SLOW_SUITE=BetaTests
export FAKE_XCRUN_SLOW_SECONDS=4
if ! "$RUNNER" >"$TMPDIR/batch-budget-runner.out" 2>"$TMPDIR/batch-budget-runner.err"; then
  fail "batch was killed at the single-suite budget instead of its scaled batch budget"
fi
if grep -q -- "--- BATCH " "$TMPDIR/batch-budget-runner.out"; then
  fail "batch budget did not cover a legitimately slow suite; it fell back to per-suite runs"
fi
unset FAKE_XCRUN_SLOW_SUITE FAKE_XCRUN_SLOW_SECONDS OMI_SWIFT_TEST_SUITE_TIMEOUT_SECONDS
export OMI_SWIFT_TEST_SUITE_BATCH_PER_SUITE_SECONDS=0

# The scaled batch budget grows with the batch size (300s + 30s per extra
# suite), so CI's batch of 100 budgets 3270s — 54.5 minutes inside a
# 60-minute job, leaving a wedged batch no room for its bisect fallback
# before the job timeout kills the whole runner.
# OMI_SWIFT_TEST_BATCH_CEILING_SECONDS clamps that budget independently of
# the formula. Same five-suite shape as the scenario above: a suite slow
# enough to outlive a 3s ceiling (well under its own 13s scaled budget)
# must get the batch watchdog-killed and failed over to the isolated
# per-suite path, where the same slow suite also exceeds the 1s per-suite
# budget and fails for real.
export OMI_SWIFT_TEST_SUITE_TIMEOUT_SECONDS=1
export OMI_SWIFT_TEST_SUITE_BATCH_PER_SUITE_SECONDS=3
export OMI_SWIFT_TEST_BATCH_CEILING_SECONDS=3
export FAKE_XCRUN_SLOW_SUITE=BetaTests
export FAKE_XCRUN_SLOW_SECONDS=8
if "$RUNNER" >"$TMPDIR/batch-ceiling-runner.out" 2>"$TMPDIR/batch-ceiling-runner.err"; then
  fail "batch under a 3s ceiling unexpectedly survived an 8s suite"
fi
if ! grep -q -- "--- BATCH worker-0-0 exited" "$TMPDIR/batch-ceiling-runner.out"; then
  fail "ceiling did not fail the batch over to the isolated fallback"
fi
if ! grep -q "budget 3s" "$TMPDIR/batch-ceiling-runner.out"; then
  fail "batch invocation did not report the clamped 3s budget"
fi
if ! grep -q -- "--- FAILED: BetaTests ---" "$TMPDIR/batch-ceiling-runner.out"; then
  fail "isolated fallback under the ceiling did not re-fail BetaTests"
fi
unset FAKE_XCRUN_SLOW_SUITE FAKE_XCRUN_SLOW_SECONDS OMI_SWIFT_TEST_SUITE_TIMEOUT_SECONDS
unset OMI_SWIFT_TEST_BATCH_CEILING_SECONDS OMI_SWIFT_TEST_SUITE_BATCH_PER_SUITE_SECONDS

# A red batch is never authoritative: every suite it carried is re-run through
# the isolated per-suite path, and only what fails there is reported failed.
mkdir -p "$TMPDIR/fallback-tests"
cp "$TMPDIR"/green-tests/*.swift "$TMPDIR/fallback-tests/"
cp "$TMPDIR/tests/AlphaTests.swift" "$TMPDIR/fallback-tests/"
export OMI_SWIFT_TEST_DISCOVERY_ROOT="$TMPDIR/fallback-tests"
: >"$FAKE_XCRUN_LOG"
if "$RUNNER" >"$TMPDIR/fallback-runner.out" 2>"$TMPDIR/fallback-runner.err"; then
  fail "batch fallback runner unexpectedly succeeded despite AlphaTests failure"
fi
if ! grep -q -- "--- BATCH worker-0-0 exited 42; re-running its 6 suite(s) in isolation ---" \
  "$TMPDIR/fallback-runner.out"; then
  fail "runner did not report the failing batch and its isolated re-run"
fi
failed_headings="$(grep -c -- "--- FAILED: " "$TMPDIR/fallback-runner.out" | tr -d ' ')"
if [ "$failed_headings" != "1" ]; then
  fail "batch failure was attributed to $failed_headings suites, expected AlphaTests alone"
fi
if ! grep -q -- "--- FAILED: AlphaTests ---" "$TMPDIR/fallback-runner.out"; then
  fail "batch fallback lost the failing suite's identity"
fi
if ! grep -q "FAILED Swift suites: AlphaTests" "$TMPDIR/fallback-runner.out"; then
  fail "batch fallback did not report AlphaTests as the only failed suite"
fi
if ! awk '/swift test/ && /--filter AlphaTests\// { if (gsub(/--filter/, "&") == 1) found = 1 } END { exit found ? 0 : 1 }' \
  "$FAKE_XCRUN_LOG"; then
  fail "failing suite was never re-run as an isolated single-suite invocation"
fi
# 1 batch + 6 isolated re-runs + 3 sequential suites: the fallback re-establishes
# isolation for every member of the batch, not only for the failing one.
fallback_invocations="$(grep -c "swift test" "$FAKE_XCRUN_LOG" | tr -d ' ')"
if [ "$fallback_invocations" != "10" ]; then
  fail "batch fallback used $fallback_invocations SwiftPM invocations, expected 1 + 6 + 3"
fi

# A red batch larger than FALLBACK_BISECT_MIN bisects before per-suite
# isolation: on CI a straight 50-member fallback re-ran ~100 isolated
# invocations at ~36s each and blew the job ceiling (run 34301327490).
# The green half must settle as ONE sub-batch invocation; only the half
# that is still red descends to singles. Six suites with the bisect floor
# lowered to 4: h0 = {ActionItemsFTSRepairTests, AlphaTests,
# APIClientRoutingTests} fails and isolates its 3 members; h1 passes as a
# single invocation.
# MIN=1 makes even the 3-suite halves "large", pinning the single-pass
# rule: a red half NEVER bisects again — it descends straight to isolated
# singles (a wedged co-resident sub-batch burned its full scaled budget at
# every bisect level on run 34395704115: ~38 min for one chain).
export OMI_SWIFT_TEST_FALLBACK_BISECT_MIN=1
export OMI_SWIFT_TEST_DISCOVERY_ROOT="$TMPDIR/fallback-tests"
: >"$FAKE_XCRUN_LOG"
if "$RUNNER" >"$TMPDIR/bisect-runner.out" 2>"$TMPDIR/bisect-runner.err"; then
  fail "bisect fallback runner unexpectedly succeeded despite AlphaTests failure"
fi
if grep -qE -- "--- BATCH worker-0-0-h[01]-h[01] " "$TMPDIR/bisect-runner.out"; then
  fail "a red bisect half was bisected again instead of descending to singles"
fi
if ! grep -q -- "--- BATCH worker-0-0-h0 exited 42; re-running its 3 suite(s) in isolation ---" \
  "$TMPDIR/bisect-runner.out"; then
  fail "bisect did not re-run the red half as its own batch"
fi
if ! grep -q -- "--- BATCH worker-0-0 exited 42; re-running its 6 suite(s) in isolation ---" \
  "$TMPDIR/bisect-runner.out"; then
  fail "bisect scenario lost the original failing batch's announcement"
fi
bisect_failed="$(grep -c -- "--- FAILED: " "$TMPDIR/bisect-runner.out" | tr -d ' ')"
if [ "$bisect_failed" != "1" ] || ! grep -q -- "--- FAILED: AlphaTests ---" "$TMPDIR/bisect-runner.out"; then
  fail "bisect fallback attributed failures to $bisect_failed suites; expected AlphaTests alone"
fi
if ! awk '/swift test/ && /--filter BetaTests\// && /--filter ChatDiscoverabilityTests\// { if (gsub(/--filter/, "&") == 3) green_half = 1 } END { exit green_half ? 0 : 1 }' \
  "$FAKE_XCRUN_LOG"; then
  fail "green half did not settle as one sub-batch invocation"
fi
# 1 original batch + 2 sub-batches + 3 isolated singles (red half) + 3 serial.
bisect_invocations="$(grep -c "swift test" "$FAKE_XCRUN_LOG" | tr -d ' ')"
if [ "$bisect_invocations" != "9" ]; then
  fail "bisect fallback used $bisect_invocations SwiftPM invocations, expected 1 + 2 + 3 + 3"
fi
unset OMI_SWIFT_TEST_FALLBACK_BISECT_MIN

# The escape hatch for a diagnosis: batch size 1 must be exactly the historical
# one-process-per-suite behaviour — no combined invocation, and no suite run
# twice through a batch and then again in the fallback.
export OMI_SWIFT_TEST_SUITE_BATCH_SIZE=1
: >"$FAKE_XCRUN_LOG"
if "$RUNNER" >"$TMPDIR/unbatched-runner.out" 2>"$TMPDIR/unbatched-runner.err"; then
  fail "unbatched runner unexpectedly succeeded despite AlphaTests failure"
fi
if ! awk '/swift test/ { if (gsub(/--filter/, "&") != 1) exit 1 }' "$FAKE_XCRUN_LOG"; then
  fail "OMI_SWIFT_TEST_SUITE_BATCH_SIZE=1 still combined suites into one invocation"
fi
if grep -q -- "--- BATCH " "$TMPDIR/unbatched-runner.out"; then
  fail "OMI_SWIFT_TEST_SUITE_BATCH_SIZE=1 went through the batch fallback path"
fi
unbatched_invocations="$(grep -c "swift test" "$FAKE_XCRUN_LOG" | tr -d ' ')"
if [ "$unbatched_invocations" != "9" ]; then
  fail "unbatched run used $unbatched_invocations SwiftPM invocations, expected one per suite"
fi
if ! grep -q "batches of up to 1 suite(s) per SwiftPM process" "$TMPDIR/unbatched-runner.out"; then
  fail "summary line did not report the configured batch size"
fi
unbatched_failed="$(grep -c -- "--- FAILED: " "$TMPDIR/unbatched-runner.out" | tr -d ' ')"
if [ "$unbatched_failed" != "1" ] || ! grep -q -- "--- FAILED: AlphaTests ---" "$TMPDIR/unbatched-runner.out"; then
  fail "unbatched run did not reproduce the per-suite failure attribution"
fi

# A measure-block suite is derived as batch-ineligible: it runs its blocks ten
# times and legitimately takes minutes, so co-residency either blows a healthy
# batch's budget (observed on CI: a 17-minute batch timeout followed by the
# full 25-suite isolated fallback) or forces every batch's budget up to the
# worst suite. It must run in its own SwiftPM process while its neighbours
# still batch.
export OMI_SWIFT_TEST_SUITE_BATCH_SIZE=25
mkdir -p "$TMPDIR/solo-tests"
cp "$TMPDIR"/green-tests/*.swift "$TMPDIR/solo-tests/"
cat >"$TMPDIR/solo-tests/AtlasPerfHarnessTests.swift" <<'SWIFT'
import XCTest

final class AtlasPerfHarnessTests: XCTestCase {
  func testLayoutThroughput() {
    measure({})
  }
}
SWIFT
export OMI_SWIFT_TEST_DISCOVERY_ROOT="$TMPDIR/solo-tests"
: >"$FAKE_XCRUN_LOG"
if ! "$RUNNER" >"$TMPDIR/solo-runner.out" 2>"$TMPDIR/solo-runner.err"; then
  fail "discovery set with a measure suite did not pass"
fi
if ! grep -q "Ran 9 Swift suites in isolation" "$TMPDIR/solo-runner.out"; then
  fail "solo scenario did not report the whole discovery set"
fi
if grep -q -- "--- BATCH " "$TMPDIR/solo-runner.out"; then
  fail "solo scenario fell back to per-suite execution"
fi
if ! awk '/swift test/ && /--filter AtlasPerfHarnessTests\// { if (gsub(/--filter/, "&") == 1) found = 1 } END { exit found ? 0 : 1 }' \
  "$FAKE_XCRUN_LOG"; then
  fail "measure suite was not isolated into its own single-filter invocation"
fi
if awk '/swift test/ && /--filter AtlasPerfHarnessTests\// { if (gsub(/--filter/, "&") > 1) shared = 1 } END { exit shared ? 1 : 0 }' \
  "$FAKE_XCRUN_LOG"; then
  :
else
  fail "measure suite shared a batch with other suites"
fi
# 1 batch of the 5 ordinary parallel suites + 1 solo + 3 sequential.
solo_invocations="$(grep -c "swift test" "$FAKE_XCRUN_LOG" | tr -d ' ')"
if [ "$solo_invocations" != "5" ]; then
  fail "solo scenario used $solo_invocations SwiftPM invocations, expected 1 batch + 1 solo + 3 sequential"
fi

# --- PR-lane deferral of ratcheted slow suites ---
#
# The PR lane holds one hosted Mac for minutes, not tens of minutes: a suite
# with measured slow evidence (swift-test-slow-suites.json) is deferred to the
# full lane (pushes, scheduled health, manual dispatch, local runs) unless
# this diff edits its own declaring files.
mkdir -p "$TMPDIR/pr-tests"
cp "$TMPDIR"/green-tests/*.swift "$TMPDIR/pr-tests/"
cat >"$TMPDIR/slow-suites.json" <<'JSON'
{
  "max_slow_suite_count": 2,
  "slow_suites": {
    "BetaTests": {
      "reason": "Fixture: measured slow harness.",
      "evidence": "hermetic fixture run 2026-09-08"
    },
    "ChatDiscoverabilityTests": {
      "reason": "Fixture: second measured slow harness.",
      "evidence": "hermetic fixture run 2026-09-08"
    }
  }
}
JSON
export OMI_SWIFT_TEST_SLOW_SUITES_FILE="$TMPDIR/slow-suites.json"
export OMI_SWIFT_TEST_DISCOVERY_ROOT="$TMPDIR/pr-tests"
export OMI_SWIFT_TEST_LANE=pr
: >"$FAKE_XCRUN_LOG"
if ! "$RUNNER" >"$TMPDIR/pr-defer-runner.out" 2>"$TMPDIR/pr-defer-runner.err"; then
  fail "green PR lane with a deferred suite failed"
fi
if ! grep -q "Ran 6 Swift suites in isolation" "$TMPDIR/pr-defer-runner.out"; then
  fail "PR lane did not drop both deferred suites from the executed count"
fi
if ! grep -q "Deferred 2 ratcheted slow suite(s) to the full lane" "$TMPDIR/pr-defer-runner.out"; then
  fail "runner did not announce both deferred slow suites"
fi
if ! grep -q "BetaTests" "$TMPDIR/pr-defer-runner.out" || ! grep -q "ChatDiscoverabilityTests" "$TMPDIR/pr-defer-runner.out"; then
  fail "deferred announcement did not name every deferred suite"
fi
if grep -q -- "--filter BetaTests/" "$FAKE_XCRUN_LOG"; then
  fail "deferred slow suite still executed in the PR lane"
fi
if grep -q -- "--filter ChatDiscoverabilityTests/" "$FAKE_XCRUN_LOG"; then
  fail "second deferred slow suite still executed in the PR lane"
fi

# A diff that edits the deferred suite's own declaring file wakes it.
export OMI_SWIFT_TEST_CHANGED_FILES="desktop/macos/Desktop/Tests/BetaTests.swift"
: >"$FAKE_XCRUN_LOG"
if ! "$RUNNER" >"$TMPDIR/pr-wake-runner.out" 2>"$TMPDIR/pr-wake-runner.err"; then
  fail "PR lane failed when the deferred suite's own file changed"
fi
if ! grep -q "Ran 7 Swift suites in isolation" "$TMPDIR/pr-wake-runner.out"; then
  fail "changed declaring file did not wake the deferred slow suite"
fi
if ! grep -q "Deferred 1 ratcheted slow suite(s) to the full lane" "$TMPDIR/pr-wake-runner.out"; then
  fail "woken suite did not leave exactly one deferred suite"
fi
if ! grep -q -- "--filter BetaTests/" "$FAKE_XCRUN_LOG"; then
  fail "woken deferred suite still skipped execution"
fi

# A diff to the deferral infrastructure re-baselines the whole selection.
export OMI_SWIFT_TEST_CHANGED_FILES="desktop/macos/scripts/swift-test-slow-suites.json"
if ! "$RUNNER" >"$TMPDIR/pr-rebaseline-runner.out" 2>"$TMPDIR/pr-rebaseline-runner.err"; then
  fail "PR lane failed when the deferral list itself changed"
fi
if ! grep -q "Ran 8 Swift suites in isolation" "$TMPDIR/pr-rebaseline-runner.out"; then
  fail "deferral-list change did not re-baseline the full selection"
fi

# A diff to the ratchet that validates the slow list re-baselines too: its
# selection logic (e.g. --slow-list) must not judge its own changes stale.
export OMI_SWIFT_TEST_CHANGED_FILES="desktop/macos/scripts/swift-test-skip-ratchet.py"
if ! "$RUNNER" >"$TMPDIR/pr-ratchet-runner.out" 2>"$TMPDIR/pr-ratchet-runner.err"; then
  fail "PR lane failed when the slow-list ratchet itself changed"
fi
if ! grep -q "Ran 8 Swift suites in isolation" "$TMPDIR/pr-ratchet-runner.out"; then
  fail "ratchet-script change did not re-baseline the full selection"
fi

# An unrelated declaring file does not wake the deferred suite...
export OMI_SWIFT_TEST_CHANGED_FILES="desktop/macos/Desktop/Tests/AlphaTests.swift"
if ! "$RUNNER" >"$TMPDIR/pr-unrelated-runner.out" 2>"$TMPDIR/pr-unrelated-runner.err"; then
  fail "PR lane failed on an unrelated changed test file"
fi
if ! grep -q "Ran 6 Swift suites in isolation" "$TMPDIR/pr-unrelated-runner.out"; then
  fail "unrelated changed file wrongly woke the deferred suite"
fi
unset OMI_SWIFT_TEST_CHANGED_FILES

# ...and the full lane (the default, and every non-PR CI event) runs it all.
unset OMI_SWIFT_TEST_LANE
if ! "$RUNNER" >"$TMPDIR/full-runner.out" 2>"$TMPDIR/full-runner.err"; then
  fail "full lane failed with a slow list present"
fi
if ! grep -q "Ran 8 Swift suites in isolation" "$TMPDIR/full-runner.out"; then
  fail "full lane deferred a slow suite"
fi
unset OMI_SWIFT_TEST_SLOW_SUITES_FILE

# --- PR-lane serial/solo deferral ---
#
# The serial and solo clusters pay one ~30s invocation per member for
# sub-second tests, sequentially, after every worker exits. With
# OMI_SWIFT_TEST_PR_LANE_DEFER_SERIAL=1 the PR lane defers them too: only
# declaring-file changes wake a member (plus ratcheted watch prefixes for
# slow-listed entries). pr-tests holds 5 parallel suites + 3 serial ones.
export OMI_SWIFT_TEST_LANE=pr
export OMI_SWIFT_TEST_SLOW_SUITES_FILE="$TMPDIR/slow-suites.json"
export OMI_SWIFT_TEST_PR_LANE_DEFER_SERIAL=1
: >"$FAKE_XCRUN_LOG"
if ! "$RUNNER" >"$TMPDIR/pr-serial-defer-runner.out" 2>"$TMPDIR/pr-serial-defer-runner.err"; then
  fail "green PR lane with serial deferral failed"
fi
# 8 suites = 5 parallel + 3 serial; deferred = both slow-listed parallel
# suites + all three serial members, so 3 execute.
if ! grep -q "Ran 3 Swift suites in isolation" "$TMPDIR/pr-serial-defer-runner.out"; then
  fail "PR lane did not defer the serial cluster (expected 3 of 8 executed)"
fi
if ! grep -q "Deferred 5 ratcheted slow suite(s) to the full lane" "$TMPDIR/pr-serial-defer-runner.out"; then
  fail "runner did not announce the deferred serial/slow suites"
fi
for deferred_name in BetaTests ChatDiscoverabilityTests AuthRefreshResilienceTests AuthTokenStorageTests OwnerAuthorityAdopterTests; do
  if ! grep -q "$deferred_name" "$TMPDIR/pr-serial-defer-runner.out"; then
    fail "deferred announcement did not name $deferred_name"
  fi
  if grep -q -- "--filter $deferred_name/" "$FAKE_XCRUN_LOG"; then
    fail "deferred serial/slow suite $deferred_name still executed"
  fi
done

# A serial member's own declaring file wakes it (both slow-listed suites stay
# deferred: their own files did not change, so 1 serial wake = 4 executed).
export OMI_SWIFT_TEST_CHANGED_FILES="desktop/macos/Desktop/Tests/AuthTokenStorageTests.swift"
: >"$FAKE_XCRUN_LOG"
if ! "$RUNNER" >"$TMPDIR/pr-serial-wake-runner.out" 2>"$TMPDIR/pr-serial-wake-runner.err"; then
  fail "PR lane failed when a serial member's declaring file changed"
fi
if ! grep -q "Ran 4 Swift suites in isolation" "$TMPDIR/pr-serial-wake-runner.out"; then
  fail "declaring-file change did not wake the serial member (expected 4 executed)"
fi
if ! grep -q -- "--filter AuthTokenStorageTests/" "$FAKE_XCRUN_LOG"; then
  fail "woken serial member did not execute"
fi

# A watched subject path wakes a slow-listed entry even though no test file
# changed: the fixture slow list watches Desktop/Sources/Widget/ for BetaTests.
cat >"$TMPDIR/watch-slow-suites.json" <<'JSON'
{
  "max_slow_suite_count": 1,
  "slow_suites": {
    "BetaTests": {
      "reason": "Fixture: measured slow harness.",
      "evidence": "hermetic fixture run 2026-09-08",
      "watch": ["desktop/macos/Desktop/Sources/Widget/"]
    }
  }
}
JSON
export OMI_SWIFT_TEST_SLOW_SUITES_FILE="$TMPDIR/watch-slow-suites.json"
export OMI_SWIFT_TEST_CHANGED_FILES="desktop/macos/Desktop/Sources/Widget/WidgetRoot.swift"
: >"$FAKE_XCRUN_LOG"
if ! "$RUNNER" >"$TMPDIR/pr-watch-wake-runner.out" 2>"$TMPDIR/pr-watch-wake-runner.err"; then
  fail "PR lane failed when a watched subject path changed"
fi
if ! grep -q -- "--filter BetaTests/" "$FAKE_XCRUN_LOG"; then
  fail "watched subject path did not wake the deferred slow suite"
fi
if ! grep -q "Ran 5 Swift suites in isolation" "$TMPDIR/pr-watch-wake-runner.out"; then
  fail "watch-wake scenario did not report 5 executed suites (slow woken, serial deferred)"
fi

unset OMI_SWIFT_TEST_CHANGED_FILES OMI_SWIFT_TEST_PR_LANE_DEFER_SERIAL

# An invalid lane value fails closed before any suite executes.
export OMI_SWIFT_TEST_LANE=pr-fast
if "$RUNNER" >"$TMPDIR/bad-lane.out" 2>"$TMPDIR/bad-lane.err"; then
  fail "invalid OMI_SWIFT_TEST_LANE unexpectedly succeeded"
fi
if ! grep -q "OMI_SWIFT_TEST_LANE must be 'pr' or 'full'" "$TMPDIR/bad-lane.err"; then
  fail "invalid lane value did not fail with the validation message"
fi
unset OMI_SWIFT_TEST_LANE

# --- per-suite duration harvest on the green path ---
#
# Green batches used to discard their logs with the temp directory, so the
# slow tail stayed invisible until it broke a batch budget. The runner must
# name the slowest executed suites every run, from XCTest's own per-suite
# timing lines, without recording the "All tests" aggregate wrapper.
export OMI_SWIFT_TEST_LANE=pr
export OMI_SWIFT_TEST_SLOW_SUITES_FILE="$TMPDIR/slow-suites.json"
export FAKE_XCRUN_XCTEST_TIMING=1
if ! "$RUNNER" >"$TMPDIR/timing-runner.out" 2>"$TMPDIR/timing-runner.err"; then
  fail "green run with timing output failed"
fi
if ! grep -q "Slowest executed Swift suites this run (wall seconds):" "$TMPDIR/timing-runner.out"; then
  fail "runner did not print the duration harvest summary"
fi
if ! grep -q "APIClientRoutingTests" "$TMPDIR/timing-runner.out"; then
  fail "duration harvest summary did not name an executed suite"
fi
if grep -q "All tests" "$TMPDIR/timing-runner.out"; then
  fail "duration harvest recorded the aggregate 'All tests' wrapper as a suite"
fi
unset FAKE_XCRUN_XCTEST_TIMING OMI_SWIFT_TEST_SLOW_SUITES_FILE OMI_SWIFT_TEST_LANE

# #21300: BSD sort hit Broken pipe after the 25-row `head` closed and made
# every successful test batch look red. Exercise the real runner/report path.
export FAKE_XCRUN_XCTEST_TIMING=1
export FAKE_XCRUN_EXTRA_TIMINGS=1000
if ! "$RUNNER" >"$TMPDIR/timing-pressure.out" 2>"$TMPDIR/timing-pressure.err"; then
  fail "a large successful timing report changed the runner verdict"
fi
if grep -q 'Broken pipe' "$TMPDIR/timing-pressure.err"; then
  fail "timing report closed its producer early"
fi
timing_rows=$(awk '/Slowest executed Swift suites/{report=1;next} report && /^  [[:space:]0-9.]+s  /{count++} END{print count+0}' "$TMPDIR/timing-pressure.out")
if [ "$timing_rows" -ne 25 ]; then
  fail "large timing report must remain bounded to 25 rows (got $timing_rows)"
fi
unset FAKE_XCRUN_XCTEST_TIMING FAKE_XCRUN_EXTRA_TIMINGS

# --- PR-lane slow-suite ratchet ---
#
# The fast lane must not silently grow a slow tail: any executed suite over
# the ratchet threshold that is not ratcheted in the slow list fails the
# run with defer instructions. A slow-LISTED suite that woke (its declaring
# file changed) is exempt — deferral is the slow list's job.
export OMI_SWIFT_TEST_LANE=pr
export OMI_SWIFT_TEST_SLOW_SUITES_FILE="$TMPDIR/slow-suites.json"
export FAKE_XCRUN_XCTEST_TIMING=1
export OMI_SWIFT_TEST_SLOW_RATCHET_SECONDS=60
export FAKE_XCRUN_SLOW_TIMING_SUITE=APIClientRoutingTests
if "$RUNNER" >"$TMPDIR/ratchet-runner.out" 2>"$TMPDIR/ratchet-runner.err"; then
  fail "slow-suite ratchet unexpectedly passed with a 999s unlisted suite"
fi
if ! grep -q "FAILED slow-suite ratchet" "$TMPDIR/ratchet-runner.err"; then
  fail "ratchet failure did not identify itself"
fi
if ! grep -q "APIClientRoutingTests=999.000s" "$TMPDIR/ratchet-runner.err"; then
  fail "ratchet failure did not name the offending suite with its duration"
fi
if ! grep -q "swift-test-slow-suites.json" "$TMPDIR/ratchet-runner.err"; then
  fail "ratchet failure did not point at the deferral list"
fi
if grep -q "FAILED Swift suites:" "$TMPDIR/ratchet-runner.out"; then
  fail "ratchet scenario reported suite failures; every suite passed"
fi

# A woken, slow-listed suite carrying the same 999s timing stays exempt.
export OMI_SWIFT_TEST_CHANGED_FILES="desktop/macos/Desktop/Tests/BetaTests.swift"
export FAKE_XCRUN_SLOW_TIMING_SUITE=BetaTests
if ! "$RUNNER" >"$TMPDIR/ratchet-exempt-runner.out" 2>"$TMPDIR/ratchet-exempt-runner.err"; then
  fail "ratchet flagged a woken slow-listed suite"
fi
if grep -q "FAILED slow-suite ratchet" "$TMPDIR/ratchet-exempt-runner.err"; then
  fail "a woken slow-listed suite must be exempt from the ratchet"
fi
unset FAKE_XCRUN_SLOW_TIMING_SUITE OMI_SWIFT_TEST_SLOW_RATCHET_SECONDS OMI_SWIFT_TEST_CHANGED_FILES
unset FAKE_XCRUN_XCTEST_TIMING OMI_SWIFT_TEST_SLOW_SUITES_FILE OMI_SWIFT_TEST_LANE

# --- Swift-version test exclusions and the zero-test guard ---
#
# Package.swift leaves SiriIntentServiceTests.swift out of the test target below
# Swift 6.4, so discovery must not select it there.
cp -R "$TMPDIR/green-tests" "$TMPDIR/siri-tests"
export OMI_SWIFT_TEST_DISCOVERY_ROOT="$TMPDIR/siri-tests"
cat >"$TMPDIR/siri-tests/SiriIntentServiceTests.swift" <<'SWIFT'
import XCTest
final class SiriIntentServiceTests: XCTestCase {
    func testOne() {}
}
SWIFT
for swift_version in 6.3.3 6.4 6.4.4 6.10 7.0; do
  : >"$FAKE_XCRUN_LOG"
  if ! FAKE_SWIFT_VERSION="$swift_version" "$RUNNER" >"$TMPDIR/siri-runner.out" 2>"$TMPDIR/siri-runner.err"; then
    fail "runner failed under Swift $swift_version"
  fi
  selected=0
  grep -q -- "--filter SiriIntentServiceTests/" "$FAKE_XCRUN_LOG" && selected=1
  expected=1
  [ "$swift_version" = 6.3.3 ] && expected=0
  if [ "$selected" != "$expected" ]; then
    fail "Swift $swift_version: SiriIntentServiceTests selected=$selected, expected $expected"
  fi
done

# A selected suite that runs no test still fails the run.
if FAKE_SWIFT_VERSION=6.4 FAKE_XCRUN_EMPTY_SUITE=SiriIntentServiceTests \
  OMI_SWIFT_TEST_SUITE_BATCH_SIZE=1 "$RUNNER" >"$TMPDIR/empty-runner.out" 2>"$TMPDIR/empty-runner.err"; then
  fail "runner passed a selected suite that executed no tests"
fi
if ! grep -q "executed no tests for: SiriIntentServiceTests" "$TMPDIR/empty-runner.out"; then
  fail "zero-test guard did not name the empty suite"
fi

echo "swift-test-suites tests passed"
