#!/usr/bin/env python3
"""Stage 1 of the PR CI funnel: run the manifest's fast tier before heavy jobs start.

The first job of each heavy PR workflow calls this before it fans out to test
shards, emulators or macOS runners, so a diff that fails a cheap, diff-scoped
contract stops there instead of after the expensive jobs. Hygiene still runs
every check, including the PR-body ones this stage skips: a body edit re-runs
PR Metadata, not these workflows, so a body-dependent verdict here could not be
cleared by fixing the body.

Several first jobs check out only what they read (a sparse, blobless tree).
The fast checks read the changed files plus a fixed set of support paths, so a
sparse checkout is widened to exactly those before the checks run; a blobless
clone then fetches only their blobs instead of hydrating the ~1 GB tree.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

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


def ensure_base(root: Path, base: str) -> None:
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
    git(root, "fetch", "--no-tags", "--filter=blob:none", "origin", f"+refs/heads/{branch}:refs/remotes/{base}")


def widen_sparse_checkout(root: Path, base: str, head: str) -> int:
    """Widen an active sparse checkout to the fast tier's inputs; returns the pattern count added."""
    if not git_config_bool(root, "core.sparseCheckout"):
        return 0
    cone = git_config_bool(root, "core.sparseCheckoutCone")
    existing = current_patterns(root, cone)
    changed = changed_paths(root, base, head)
    patterns = widened_patterns(
        existing, [*fast_tier_command_paths(root), *touched_package_roots(changed), *changed]
    )
    git(root, "sparse-checkout", "set", "--no-cone", "--stdin", stdin="".join(f"{line}\n" for line in patterns))
    return len(patterns) - len(existing)


def hydrate_base_blobs(root: Path, base: str, head: str) -> None:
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
    subprocess.run(
        ["git", "--literal-pathspecs", "diff", "--numstat", "--no-renames", merge_base, "--", *changed],
        cwd=root,
        check=True,
        stdout=subprocess.DEVNULL,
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
    try:
        ensure_base(root, args.base)
        added = widen_sparse_checkout(root, args.base, args.head)
        hydrate_base_blobs(root, args.base, args.head)
    except subprocess.CalledProcessError as exc:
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
        args.head,
    ]
    return subprocess.run(command, cwd=root, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
