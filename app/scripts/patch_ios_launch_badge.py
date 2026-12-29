"""Leave host badge reads lazy until IosAwnCore stops reading during registration."""

import hashlib
from pathlib import Path
import sys
import tempfile

SOURCE = Path("IosAwnCore/IosAwnCore/Classes/AwesomeNotifications.swift")
ORIGINAL = "c783cef91dd31161f8e8b4db8fe3b1802c853d785f462fa90f53d37fdd88c5fc"
PATCHED = "4900b0663c72862eeab109bf05c3ffa4e57aa807a9f9882297d0c0454765089b"
EAGER = b'        BadgeManager\n            .shared\n            .syncBadgeAmount()'
LAZY = b'        if SwiftUtils.isRunningOnExtension() { BadgeManager.shared.syncBadgeAmount() }'


def patch_file(pods: Path, version: str) -> None:
    path = pods.resolve() / SOURCE
    if version != "0.12.1" or path.resolve() != path:
        raise ValueError(f"Review IosAwnCore {version} and the launch badge patch")
    source = path.read_bytes()
    digest = hashlib.sha256(source).hexdigest()
    if digest == PATCHED:
        return
    patched = source.replace(EAGER, LAZY)
    if digest != ORIGINAL or hashlib.sha256(patched).hexdigest() != PATCHED:
        raise ValueError("Unexpected IosAwnCore 0.12.1 source")
    # Replace the local file without modifying a cached inode.
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        output = Path(directory) / path.name
        output.write_bytes(patched)
        output.chmod(path.stat().st_mode)
        output.replace(path)


if __name__ == "__main__":
    patch_file(Path(sys.argv[1]), sys.argv[2])
