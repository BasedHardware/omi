#!/usr/bin/env python3
"""Verify omi-deployer's authorization before opening the prod environment."""

import base64
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

TOKEN = re.compile(r"([0-9]{10})\.([A-Za-z0-9+/]{86}==)")
WORKFLOW = "BasedHardware/omi/.github/workflows/gcp_admin.yml@refs/heads/main"
MAX_AGE_SECONDS = 600


def admitted(env):
    if env.get("ADMIN_DEPLOY_ENVIRONMENT") == "development":
        return True
    if (env.get("ADMIN_DEPLOY_ENVIRONMENT") != "prod"
            or env.get("GITHUB_WORKFLOW_REF") != WORKFLOW
            or env.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
            or env.get("GITHUB_RUN_ATTEMPT") != "1"):
        return False
    sha = env.get("GITHUB_SHA", "")
    # The deployer v1 receipt binds the product to the dispatched main revision.
    if env.get("ADMIN_DEPLOY_PRODUCT_SOURCE", "") not in ("", sha):
        return False
    token = TOKEN.fullmatch(env.get("ADMIN_DEPLOY_AUTHORIZATION", ""))
    public_key = env.get("ADMIN_DEPLOY_PUBLIC_KEY")
    if not re.fullmatch(r"[0-9a-f]{40}", sha) or not token or not public_key:
        return False
    expires, signature = token.groups()
    if not 0 < int(expires) - int(time.time()) <= MAX_AGE_SECONDS:
        return False

    # This message format is shared with omi-workspace's admin reader gate.
    message = f"omi-admin-deploy-v1\n{WORKFLOW}\nprod\n{sha}\n{expires}\n"
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        (root / "message").write_text(message, encoding="ascii")
        (root / "signature").write_bytes(base64.b64decode(signature, validate=True))
        (root / "public.pem").write_text(public_key, encoding="utf-8")
        return subprocess.run(
            ["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", "public.pem",
             "-rawin", "-in", "message", "-sigfile", "signature"],
            cwd=root, capture_output=True, timeout=10,
        ).returncode == 0


def main():
    try:
        if admitted(os.environ):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                print(f"environment={os.environ['ADMIN_DEPLOY_ENVIRONMENT']}", file=output)
            return 0
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    print("Admin deployment requires a valid omi-deployer authorization for this production candidate.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
