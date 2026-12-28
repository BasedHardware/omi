#!/usr/bin/env python3
"""Reconstruct a Dart-only QA candidate without changing the checkout or issuing a release.

`--dispatch BRANCH` starts the candidate's Mobile App Checks run, one candidate at a time.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time


def git(*args: str, index: str | None = None, data: bytes | None = None) -> bytes:
    env = os.environ.copy()
    if index:
        env["GIT_INDEX_FILE"] = index
    return subprocess.check_output(["git", "--no-replace-objects", *args], env=env, input=data, stderr=subprocess.PIPE)


def common_ancestor(first: str, second: str) -> str:
    """Return the commit both histories share, or "" when they do not meet, as in a shallow clone."""
    try:
        return git("merge-base", first, second).decode().strip()
    except subprocess.CalledProcessError as exc:
        if exc.returncode != 1:
            raise
        return ""


MAIN = "refs/remotes/origin/main"
CUSTODY_DOC = "app/lib/services/wals/CUSTODY.md"
CAPTURE_DOC = "app/lib/services/capture/CAPTURE_POLICY.md"
# Repository records that CI makes a Dart fix change in the same PR: a flagged one, or one
# that removes a battery lint exception. None is an app build input, so the candidate keeps
# the store source's copy of each.
RECORDS = (
    CUSTODY_DOC,
    CAPTURE_DOC,
    "app/contracts/battery/lint-allowlist.json",
    "backend/docs/feature-flag-registry.md",
    "config/feature-flag-settlements.json",
    "config/feature-flags.yaml",
    "web/admin/docs/posthog-events.md",
)


# Codemagic runs the candidate's own workflow and patch tooling, so a candidate
# on an older store base carries current main's copy of exactly these files.
# None of them reaches the compiled app; shorebird_patch_args.sh exempts the
# app/scripts ones from its diff guard and keeps every other build input.
# mobile-app-checks.yml stays with the base: the base's own workflow guards and
# CI budget reject a newer copy, and a candidate that changes that file selects
# every lane, including code generation and the macOS iOS build.
RELEASE_TOOLING = (
    "codemagic.yaml",
    ".github/scripts/fixtures/codemagic_workflow_contract/v1.json",
    ".github/scripts/check-release-process-guards.py",
    ".github/scripts/test_check_release_process_guards.py",
    ".github/scripts/collect_mobile_release_admission.py",
    ".github/scripts/verify_mobile_release_admission.py",
    # The store base can still test a retired tag format during pre-push.
    ".github/scripts/test_collect_mobile_release_admission.py",
    ".github/scripts/test_verify_mobile_release_admission.py",
    "app/scripts/admit_android_source.sh",
    "app/scripts/build_provenance_dart_defines.sh",
    "app/scripts/shorebird_patch_args.sh",
    "app/scripts/shorebird_patch_args_test.sh",
)


def prepare(base: str, fixes: list[str], *, create_branch: bool = False) -> dict:
    """Apply reviewed changes in main order. The caller supplies every cumulative fix.

    The store source can sit on a release branch that main has merged. A fix can then
    have reached main before that merge without being in the store build, so its place
    on main says nothing about that: only the store source's own history does.
    """
    chain = [base, *fixes]
    if not fixes or any(not re.fullmatch("[0-9a-f]{40}", rev) for rev in chain):
        raise ValueError("Supply full commit SHAs for the store source and at least one fix")
    if common_ancestor(base, MAIN) != base:
        raise ValueError(f"The store source {base} is not in origin/main")
    history = git("rev-list", "--first-parent", MAIN).decode().splitlines()
    positions = {sha: i for i, sha in enumerate(history)}
    if not all(sha in positions for sha in fixes):
        raise ValueError("Every fix must be on the first-parent history of origin/main")
    if any(positions[a] <= positions[b] for a, b in zip(fixes, fixes[1:])):
        raise ValueError("Expected distinct fixes in merge order")
    for fix in fixes:
        shared = common_ancestor(fix, base)
        if shared == fix:
            raise ValueError(f"The store source already contains {fix}")
        if not shared:
            raise ValueError(f"This clone is too shallow to tell whether the store source contains {fix}")

    with tempfile.TemporaryDirectory() as tmp:
        index = str(Path(tmp) / "index")
        git("read-tree", base, index=index)
        for fix in fixes:
            pair = (fix + "^1", fix)
            changes = git("diff", "--raw", "-z", "--no-renames", *pair).split(b"\0")
            files = list(zip(changes[::2], changes[1::2]))
            # Flutter regenerates each locale from its ARB. Carry both from this fix.
            written = {path for header, path in files if header.split()[1] == b"100644"}
            has_code = False
            for header, path in files:
                before, after = header.lstrip(b":").split()[:2]
                if {before, after} - {b"100644", b"000000"}:
                    raise ValueError(f"Unexpected file mode for {path!r}")
                if path in {record.encode() for record in RECORDS}:
                    continue
                if path.startswith(b"app/lib/") and path.endswith(b".dart"):
                    has_code = True
                elif locale := re.fullmatch(rb"app/lib/l10n/app_([a-z]{2,3})\.arb", path):
                    generated = b"app/lib/l10n/app_localizations_" + locale[1] + b".dart"
                    if path not in written or generated not in written:
                        raise ValueError(f"Cannot isolate {fix}: expected {path!r} and {generated!r} together")
                elif path.startswith((b"app/test/", b"app/integration_test/")) and path.endswith(b".dart"):
                    continue
                elif path.startswith((b"app/changelog/unreleased/", b".github/failure-classes/")) and path.endswith(
                    b".json"
                ):
                    continue
                elif path.startswith(b".agent-artifacts/ui-evidence/") or (
                    path.startswith(b"app/docs/") and path.endswith(b".md")
                ):
                    continue
                else:
                    raise ValueError(f"Cannot isolate {fix}: unsupported path {path!r}")
            if not has_code:
                raise ValueError(f"No Dart runtime change in {fix}")
            diff = git(
                "diff",
                "--no-ext-diff",
                "--no-textconv",
                "--binary",
                "--no-renames",
                *pair,
                "--",
                "app/lib",
                "app/test",
                "app/integration_test",
                "app/changelog/unreleased",
                f":(exclude,literal){CUSTODY_DOC}",
                f":(exclude,literal){CAPTURE_DOC}",
            )
            git("apply", "--cached", "--whitespace=nowarn", index=index, data=diff)
        tooling = git("ls-tree", "-z", MAIN, "--", *RELEASE_TOOLING)
        git("update-index", "-z", "--index-info", index=index, data=tooling)
        tree = git("write-tree", index=index).decode().strip()
    if not git("diff", "--name-only", base, tree, "--", "app/lib"):
        raise ValueError("The selected fixes cancel one another")

    result = {"base": base, "fixes": fixes, "tree": tree}
    if create_branch:
        branch = f"release/ota-{base[:12]}-{tree[:12]}"
        ref = "refs/heads/" + branch
        subject = f"Rehearse {len(fixes)} Dart fix(es) on mobile base {base[:12]}"
        message = subject + "\n\n" + json.dumps(result, sort_keys=True) + "\n"
        commit = git("commit-tree", tree, "-p", base, data=message.encode()).decode().strip()
        # Create only. Never overwrite an earlier candidate, even on a retry.
        git("update-ref", ref, commit, "0" * 40)
        result.update(branch=branch, commit=commit)
    return result


REPOSITORY = "BasedHardware/omi"
WORKFLOW_API = f"repos/{REPOSITORY}/actions/workflows/mobile-app-checks.yml"
# Locked while a dispatch is in progress. It holds the time of a dispatch whose
# run GitHub has not listed yet, which keeps the slot taken for UNLISTED_SECONDS.
DISPATCH_LOCK = Path.home() / ".cache/omi/ota-rehearsal.lock"
UNLISTED_SECONDS = 600


def gh_api(*args: str) -> bytes:
    return subprocess.check_output(["gh", "api", *args], stderr=subprocess.PIPE)


def rehearsals() -> list[dict]:
    runs = json.loads(gh_api(f"{WORKFLOW_API}/runs?event=workflow_dispatch&per_page=100"))["workflow_runs"]
    return [run for run in runs if (run["head_branch"] or "").startswith("release/ota-")]


def dispatch(branch: str, *, wait_minutes: float = 0) -> dict:
    """Start one rehearsal once no other is queued or running. Never cancels a run.

    One rehearsal starts eight jobs at once and takes about 55 minutes, so four
    together delayed the merge queue on 2026-12-24 (SCA-9202). A concurrency group in the
    workflow cannot do this: GitHub cancels the older pending run, and a cancelled
    run is no admission evidence. The lock makes check and dispatch one step on
    this host. A dispatch from another host or straight from GitHub is seen only
    once its run is listed.
    """
    import fcntl  # Not on Windows, where building a candidate still works.

    if not re.fullmatch(r"release/ota-[0-9a-f]{12}-[0-9a-f]{12}", branch):
        raise ValueError("Expected a release/ota-* branch made by --create-branch")
    DISPATCH_LOCK.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + wait_minutes * 60
    while True:
        with DISPATCH_LOCK.open("a+") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                holder = "another dispatch on this host"
            else:
                known = rehearsals()
                active = [run["html_url"] for run in known if run["status"] != "completed"]
                lock.seek(0)
                if time.time() - float(lock.read() or 0) < UNLISTED_SECONDS:
                    active.append("a recent dispatch from this host that GitHub has not listed")
                if not active:
                    lock.truncate(0)
                    lock.write(str(time.time()))
                    lock.flush()
                    try:
                        gh_api("-X", "POST", f"{WORKFLOW_API}/dispatches", "-f", f"ref={branch}")
                    except subprocess.CalledProcessError as exc:
                        if b"(HTTP 4" in (exc.stderr or b""):
                            lock.truncate(0)  # GitHub refused it, so no run exists.
                            raise
                        # Any other failure can follow an accepted dispatch: look for the run.
                    started = _started(branch, {run["id"] for run in known})
                    lock.truncate(0)
                    return started
                holder = ", ".join(active)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ValueError(f"The rehearsal slot is taken by {holder}. Nothing was dispatched or cancelled")
        time.sleep(min(60, remaining))


def _started(branch: str, known: set[int]) -> dict:
    # GitHub lists a new run a few seconds after accepting it. Keep the lock
    # until then, or the next dispatch would find the slot free.
    for _ in range(30):
        time.sleep(2)
        try:
            listed = rehearsals()
        except subprocess.CalledProcessError:
            continue  # The run may exist; a failed read must not hide that.
        for run in listed:
            if run["id"] not in known and run["head_branch"] == branch:
                return {"branch": branch, "commit": run["head_sha"], "run": run["html_url"]}
    raise ValueError(
        f"GitHub may have started {branch}, but its run is not listed yet. Look for it before dispatching again; "
        f"this host refuses for {UNLISTED_SECONDS // 60} minutes"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", nargs="?", help="Store build's pinned source SHA, which main must contain")
    parser.add_argument("fixes", nargs="*", help="All required main merge SHAs, oldest first")
    parser.add_argument("--create-branch", action="store_true", help="Create a local release/ota-* ref for testing")
    parser.add_argument("--dispatch", metavar="BRANCH", help="Run Mobile App Checks on a pushed release/ota-* branch")
    parser.add_argument("--wait-minutes", type=float, default=0, help="How long --dispatch may wait for the slot")
    args = parser.parse_args()
    if bool(args.dispatch) == bool(args.base) or (args.dispatch and args.create_branch):
        parser.error("Give BASE FIX [FIX ...], or --dispatch BRANCH on its own")
    try:
        if args.dispatch:
            result = dispatch(args.dispatch, wait_minutes=args.wait_minutes)
        else:
            result = prepare(args.base, args.fixes, create_branch=args.create_branch)
        print(json.dumps(result, indent=2))
    except (ValueError, subprocess.CalledProcessError) as exc:
        detail = (
            exc.stderr.decode(errors="replace").strip() if isinstance(exc, subprocess.CalledProcessError) else str(exc)
        )
        parser.exit(1, f"Mobile candidate: {detail}\n")
