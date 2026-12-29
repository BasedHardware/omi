#!/usr/bin/env python3
"""Replace the upload signature on a finished Codemagic Android bundle.

Codemagic builds the store bundle as a Shorebird release but can hold an upload key
Google Play no longer accepts. `download` fetches the bundle of one build and stops
unless its sha256 is the expected one. `sign` replaces only the signature, then proves
that every other file is unchanged and that the new certificate is the expected one.

The repository and its logs are public: tool output is printed with the key's alias
and passwords removed, and the key file exists only while `sign` runs.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Sequence

CODEMAGIC_API = "https://api.codemagic.io"
CODEMAGIC_APP_ID = "66c95e6ec76853c447b8bcbb"
CODEMAGIC_WORKFLOW = "android-internal-auto"
KEY_SETTINGS = ("ANDROID_UPLOAD_KEYSTORE_BASE64", "CM_KEYSTORE_PASSWORD", "CM_KEY_ALIAS", "CM_KEY_PASSWORD")
SIGNATURE_FILE = re.compile(r"META-INF/(?:MANIFEST[.]MF|SIG-[^/]*|[^/]*[.](?:SF|RSA|DSA|EC))", re.IGNORECASE)
NEW_SIGNATURE = {"META-INF/MANIFEST.MF", "META-INF/PLAYKEY.SF", "META-INF/PLAYKEY.RSA"}


class ResignError(Exception):
    pass


def _open(url: str, token: str):
    request = urllib.request.Request(url)
    # An unredirected header stays with Codemagic when the artifact redirects to storage.
    request.add_unredirected_header("x-auth-token", token)
    return urllib.request.urlopen(request, timeout=60)


def bundle_artifact(payload: dict[str, Any], build_id: str) -> dict[str, Any]:
    """Return the one bundle of a finished internal build of main."""
    build = payload.get("build")
    if not isinstance(build, dict):
        raise ResignError("Codemagic returned no build")
    expected = {
        "_id": build_id,
        "appId": CODEMAGIC_APP_ID,
        "fileWorkflowId": CODEMAGIC_WORKFLOW,
        "branch": "main",
        "tag": None,
        "status": "finished",
    }
    wrong = [f"{key}={build.get(key)!r}" for key, value in expected.items() if build.get(key) != value]
    if wrong:
        raise ResignError(f"not a finished {CODEMAGIC_WORKFLOW} build of main: {', '.join(wrong)}")
    bundles = [item for item in build.get("artefacts") or [] if str(item.get("name")).endswith(".aab")]
    if len(bundles) != 1:
        raise ResignError(f"expected exactly one .aab, found {len(bundles)}")
    url = bundles[0].get("url")
    if not isinstance(url, str) or not re.fullmatch(
        re.escape(CODEMAGIC_API) + r"/artifacts/[a-f0-9-]{36}/[a-f0-9-]{36}/[A-Za-z0-9_-]+[.]aab", url
    ):
        raise ResignError("unexpected bundle address")
    return bundles[0]


def download(build_id: str, sha256: str, target: Path, token: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{24}", build_id):
        raise ResignError("the Codemagic build id is 24 lowercase hex characters")
    if not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise ResignError("the bundle sha256 is 64 lowercase hex characters")
    if not token:
        raise ResignError("missing CODEMAGIC_API_TOKEN")
    target.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    size = 0
    try:
        with _open(f"{CODEMAGIC_API}/builds/{build_id}", token) as response:
            artifact = bundle_artifact(json.loads(response.read()), build_id)
        with _open(artifact["url"], token) as response, target.open("wb") as output:
            while chunk := response.read(1024 * 1024):
                size += len(chunk)
                digest.update(chunk)
                output.write(chunk)
    except (OSError, ValueError, http.client.HTTPException) as error:
        raise ResignError(f"Codemagic download failed: {error}") from error
    if digest.hexdigest() != sha256:
        target.unlink()
        raise ResignError(f"bundle sha256 is {digest.hexdigest()}, expected {sha256}")
    return f"version={artifact.get('versionName')} build_number={artifact.get('versionCode')} bytes={size}"


def read_bundle(bundle: Path) -> tuple[dict[str, str], set[str]]:
    """Return {file: sha256} without the signature, and the signature file names."""
    contents: dict[str, str] = {}
    signature: set[str] = set()
    with zipfile.ZipFile(bundle) as archive:
        for entry in archive.infolist():
            if entry.filename in contents or entry.filename in signature:
                raise ResignError(f"{entry.filename} is in the bundle twice")
            if SIGNATURE_FILE.fullmatch(entry.filename):
                signature.add(entry.filename)
                continue
            with archive.open(entry) as stream:
                contents[entry.filename] = hashlib.file_digest(stream, "sha256").hexdigest()
    return contents, signature


def _run(command: Sequence[str], env: dict[str, str]) -> str:
    result = subprocess.run(
        list(command), env={**env, "LC_ALL": "C"}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    if result.returncode != 0:
        output = result.stdout
        for name in KEY_SETTINGS:
            if env.get(name):
                output = output.replace(env[name], "***")
        raise ResignError(f"{Path(command[0]).name} failed (exit {result.returncode}): {output.strip()[-2000:]}")
    return result.stdout


def certificate_sha1(bundle: Path, env: dict[str, str]) -> str:
    """Return every signing certificate, so an unsigned or doubly signed bundle never equals one fingerprint."""
    output = _run(["keytool", "-printcert", "-jarfile", str(bundle)], env)
    return " ".join(re.findall(r"^\s*SHA1: (\S+)\s*$", output, re.MULTILINE)) or "none"


def sign(bundle: Path, expected_sha1: str, env: dict[str, str]) -> str:
    if not re.fullmatch(r"(?:[0-9A-F]{2}:){19}[0-9A-F]{2}", expected_sha1):
        raise ResignError("PLAY_UPLOAD_CERT_SHA1 is not a full SHA1 fingerprint")
    missing = [name for name in KEY_SETTINGS if not env.get(name)]
    if missing:
        raise ResignError(f"missing release secrets: {', '.join(missing)}")
    contents, old_signature = read_bundle(bundle)
    old_sha1 = certificate_sha1(bundle, env)
    # TemporaryDirectory is readable by this user only and goes away on any error.
    with tempfile.TemporaryDirectory(prefix="upload-key.", dir=env.get("RUNNER_TEMP")) as directory:
        keystore = Path(directory) / "upload-keystore"
        try:
            keystore.write_bytes(base64.b64decode(env["ANDROID_UPLOAD_KEYSTORE_BASE64"]))
        except binascii.Error:
            raise ResignError("ANDROID_UPLOAD_KEYSTORE_BASE64 is not base64") from None
        if old_signature:
            _run(["zip", "-q", "-d", str(bundle), *sorted(old_signature)], env)
        _run(
            [
                "jarsigner", "-keystore", str(keystore),
                "-storepass:env", "CM_KEYSTORE_PASSWORD", "-keypass:env", "CM_KEY_PASSWORD",
                "-digestalg", "SHA-256", "-sigalg", "SHA256withRSA", "-sigfile", "PLAYKEY",
                str(bundle), env["CM_KEY_ALIAS"],
            ],
            env,
        )
    signed_contents, signature = read_bundle(bundle)
    if signed_contents != contents:
        changed = sorted({name for name, _ in signed_contents.items() ^ contents.items()})
        raise ResignError(f"signing changed {len(changed)} files, first: {changed[:5]}")
    if signature != NEW_SIGNATURE:
        raise ResignError(f"unexpected signature files: {sorted(signature)}")
    new_sha1 = certificate_sha1(bundle, env)
    with bundle.open("rb") as stream:
        signed_sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
    report = (
        f"previous_sha1={old_sha1} sha1={new_sha1} expected_sha1={expected_sha1} "
        f"unchanged_files={len(contents)} signed_sha256={signed_sha256}"
    )
    if new_sha1 != expected_sha1:
        raise ResignError(f"the signature is not from the Play upload key: {report}")
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    fetch = commands.add_parser("download")
    fetch.add_argument("--build-id", required=True)
    fetch.add_argument("--sha256", required=True)
    fetch.add_argument("--bundle", type=Path, required=True)
    resign = commands.add_parser("sign")
    resign.add_argument("--expected-sha1", required=True)
    resign.add_argument("--bundle", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "download":
            token = os.environ.get("CODEMAGIC_API_TOKEN", "")
            report = f"{download(args.build_id, args.sha256, args.bundle, token)} sha256={args.sha256}"
        else:
            report = sign(args.bundle, args.expected_sha1, dict(os.environ))
    except ResignError as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1
    line = f"android_bundle_{args.command} {report}"
    print(line)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as output:
            output.write(f"{line}\n\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
