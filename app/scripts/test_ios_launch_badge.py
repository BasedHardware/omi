import hashlib
import os
from pathlib import Path
import tempfile
import unittest

from patch_ios_launch_badge import EAGER, LAZY, ORIGINAL, SOURCE, patch_file

PODS = Path(os.environ.get("PODS_ROOT", Path(__file__).resolve().parents[1] / "ios/Pods"))


class LaunchBadgeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / SOURCE
        self.path.parent.mkdir(parents=True)

    def test_drift_rejected_before_writing(self):
        self.path.write_bytes(EAGER)
        for version in ("0.12.1", "0.12.2"):
            with self.assertRaises(ValueError):
                patch_file(self.root, version)
        self.assertEqual(self.path.read_bytes(), EAGER)

    @unittest.skipUnless((PODS / SOURCE).is_file(), "requires IosAwnCore pod")
    def test_only_extension_syncs_at_registration(self):
        original = (PODS / SOURCE).read_bytes().replace(LAZY, EAGER)
        self.assertEqual(hashlib.sha256(original).hexdigest(), ORIGINAL)
        self.path.write_bytes(original)
        for _ in range(2):
            patch_file(self.root, "0.12.1")
            self.assertEqual(self.path.read_bytes(), original.replace(EAGER, LAZY))


if __name__ == "__main__":
    unittest.main()
