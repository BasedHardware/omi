#!/usr/bin/env python3
"""Install the pinned Android NDK before Gradle runs, with one retry.

The Android Gradle Plugin auto-installs a missing NDK inside Gradle
configuration with no retry and no integrity fallback, so one truncated
dl.google.com response fails the whole job before any app code runs:
"Error on ZipFile unknown archive" (job runs 39506049904 and 39626150998
died 5 s into a download that takes ~22 s when healthy). Installing the
NDK explicitly before Gradle lets this script verify the install, purge
partial state, and retry once. Called by the three Gradle-configuring
jobs in mobile-app-checks.yml; asserted by
.github/scripts/test_mobile_ci_infra_guards.py.

Watchdog: liveness, not elapsed time. A healthy download + extract measured
17-24 s (job 151223001414 attempt 2, job 151207876096 attempt 1). Job
151207876125 died after two 240 s wall-clock kills that were both still
*making progress*: the download finished in 6-13 s and the extract was
advancing through a degraded runner disk at ~8 percentage points per 240 s
(runs 100% in 11 s on the same commit). A clock budget therefore killed a
healthy install and then repeated the same disk-bound work under the same
budget, which cannot recover. So an attempt is aborted only when it stops
making progress (--stall-timeout, measured as growth of the NDK tree and
sdkmanager's download temp) or when an explicit --attempt-timeout ceiling is
set; the calling job's timeout-minutes is the outer bound.
"""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

# Progress, not elapsed time, decides liveness. Three minutes without a single
# byte added to the NDK tree or the download temp is a wedged transfer, not a
# slow one: the slowest observed healthy-commit extract still advanced every
# few seconds for 4+ minutes before it was wrongly killed.
DEFAULT_STALL_TIMEOUT_SECONDS = 180.0
# 0 disables the ceiling. The workflow job's timeout-minutes already bounds the
# step, and a ceiling that fires while the install is progressing only converts
# a slow success into a failure (then a retry repeats the same disk work).
DEFAULT_ATTEMPT_TIMEOUT_SECONDS = 0.0
# Progress is sampled at most this often, and faster when the stall window is
# short (tests drive it with --stall-timeout 1).
MAX_POLL_INTERVAL_SECONDS = 5.0


def ndk_is_installed(ndk_dir: Path, version: str) -> bool:
    try:
        properties = (ndk_dir / "source.properties").read_text(encoding="utf-8")
    except OSError:
        return False
    return f"Pkg.Revision = {version}" in properties


def wait_for_group_exit(pgid: int, timeout: float = 10.0) -> None:
    """Block until every member of a SIGKILLed process group is gone.

    ``Popen.wait`` reaps only the wrapper; a worker still draining out of the
    run queue keeps the group alive, and the retry's purge must not race a
    dying writer. Signal 0 probes existence; zombies count until reaped, so
    the wait is bounded rather than open-ended.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return
        except PermissionError:
            # A fresh session contains only this sdkmanager process tree. If
            # its numeric group ID was reused by another UID, our group exited.
            return
        time.sleep(0.1)


def tree_size(root: Path) -> int:
    """Total size of the files under ``root``; unreadable entries count as 0."""
    total = 0
    for dirpath, _dirnames, filenames in os.walk(root, onerror=lambda _error: None):
        for name in filenames:
            try:
                total += os.lstat(os.path.join(dirpath, name)).st_size
            except OSError:
                continue
    return total


def progress_bytes(android_home: Path, ndk_dir: Path) -> int:
    """Bytes sdkmanager has produced so far: its download temp plus the NDK.

    sdkmanager streams the archive into ``<sdk>/.temp`` and then unpacks it
    into the NDK directory, so a transfer that is still alive grows one of the
    two even when its progress display has not repainted.
    """
    return tree_size(ndk_dir) + tree_size(android_home / ".temp")


def kill_group(process: subprocess.Popen, reason: str) -> None:
    print(f"sdkmanager attempt {reason}; killing its process group", file=sys.stderr)
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()
    wait_for_group_exit(process.pid)


def run_sdkmanager(
    sdkmanager: Path,
    android_home: Path,
    ndk_dir: Path,
    version: str,
    stall_timeout: float,
    attempt_timeout: float,
) -> str:
    """Run one ``sdkmanager ndk;<version>``; returns how the attempt ended."""
    # --sdk_root keeps sdkmanager writing under the same root this script
    # verifies and purges, whatever ANDROID_HOME the wrapper would derive.
    command = [str(sdkmanager), f"--sdk_root={android_home}", f"ndk;{version}"]
    print(f"+ {' '.join(command)}", flush=True)
    # The cmdline-tools sdkmanager is a shell wrapper around a Java child it
    # does not exec. An abort must kill the whole process group, and the purge
    # below must wait for that group to empty, or the extractor keeps writing
    # into the tree the retry is about to purge.
    process = subprocess.Popen(command, start_new_session=True)
    poll_interval = max(0.05, min(MAX_POLL_INTERVAL_SECONDS, stall_timeout / 4))
    started = time.monotonic()
    last_progress = started
    last_bytes = progress_bytes(android_home, ndk_dir)
    while True:
        try:
            # Blocks until the child exits, so a fast attempt (the healthy
            # 17-24 s path, or a corrupt archive) costs no polling delay.
            process.wait(timeout=poll_interval)
            return "exited"
        except subprocess.TimeoutExpired:
            pass
        now = time.monotonic()
        current = progress_bytes(android_home, ndk_dir)
        if current > last_bytes:
            last_bytes = current
            last_progress = now
        if stall_timeout > 0 and now - last_progress >= stall_timeout:
            kill_group(process, f"made no progress for {stall_timeout:.0f}s")
            return "stalled"
        if attempt_timeout > 0 and now - started >= attempt_timeout:
            kill_group(process, f"exceeded {attempt_timeout:.0f}s")
            return "timed out"


def install(
    sdkmanager: Path,
    android_home: Path,
    ndk_dir: Path,
    version: str,
    stall_timeout: float,
    attempt_timeout: float,
) -> tuple[bool, str]:
    """Install `ndk;<version>` once; a zero exit alone is not success."""
    outcome = run_sdkmanager(
        sdkmanager, android_home, ndk_dir, version, stall_timeout, attempt_timeout
    )
    if ndk_is_installed(ndk_dir, version):
        return True, outcome
    return False, outcome


def purge_partial_state(ndk_dir: Path, android_home: Path) -> None:
    shutil.rmtree(ndk_dir, ignore_errors=True)
    shutil.rmtree(android_home / ".temp", ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Preinstall a pinned Android NDK with one retry.")
    parser.add_argument("--ndk-version", required=True, help="e.g. 28.2.13676358")
    parser.add_argument(
        "--android-home",
        default=os.environ.get("ANDROID_HOME"),
        help="Android SDK root (default: $ANDROID_HOME); passed to sdkmanager as --sdk_root",
    )
    parser.add_argument(
        "--sdkmanager",
        default=None,
        help="sdkmanager path (default: <android-home>/cmdline-tools/latest/bin/sdkmanager)",
    )
    parser.add_argument(
        "--stall-timeout",
        type=float,
        default=DEFAULT_STALL_TIMEOUT_SECONDS,
        help="abort an attempt after this many seconds with no bytes produced (default: %(default)s)",
    )
    parser.add_argument(
        "--attempt-timeout",
        type=float,
        default=DEFAULT_ATTEMPT_TIMEOUT_SECONDS,
        help=(
            "optional hard ceiling per attempt in seconds; 0 disables it and leaves the job's "
            "timeout-minutes as the outer bound (default: %(default)s)"
        ),
    )
    args = parser.parse_args(argv)

    if not args.android_home:
        print("FAIL: --android-home or $ANDROID_HOME is required", file=sys.stderr)
        return 2
    android_home = Path(args.android_home)
    sdkmanager = (
        Path(args.sdkmanager)
        if args.sdkmanager
        else android_home / "cmdline-tools" / "latest" / "bin" / "sdkmanager"
    )
    ndk_dir = android_home / "ndk" / args.ndk_version

    if ndk_is_installed(ndk_dir, args.ndk_version):
        print(f"Android NDK {args.ndk_version} already present at {ndk_dir}; skipping install")
        return 0

    def attempt(number: int) -> tuple[bool, str]:
        # Start every attempt from a clean tree so a half-restored cache or an
        # abandoned download cannot mask a stalled transfer or be resumed into.
        purge_partial_state(ndk_dir, android_home)
        return install(
            sdkmanager,
            android_home,
            ndk_dir,
            args.ndk_version,
            args.stall_timeout,
            args.attempt_timeout,
        )

    installed, outcome = attempt(1)
    if installed:
        print(f"Android NDK {args.ndk_version} installed on first attempt")
        return 0

    print(
        "::warning title=Android NDK install retry::first attempt failed or left no usable "
        f"NDK ({outcome}); purging {ndk_dir} and {android_home / '.temp'} and retrying once"
    )
    installed, outcome = attempt(2)
    if installed:
        print(f"Android NDK {args.ndk_version} installed on retry")
        return 0

    print(f"FAIL: Android NDK {args.ndk_version} did not install after retry ({outcome})", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
