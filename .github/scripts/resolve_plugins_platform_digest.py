#!/usr/bin/env python3
"""Resolve the production plugins platform digest from an immutable registry image."""

import argparse
import json
import subprocess
import sys

from app_candidate_probe import registry_lineage, run


def resolve_platform_digest(image_reference: str) -> str:
    runtime = registry_lineage(image_reference)["runtime_image"]
    # Direct manifests have no platform descriptor. Check the runnable config
    # for both direct manifests and children selected from an index.
    config = json.loads(
        run("docker", "buildx", "imagetools", "inspect", "--format", "{{json .Image}}", runtime["reference"])
    )
    if not isinstance(config, dict) or (config.get("os"), config.get("architecture")) != ("linux", "amd64"):
        raise RuntimeError("runnable image config must declare linux/amd64")
    return runtime["digest"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image_reference")
    args = parser.parse_args()
    try:
        print(resolve_platform_digest(args.image_reference))
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as error:
        print(f"Plugins platform digest resolution failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
