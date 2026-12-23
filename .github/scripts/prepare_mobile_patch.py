#!/usr/bin/env python3
"""Reconstruct a Dart-only QA candidate without changing the checkout or issuing a release."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


def git(*args: str, index: str | None = None, data: bytes | None = None) -> bytes:
    env = os.environ.copy()
    if index:
        env["GIT_INDEX_FILE"] = index
    return subprocess.check_output(["git", "--no-replace-objects", *args], env=env, input=data, stderr=subprocess.PIPE)


CUSTODY_DOC = "app/lib/services/wals/CUSTODY.md"
# Repository records that CI makes a flagged Dart fix change in the same PR. None is an
# app build input, so the candidate keeps the store source's copy of each.
RECORDS = (
    CUSTODY_DOC,
    "backend/docs/feature-flag-registry.md",
    "config/feature-flags.yaml",
    "web/admin/docs/posthog-events.md",
)


# Codemagic runs the candidate's own workflow and patch tooling, so a candidate
# on an older store base carries current main's copy of exactly these files.
# None of them reaches the compiled app; shorebird_patch_args.sh exempts the
# app/scripts ones from its diff guard and keeps every other build input.
RELEASE_TOOLING = (
    "codemagic.yaml",
    ".github/scripts/fixtures/codemagic_workflow_contract/v1.json",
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
    """Apply reviewed changes in main order. The caller supplies every cumulative fix."""
    chain = [base, *fixes]
    if not fixes or any(not re.fullmatch("[0-9a-f]{40}", rev) for rev in chain):
        raise ValueError("Supply full commit SHAs for the store source and at least one fix")
    history = git("rev-list", "--first-parent", "refs/remotes/origin/main").decode().splitlines()
    positions = {sha: i for i, sha in enumerate(history)}
    if not all(sha in positions for sha in chain):
        raise ValueError("Every SHA must be on the first-parent history of origin/main")
    if any(positions[a] <= positions[b] for a, b in zip(chain, fixes)):
        raise ValueError("Expected distinct fixes in merge order after the store source")

    with tempfile.TemporaryDirectory() as tmp:
        index = str(Path(tmp) / "index")
        git("read-tree", base, index=index)
        for fix in fixes:
            pair = (fix + "^1", fix)
            changes = git("diff", "--raw", "-z", "--no-renames", *pair).split(b"\0")
            has_code = False
            for header, path in zip(changes[::2], changes[1::2]):
                before, after = header.lstrip(b":").split()[:2]
                if {before, after} - {b"100644", b"000000"}:
                    raise ValueError(f"Unexpected file mode for {path!r}")
                if path in {record.encode() for record in RECORDS}:
                    continue
                if path.startswith(b"app/lib/") and path.endswith(b".dart"):
                    has_code = True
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
            )
            git("apply", "--cached", "--whitespace=nowarn", index=index, data=diff)
        tooling = git("ls-tree", "-z", "refs/remotes/origin/main", "--", *RELEASE_TOOLING)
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", help="Store build's pinned main SHA")
    parser.add_argument("fixes", nargs="+", help="All required main merge SHAs, oldest first")
    parser.add_argument("--create-branch", action="store_true", help="Create a local release/ota-* ref for testing")
    args = parser.parse_args()
    try:
        print(json.dumps(prepare(args.base, args.fixes, create_branch=args.create_branch), indent=2))
    except (ValueError, subprocess.CalledProcessError) as exc:
        detail = (
            exc.stderr.decode(errors="replace").strip() if isinstance(exc, subprocess.CalledProcessError) else str(exc)
        )
        parser.exit(1, f"Cannot prepare mobile candidate: {detail}\n")
