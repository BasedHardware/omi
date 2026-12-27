"""Backport only Superwall-iOS 4.19.0's transaction store resolution to 4.18.3."""

import hashlib
from pathlib import Path
import sys
import tempfile

SOURCE = Path("SuperwallKit/Sources/SuperwallKit/Analytics/Internal Tracking/Trackable Events/TrackableSuperwallEvent.swift")
ORIGINAL_SHA256 = "a4e52d80b09b9206f2e354f71eef7a3986c9d4f5df76e634c2d0c8bd1315e62c"
PATCHED_SHA256 = "38a1db7eaa30a7f8e4fb3ee1163d4335d84105657e4e4c2cdeb422e65736eb6e"

RESOLVER = b"""
    private var resolvedStore: ProductStore {
      if let store = store {
        return store
      }
      if product?.isCustomProduct == true {
        return .custom
      }
      return .appStore
    }
"""


def patch_file(pods: Path, version: str) -> None:
    if version != "4.18.3":
        raise ValueError(f"SuperwallKit {version}: review or remove the 4.18.3 store patch before upgrading")
    path = pods.resolve() / SOURCE
    if path.resolve() != path:
        raise ValueError("Refusing to patch a linked SuperwallKit source")
    source = path.read_bytes()
    digest = hashlib.sha256(source).hexdigest()
    if digest == PATCHED_SHA256:
        return
    if digest != ORIGINAL_SHA256:
        raise ValueError(f"SuperwallKit 4.18.3 source changed (SHA-256 {digest})")

    patched = source.replace(b"var store: ProductStore = .appStore", b"var store: ProductStore?")
    patched = patched.replace(b"    var demandTier: String?\n", b"    var demandTier: String?\n" + RESOLVER)
    patched = patched.replace(b'"store": store.description', b'"store": resolvedStore.description')
    if hashlib.sha256(patched).hexdigest() != PATCHED_SHA256:
        raise ValueError("Unexpected SuperwallKit patch output")

    # Replace the read-only pod file atomically without changing a cached inode.
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        output = Path(directory) / path.name
        output.write_bytes(patched)
        output.chmod(path.stat().st_mode)
        output.replace(path)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("Usage: patch_superwall_ios_store.py PODS_ROOT VERSION")
    try:
        patch_file(Path(sys.argv[1]), sys.argv[2])
    except (OSError, ValueError) as error:
        sys.exit(f"SuperwallKit iOS patch failed: {error}")
