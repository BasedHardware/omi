#!/usr/bin/env python3
"""Run the manifest's workflow checks for the local pre-push hook."""

import os
import sys
import tempfile
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".github" / "scripts"))

from pr_preflight import resolve_pr_metadata
from run_checks import Check, MANIFEST_RELATIVE_PATH, detect_platform, execute_checks, load_manifest, resolve_checks


def workflow_checks(files: list[str]) -> Iterator[Check]:
    manifest = load_manifest(ROOT / MANIFEST_RELATIVE_PATH)
    for check in resolve_checks(manifest, files, "local", platform=detect_platform()):
        if check.id == "backend-runtime-image-source-closure":
            # Workflow changes can affect image usage, but can't add imports
            # to entrypoints or change Dockerfile source closure.
            for command in ("check-workflows", "check-roles"):
                yield replace(check, id=f"runtime-image-{command}", command=(*check.command[:-1], command))
        else:
            yield check


def main(changed_files: Path, base: str, branch: str) -> int:
    checks = list(workflow_checks(changed_files.read_text(encoding="utf-8").splitlines()))
    try:
        metadata = resolve_pr_metadata(ROOT, body_file=None, repository=None, pr_number=None, event_payload_file=None)
    except RuntimeError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory(prefix="omi-pre-push-workflows-") as temp:
        body_path = Path(temp) / "pr-body.txt"
        body_path.write_text(metadata.body if metadata else "", encoding="utf-8")
        return execute_checks(
            ROOT,
            checks,
            changed_files_path=changed_files,
            base=base,
            head="HEAD",
            pr_body_file=body_path,
            skip_changelog=branch.startswith("changelog/v") or os.getenv("PRE_PUSH_SKIP_DESKTOP_CHANGELOG") == "1",
            keep_going=not any(
                os.getenv(name, "").lower() in {"0", "false"} for name in ("OMI_PREFLIGHT_ALL", "PRE_PUSH_PREFLIGHT_ALL")
            ),
        )


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), sys.argv[2], sys.argv[3]))
