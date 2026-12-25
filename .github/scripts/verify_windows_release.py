"""Check the public download and electron-updater payload before publishing NSIS assets."""

import base64
import hashlib
import sys
from pathlib import Path

import yaml


def verify_release(dist: Path, version: str) -> None:
    name = f"Omi-for-Windows-Setup-{version}.exe"
    installer = dist / name
    manifest = yaml.safe_load((dist / "latest.yml").read_text(encoding="utf-8"))
    if manifest["version"] != version or manifest["path"] != name:
        raise ValueError("latest.yml version/path does not match the Windows release")
    [entry] = manifest["files"]
    if entry["url"] != name or entry["size"] != installer.stat().st_size:
        raise ValueError("latest.yml files must identify the exact versioned installer")
    if not (dist / f"{name}.blockmap").stat().st_size:
        raise ValueError("empty Windows installer blockmap")

    for path in (installer, dist / "omi-setup.exe"):
        with path.open("rb") as stream:
            digest = base64.b64encode(hashlib.file_digest(stream, "sha512").digest()).decode()
        if digest != entry["sha512"] or digest != manifest["sha512"]:
            raise ValueError(f"{path.name} SHA-512 does not match latest.yml")


if __name__ == "__main__":
    verify_release(Path(sys.argv[1]), sys.argv[2])
