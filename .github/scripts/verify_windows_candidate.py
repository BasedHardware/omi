"""Record one unsigned Windows QA build after checking both installer paths."""

import hashlib
import json
import sys
from pathlib import Path

import yaml

from verify_windows_release import verify_release


def verify_candidate(dist: Path, source: str) -> None:
    verify_release(dist, "1.0.1")
    config = yaml.safe_load((dist / "win-unpacked/resources/app-update.yml").read_text(encoding="utf-8"))
    if "publisherName" in config or config.get("updaterCacheDirName") != "omi-windows-updater":
        raise ValueError("unexpected publisher or updater cache identity")
    manifest = yaml.safe_load((dist / "latest.yml").read_text(encoding="utf-8"))
    if "packages" in manifest or "stagingPercentage" in manifest:
        raise ValueError("expected one full installer without rollout settings")
    installer = "Omi-for-Windows-Setup-1.0.1.exe"
    hashes = {}
    for name in (installer, installer + ".blockmap", "omi-setup.exe", "latest.yml"):
        with (dist / name).open("rb") as stream:
            hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    receipt = {"source": source, "profile": "production", "signed": False, "sha256": hashes}
    text = json.dumps(receipt, indent=2, sort_keys=True)
    (dist / "candidate.json").write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    verify_candidate(Path(sys.argv[1]), sys.argv[2])
