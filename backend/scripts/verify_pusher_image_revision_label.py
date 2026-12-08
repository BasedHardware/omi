"""Refuse a Pusher image whose registry config does not name its source commit.

The development qualification publishes the fat Pusher image, and production
admission later reads that immutable digest back from the registry with its own
identity. A digest alone does not say which source produced the image, so the
development lane stamps ``org.opencontainers.image.revision`` with the full
checked-out SHA at build time (``docker build --label ...``) and this guard
re-reads the label from the pushed digest before any deployment or qualification
receipt may be recorded.

SCA-6392: the qualified fat image carried no source label, so a production
admission that only had the digest could not bind the running image to a commit.
A missing label, a truncated (short) SHA, or a SHA that is not the checked-out
source all fail closed here — after the push, before the receipt.

The registry read is the same ``docker buildx imagetools inspect``
``resolve_service_images.py`` uses, addressed by digest, so the guard reads
exactly the immutable artifact that was pushed.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

REVISION_LABEL = "org.opencontainers.image.revision"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")

Inspector = Callable[[str], dict[str, Any]]


class RevisionLabelError(ValueError):
    """The pushed digest cannot prove the checked-out source that built it."""


def inspect_image_config(ref: str) -> dict[str, Any]:
    result = subprocess.run(
        ["docker", "buildx", "imagetools", "inspect", ref, "--format", "{{json .Image.Config}}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        raise RevisionLabelError(f"cannot read the image config of {ref}: {result.stderr.strip()}")
    try:
        value = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise RevisionLabelError(f"{ref}: unreadable image config ({error})") from error
    if value is None:
        # A multi-arch index renders .Image.Config as null; the Pusher lane
        # pushes one amd64 manifest, so null means the artifact is not the one
        # this guard can bind.
        raise RevisionLabelError(f"{ref} has no single-image config to read")
    if not isinstance(value, dict):
        raise RevisionLabelError(f"{ref}: image config is {type(value).__name__}, not an object")
    return value


def verify(
    repository: str,
    digest: str,
    expected_sha: str,
    *,
    inspect: Inspector = inspect_image_config,
) -> str:
    """Return ``repository@digest`` once its revision label names ``expected_sha``."""
    if not DIGEST_RE.fullmatch(digest):
        raise RevisionLabelError(f"{digest!r} is not sha256:<64 lowercase hex>")
    if not SHA_RE.fullmatch(expected_sha):
        raise RevisionLabelError(f"{expected_sha!r} is not the full 40-character checked-out commit SHA")
    reference = f"{repository}@{digest}"
    config = inspect(reference)
    if not isinstance(config, dict):
        raise RevisionLabelError(f"{reference} has no image config to read")
    labels = config.get("Labels") or {}
    revision = labels.get(REVISION_LABEL)
    if revision is None or revision == "":
        raise RevisionLabelError(
            f"{reference} carries no {REVISION_LABEL} label: the build did not stamp its source commit, "
            "so neither qualification nor production admission can bind this digest to a SHA"
        )
    if revision != expected_sha:
        raise RevisionLabelError(
            f"{reference} is labelled revision {revision!r}, not the checked-out source {expected_sha}"
        )
    return reference


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repository", required=True, help="image repository, e.g. gcr.io/<project>/pusher")
    parser.add_argument("--digest", required=True, help="the exact digest the build pushed")
    parser.add_argument("--expected-sha", required=True, help="the full checked-out source commit SHA")
    args = parser.parse_args(argv)
    try:
        reference = verify(args.repository, args.digest, args.expected_sha, inspect=inspect_image_config)
    except RevisionLabelError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(f"Verified {REVISION_LABEL}={args.expected_sha} on pushed {reference}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
