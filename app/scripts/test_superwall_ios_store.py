"""Run on macOS after pod install, or point PODS_ROOT at a pristine 4.18.3 install."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from patch_superwall_ios_store import SOURCE, patch_file

PODS = Path(os.environ.get("PODS_ROOT", Path(__file__).resolve().parents[1] / "ios/Pods"))


class SuperwallStoreTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / SOURCE
        self.path.parent.mkdir(parents=True)

    def test_rejects_upgrade_and_drift_without_writing(self):
        self.path.write_bytes(b"var store: ProductStore = .appStore")
        with self.assertRaisesRegex(ValueError, "review or remove"):
            patch_file(self.root, "4.19.0")
        with self.assertRaisesRegex(ValueError, "source changed"):
            patch_file(self.root, "4.18.3")
        self.assertEqual(self.path.read_bytes(), b"var store: ProductStore = .appStore")

    def test_rejects_linked_source(self):
        self.path.symlink_to(self.root / "external.swift")
        with self.assertRaisesRegex(ValueError, "linked"):
            patch_file(self.root, "4.18.3")

    @unittest.skipUnless((PODS / SOURCE).is_file(), "requires SuperwallKit pod")
    def test_transaction_store(self):
        self.path.write_bytes((PODS / SOURCE).read_bytes())
        self.path.chmod(0o444)
        patch_file(self.root, "4.18.3")
        first = self.path.stat()
        patch_file(self.root, "4.18.3")
        self.assertEqual(self.path.stat().st_ino, first.st_ino)
        self.assertEqual(first.st_mode & 0o777, 0o444)

        # Exercise the patched Swift with the pod's real store names.
        source = self.path.read_text()
        start = source.index("    var store: ProductStore")
        fields = source[start:source.index("    var canImplicitlyTriggerPaywall", start)]
        self.assertIn('"store": resolvedStore.description', source)
        stores = PODS / "SuperwallKit/Sources/SuperwallKit/Models/Product/ProductStore.swift"
        harness = self.root / "main.swift"
        harness.write_text(stores.read_text() + """
struct Product { let isCustomProduct: Bool }
struct Transaction {
    let product: Product?
""" + fields + """
    var name: String { resolvedStore.description }
}
let custom = Product(isCustomProduct: true)
precondition(Transaction(product: custom).name == "CUSTOM")
precondition(Transaction(product: Product(isCustomProduct: false)).name == "APP_STORE")
precondition(Transaction(product: nil).name == "APP_STORE")
precondition(Transaction(product: custom, store: .stripe).name == "STRIPE")
precondition(Transaction(product: custom, store: .appStore).name == "APP_STORE")
precondition(Transaction(product: nil, store: .paddle).name == "PADDLE")
""")
        subprocess.run(["swift", "-module-cache-path", str(self.root / "modules"), str(harness)], check=True)


if __name__ == "__main__":
    unittest.main()
