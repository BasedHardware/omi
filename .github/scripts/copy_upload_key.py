#!/usr/bin/env python3
"""Copy the Play upload key into one new secure Codemagic variable group.

One-time tool, removed after its run. The key must first sign a throwaway file with
the expected certificate. Only then a new group is created: an existing group stops
the run, and a group this run could not finish is deleted again.

The repository and its logs are public: no value, response body or key alias is
printed. The key and both passwords are never command arguments.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import resign_codemagic_bundle as resign  # noqa: E402

API = "https://codemagic.io/api/v3"
GROUP = "android_upload_key"
PAGE_SIZE = 100


class CopyError(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the token or the key to another address."""

    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None


OPENER = urllib.request.build_opener(_NoRedirect)


def _call(method: str, path: str, token: str, body: Any = None) -> Any:
    request = urllib.request.Request(
        f"{API}{path}",
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"x-auth-token": token, "Content-Type": "application/json"},
    )
    try:
        with OPENER.open(request, timeout=60) as response:
            payload = response.read()
        return json.loads(payload) if payload else None
    except urllib.error.HTTPError as error:
        # The response body may repeat what was sent, so only the status is shown.
        raise CopyError(f"Codemagic answered {error.code} to {method} {path}") from None
    except (OSError, ValueError, http.client.HTTPException) as error:
        raise CopyError(f"Codemagic {method} {path} failed: {type(error).__name__}") from None


def _list(path: str, token: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    page = 1
    while True:
        payload = _call("GET", f"{path}?page_size={PAGE_SIZE}&page={page}", token)
        try:
            items += payload["data"]
            if page >= payload["total_pages"]:
                return items
        except (KeyError, TypeError):
            raise CopyError(f"Codemagic returned no list for {path}") from None
        page += 1


def prove_key(expected_sha1: str, env: dict[str, str]) -> None:
    """Sign a throwaway file, so the certificate, the alias and both passwords are all proven."""
    with tempfile.TemporaryDirectory(prefix="upload-key.", dir=env.get("RUNNER_TEMP")) as directory:
        probe = Path(directory) / "probe.zip"
        with zipfile.ZipFile(probe, "w") as archive:
            archive.writestr("probe.txt", "probe")
        resign.sign(probe, expected_sha1, env)


def write_group(app_id: str, name: str, values: dict[str, str], token: str) -> str:
    groups = f"/apps/{app_id}/variable-groups"
    if any(group.get("name") == name for group in _list(groups, token)):
        raise CopyError(f"group {name} already exists, nothing was written")
    created = _call("POST", groups, token, {"name": name})
    try:
        group_id = created["data"]["id"]
    except (KeyError, TypeError):
        raise CopyError(f"Codemagic returned no id for {name}: look for an empty group") from None
    variables = f"/variable-groups/{group_id}/variables"
    try:
        body = {"secure": True, "variables": [{"name": key, "value": value} for key, value in values.items()]}
        _call("POST", variables, token, body)
        stored = _list(variables, token)
        # A secure variable never shows its value.
        if sorted((item["name"], item["secure"], item["value"]) for item in stored) != [
            (key, True, None) for key in sorted(values)
        ]:
            raise CopyError(f"{name} does not hold exactly the expected secure variables")
    except BaseException as error:
        reason = str(error) if isinstance(error, CopyError) else type(error).__name__
        try:
            _call("DELETE", f"/variable-groups/{group_id}", token)
        except CopyError as cleanup:
            raise CopyError(f"{reason}; delete group {group_id} by hand: {cleanup}") from None
        raise CopyError(f"{reason}; the new group was deleted") from None
    return group_id


def copy(expected_sha1: str, env: dict[str, str]) -> str:
    token = env.get("CODEMAGIC_API_TOKEN", "")
    if not token:
        raise CopyError("missing CODEMAGIC_API_TOKEN")
    prove_key(expected_sha1, env)
    values = {name: env[name] for name in resign.KEY_SETTINGS}
    # One line, so the reader does not depend on how the secret was wrapped.
    keystore = base64.b64decode(values["ANDROID_UPLOAD_KEYSTORE_BASE64"])
    values["ANDROID_UPLOAD_KEYSTORE_BASE64"] = base64.b64encode(keystore).decode()
    group_id = write_group(resign.CODEMAGIC_APP_ID, GROUP, values, token)
    return f"group={GROUP} id={group_id} secure_variables={len(values)} sha1={expected_sha1}"


def main() -> int:
    try:
        report = copy(os.environ.get("PLAY_UPLOAD_CERT_SHA1", ""), dict(os.environ))
    except (CopyError, resign.ResignError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1
    line = f"upload_key_copy {report}"
    print(line)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as output:
            output.write(f"{line}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
