#!/usr/bin/env python3
"""Stage 1 of the PR CI funnel: run the manifest's fast tier before heavy jobs start.

The first job of each heavy PR workflow calls this before it fans out to test
shards, emulators or macOS runners, so a diff that fails a cheap, diff-scoped
contract stops there instead of after the expensive jobs. Hygiene still runs
every check, including the PR-body ones this stage skips: a body edit re-runs
PR Metadata, not these workflows, so a body-dependent verdict here could not be
cleared by fixing the body.

GitHub's `refs/pull/N/merge` can be built on a main that is hours old, so a
check main has since tightened passes here and fails only in the merge queue
(#29304). A stale merge ref is re-merged onto the fetched base first, the
checks run on that fresh merge, and the original commit is checked out again
afterwards for the job's later steps.

Several first jobs check out only what they read (a sparse, blobless tree).
The fast checks read the changed files plus a fixed set of support paths, so a
sparse checkout is widened to exactly those before the checks run; a blobless
clone then fetches only their blobs instead of hydrating the ~1 GB tree.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

SCRIPT_DIR = Path(__file__).resolve().parent

# Non-cone sparse patterns for what the `local: fast` checks read on every pull
# request besides the changed files and their own command scripts (those two are
# added per run). Keep this in step with the checks marked fast in
# .github/checks-manifest.yaml: a path missing here reads as absent, which can
# hide a finding or, for an allowlist, report a false one.
# test_ci_preflight_fast.py fails when a literal entry stops existing.
FAST_TIER_SUPPORT_PATTERNS = (
    "/.github/",
    "/scripts/",
    "/config/",
    "/product/",
    # backend-import-purity and backend-module-isolation legacy allowlists.
    "/backend/tests/.import_time_side_effects_legacy",
    "/backend/tests/.module_stub_legacy_allowlist",
    # real-clock-budget matches the changed test files against its allowlist.
    "/backend/tests/unit/real_clock_budget_allowlist.txt",
    # deployment-secret-boundary reads current bindings from these on disk.
    "/backend/deploy/runtime_env.yaml",
    "/backend/charts/*/*_values.yaml",
    # architecture-guardrails: a package-root map exempts an oversized package.
    "/backend/utils/*/ARCHITECTURE.md",
    "/backend/utils/*/README.md",
    "/desktop/macos/agent/src/*.md",
    # desktop-changelog-data and mobile-changelog-data validate these trees.
    "/app/changelog/",
    "/desktop/macos/changelog/",
    "/desktop/macos/CHANGELOG.json",
    "/desktop/macos/scripts/prepare-agent-runtime.sh",
    # pipeline-docs budgets the index and every topic doc, so it needs the whole set on disk.
    "/backend/docs/listen_pusher_pipeline.mdx",
    "/backend/docs/listen_pusher_pipeline/",
)


# Files the helper itself needs before it can widen anything. A workflow that
# runs it from a non-cone sparse checkout must list each of these.
BOOTSTRAP_PATHS = (
    ".github/checks-manifest.yaml",
    ".github/scripts/ci_preflight_fast.py",
    ".github/scripts/run_checks.py",
    ".github/scripts/git_bash.py",
    ".github/scripts/pr_metadata.py",
)

# A blobless checkout hydrates through github.com inside the checkout
# preparation below (`sparse-checkout set`, the base-blob diff and a stale
# merge-ref checkout). Git does not retry those lazy promisor fetches, so one
# brief runner egress outage reds Stage 1 on a clean commit that passes on a
# rerun. Retry transient fetch failures under a wall-clock deadline that fits
# inside the 5-minute Stage 1 step ceiling with 60 s left for the fast checks
# (FC-checkout-retry-window-shorter-than-outage).
CHECKOUT_FETCH_RETRY_DEADLINE_SECONDS = 240
CHECKOUT_FETCH_RETRY_INITIAL_DELAY_SECONDS = 10
CHECKOUT_FETCH_RETRY_MAX_DELAY_SECONDS = 60
TRANSIENT_FETCH_FAILURE_MARKERS = (
    "unable to access",
    "failed to connect",
    "could not resolve host",
    "could not fetch",
    "from promisor remote",
    "connection reset",
    "connection refused",
    "early eof",
    "remote end hung up unexpectedly",
    "bad pack header",
    "protocol error",
    "rpc failed",
    "operation timed out",
    "timed out",
    "network is unreachable",
    "temporary failure in name resolution",
    "returned error: 5",
    "http 5",
    "http/2 stream",
    "ssl_connect",
    "gnutls_handshake",
    "tls handshake",
    "unexpected disconnect",
)


def git(root: Path, *args: str, stdin: str | None = None) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=root,
        check=True,
        input=stdin,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    ).stdout


def is_transient_fetch_failure(stderr: str) -> bool:
    lowered = stderr.lower()
    return any(marker in lowered for marker in TRANSIENT_FETCH_FAILURE_MARKERS)


def git_with_fetch_retry(
    root: Path,
    *args: str,
    stdin: str | None = None,
    operation: str = "git",
    before_retry: Callable[[], None] | None = None,
    deadline: float | None = None,
    sleep: Callable[[float], None] | None = None,
    monotonic: Callable[[], float] | None = None,
    deadline_seconds: float | None = None,
) -> str:
    """Run a git command that may lazily fetch blobs, retrying a transient github.com failure.

    `deadline` is one absolute wall-clock time shared by every checkout
    preparation command in a preflight run; a direct call without one gets its
    own bounded window. A deterministic failure is raised immediately so a
    genuine checkout defect still fails closed without waiting out the outage.
    """
    if sleep is None:
        sleep = time.sleep
    if monotonic is None:
        monotonic = time.monotonic
    if deadline is None:
        if deadline_seconds is None:
            deadline_seconds = CHECKOUT_FETCH_RETRY_DEADLINE_SECONDS
        deadline = monotonic() + deadline_seconds
    delay = CHECKOUT_FETCH_RETRY_INITIAL_DELAY_SECONDS
    attempt = 0
    last_error: subprocess.CalledProcessError | subprocess.TimeoutExpired | None = None
    while True:
        remaining = deadline - monotonic()
        if remaining <= 0:
            if last_error is not None:
                raise last_error
            raise subprocess.TimeoutExpired(["git", *args], CHECKOUT_FETCH_RETRY_DEADLINE_SECONDS)
        attempt += 1
        try:
            result = subprocess.run(
                ["git", *args],
                cwd=root,
                input=stdin,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                check=False,
                timeout=remaining,
            )
        except subprocess.TimeoutExpired as exc:
            last_error = exc
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise
            sleep_for = min(delay, remaining)
            print(
                f"::warning::Stage 1 {operation} attempt {attempt} timed out during a git fetch; "
                f"retrying in {sleep_for:.0f}s ({remaining:.0f}s of retry budget left)",
                flush=True,
            )
            if before_retry is not None:
                before_retry()
            sleep(sleep_for)
            delay = min(delay * 2, CHECKOUT_FETCH_RETRY_MAX_DELAY_SECONDS)
            continue
        if result.stderr:
            sys.stderr.write(result.stderr)
        if result.returncode == 0:
            return result.stdout
        error = subprocess.CalledProcessError(
            result.returncode, result.args, output=result.stdout, stderr=result.stderr
        )
        last_error = error
        if not is_transient_fetch_failure(result.stderr or ""):
            raise error
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise error
        sleep_for = min(delay, remaining)
        print(
            f"::warning::Stage 1 {operation} attempt {attempt} failed during a git fetch; "
            f"retrying in {sleep_for:.0f}s ({remaining:.0f}s of retry budget left)",
            flush=True,
        )
        if before_retry is not None:
            before_retry()
        sleep(sleep_for)
        delay = min(delay * 2, CHECKOUT_FETCH_RETRY_MAX_DELAY_SECONDS)


def git_config_bool(root: Path, key: str) -> bool:
    result = subprocess.run(
        ["git", "config", "--bool", key],
        cwd=root,
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    return result.stdout.strip() == "true"


def escape_pattern(path: str) -> str:
    """Anchor one repository path as a literal non-cone sparse-checkout pattern."""
    escaped = "".join("\\" + char if char in "\\*?[" else char for char in path)
    if escaped.endswith(" "):
        escaped = escaped[:-1] + "\\ "
    return "/" + escaped


def current_patterns(root: Path, cone: bool) -> list[str]:
    listed = [line for line in git(root, "sparse-checkout", "list").splitlines() if line.strip()]
    if not cone:
        return listed
    # Cone mode always keeps root-level files plus each listed directory tree.
    return ["/*", "!/*/", *(f"/{directory.strip('/')}/" for directory in listed)]


def fast_tier_command_paths(root: Path) -> list[str]:
    """Repository files named on the command lines of the manifest's fast checks."""
    sys.path.insert(0, str(SCRIPT_DIR))
    from run_checks import MANIFEST_RELATIVE_PATH, load_manifest

    tracked = set(git(root, "ls-tree", "-r", "--name-only", "HEAD").splitlines())
    manifest = load_manifest(root / MANIFEST_RELATIVE_PATH)
    return sorted(
        {token for check in manifest.checks if check.local == "fast" for token in check.command if token in tracked}
    )


def touched_package_roots(changed: list[str]) -> list[str]:
    """Whole package roots the diff touches, for architecture-guardrails' per-package file counts.

    check_package_architecture_maps.py counts every source file under backend/utils/<package>/ and
    desktop/macos/agent/src/ on disk. A sparse tree holding only the changed files would under-count a
    touched package and pass growth past its limit, so each touched root is materialized in full. An
    untouched package keeps its committed count, which main already passed.
    """
    roots: set[str] = set()
    for path in changed:
        parts = path.split("/")
        if len(parts) >= 4 and parts[:2] == ["backend", "utils"]:
            roots.add("/".join(parts[:3]) + "/")
        elif path.startswith("desktop/macos/agent/src/"):
            roots.add("desktop/macos/agent/src/")
    return sorted(roots)


def widened_patterns(existing: list[str], literal_paths: list[str]) -> list[str]:
    additions = [*FAST_TIER_SUPPORT_PATTERNS, *(escape_pattern(path) for path in literal_paths)]
    return list(dict.fromkeys([*existing, *additions]))


def changed_paths(root: Path, base: str, head: str, diff_filter: str = "ACMRT") -> list[str]:
    output = git(root, "diff", "--name-only", "--no-renames", f"--diff-filter={diff_filter}", f"{base}...{head}")
    return [line for line in output.splitlines() if line]


def ensure_base(root: Path, base: str, *, deadline: float | None = None) -> None:
    """Fetch a missing `origin/<branch>` base once (blobless); an unresolvable base still fails closed."""
    def resolves() -> bool:
        return (
            subprocess.run(
                ["git", "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}"],
                cwd=root,
                check=False,
                stdout=subprocess.DEVNULL,
            ).returncode
            == 0
        )

    if resolves() or not base.startswith("origin/"):
        return
    branch = base.removeprefix("origin/")
    git_with_fetch_retry(
        root,
        "fetch",
        "--no-tags",
        "--filter=blob:none",
        "origin",
        f"+refs/heads/{branch}:refs/remotes/{base}",
        operation="base fetch",
        deadline=deadline,
    )


def git_ok(root: Path, *args: str) -> bool:
    return subprocess.run(["git", *args], cwd=root, check=False, stdout=subprocess.DEVNULL).returncode == 0


def refresh_stale_merge_ref(
    root: Path, base: str, head: str, *, deadline: float | None = None
) -> tuple[str, str | None]:
    """Re-merge a merge-ref head whose first side lags `base`; returns (head to check, commit to restore).

    Only a two-parent head that does not already contain `base` moves. On a
    conflict the stale merge is checked out again and still checked: the PR
    must merge main before the queue can take it anyway.
    """
    if not git_ok(root, "rev-parse", "--verify", "--quiet", f"{head}^2^{{commit}}"):
        return head, None
    if git_ok(root, "merge-base", "--is-ancestor", base, head):
        return head, None
    original = git(root, "rev-parse", "HEAD").strip()
    pr_head = git(root, "rev-parse", f"{head}^2").strip()
    git_with_fetch_retry(
        root, "checkout", "-q", "--detach", base, operation="base checkout", deadline=deadline
    )
    try:
        git_with_fetch_retry(
            root,
            "-c", "user.name=ci", "-c", "user.email=ci@users.noreply.github.com", "-c", "commit.gpgsign=false",
            "merge", "-q", "--no-ff", "--no-edit", pr_head,
            operation="merge-ref refresh",
            before_retry=lambda: git_ok(root, "merge", "--abort"),
            deadline=deadline,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        git_ok(root, "merge", "--abort")
        git_with_fetch_retry(
            root, "checkout", "-q", "--detach", original, operation="merge-ref restore", deadline=deadline
        )
        print(f"::warning::PR conflicts with {base}; Stage 1 checks the stale merge ref {original}. Merge main into the branch.", flush=True)
        return head, None
    fresh = git(root, "rev-parse", "HEAD").strip()
    print(f"::notice::GitHub merge ref {original} lagged {base}; Stage 1 checks a fresh merge {fresh}", flush=True)
    return fresh, original


def widen_sparse_checkout(root: Path, base: str, head: str, *, deadline: float | None = None) -> int:
    """Widen an active sparse checkout to the fast tier's inputs; returns the pattern count added."""
    if not git_config_bool(root, "core.sparseCheckout"):
        return 0
    cone = git_config_bool(root, "core.sparseCheckoutCone")
    existing = current_patterns(root, cone)
    changed = changed_paths(root, base, head)
    patterns = widened_patterns(
        existing, [*fast_tier_command_paths(root), *touched_package_roots(changed), *changed]
    )
    git_with_fetch_retry(
        root,
        "sparse-checkout", "set", "--no-cone", "--stdin",
        stdin="".join(f"{line}\n" for line in patterns),
        operation="sparse-checkout widening",
        deadline=deadline,
    )
    return len(patterns) - len(existing)


def hydrate_base_blobs(root: Path, base: str, head: str, *, deadline: float | None = None) -> None:
    """Fetch the base-side blobs of changed files in one promisor request.

    A blobless clone materializes only HEAD's tree (with or without a sparse
    checkout), so the changed files' blobs at the merge base are absent. Every
    fast check that inspects a changed file's base version (new-file-headers,
    deferred-work-markers, deployment-secret-boundary, ...) otherwise triggers
    its own lazy promisor fetch per file: dozens of sequential HTTPS round
    trips, which in Backend Emulator Proofs run 50422072258 attempt 1 pushed
    the 3-minute Stage 1 step past its timeout on a commit that passed on
    attempt 2. One diff over the changed paths, including deleted ones, makes
    git batch all missing base blobs into a single fetch. A full non-blobless
    checkout resolves the same diff locally.
    """
    changed = changed_paths(root, base, head, diff_filter="ACMRTD")
    if not changed:
        return
    merge_base = git(root, "merge-base", base, head).strip()
    git_with_fetch_retry(
        root,
        "--literal-pathspecs", "diff", "--numstat", "--no-renames", merge_base, "--", *changed,
        operation="base-blob hydration",
        deadline=deadline,
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", required=True, help="Diff base (a ref or SHA reachable in this checkout)")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--root", type=Path)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    root = (args.root or Path(git(Path.cwd(), "rev-parse", "--show-toplevel").strip())).resolve()
    if not args.base.strip():
        print("FAIL: Stage 1 preflight needs a diff base; the workflow did not resolve one.", file=sys.stderr)
        return 2
    head, original = args.head, None
    deadline = time.monotonic() + CHECKOUT_FETCH_RETRY_DEADLINE_SECONDS
    try:
        try:
            ensure_base(root, args.base, deadline=deadline)
            head, original = refresh_stale_merge_ref(root, args.base, head, deadline=deadline)
            added = widen_sparse_checkout(root, args.base, head, deadline=deadline)
            hydrate_base_blobs(root, args.base, head, deadline=deadline)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            print(f"FAIL: could not prepare the Stage 1 checkout: {exc}", file=sys.stderr)
            return 2
        if added:
            print(f"Stage 1: widened the sparse checkout by {added} pattern(s) for the fast tier.", flush=True)
        command = [
            sys.executable,
            str(SCRIPT_DIR / "run_checks.py"),
            "--lane",
            "ci",
            "--tier",
            "fast",
            "--skip-pr-body-checks",
            "--root",
            str(root),
            "--base",
            args.base,
            "--head",
            head,
        ]
        return subprocess.run(command, cwd=root, check=False).returncode
    finally:
        # Later steps in the job (ci-tier, unit scope) expect the commit the workflow checked out.
        if original:
            git_with_fetch_retry(
                root, "checkout", "-q", "--detach", original, operation="merge-ref restore", deadline=deadline
            )

if __name__ == "__main__":
    raise SystemExit(main())
