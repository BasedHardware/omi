#!/usr/bin/env python3
"""Check the patch against the actual pinned pub dependency."""

import json
from pathlib import Path
import tempfile
import unittest
from urllib.parse import unquote, urlparse

from patch_mcumgr_ios_init import patch, patch_file


class McumgrIosInitPatchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config = Path(__file__).resolve().parents[1] / ".dart_tool/package_config.json"
        packages = json.loads(config.read_text())["packages"]
        uri = next(pkg["rootUri"] for pkg in packages if pkg["name"] == "mcumgr_flutter")
        parsed = urlparse(uri)
        root = Path(unquote(parsed.path)) if parsed.scheme == "file" else config.parent / unquote(uri)
        cls.source = (root / "ios/Classes/SwiftMcumgrFlutterPlugin.swift").read_bytes()

    def test_pinned_source_is_patched_idempotently(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "SwiftMcumgrFlutterPlugin.swift"
            path.write_bytes(self.source)
            patch_file(path)
            patched = path.read_bytes()
            pattern = (
                b"initManagerResultQueue.enqueue((call: call, result: result))\n"
                b"            centralManager = CBCentralManager(delegate: self, queue: nil)"
            )
            self.assertIn(pattern, patched)
            self.assertIn(b'transports?.contains("Bluetooth") == true', patched)
            self.assertIn(b"retryRetrieval: false", patched)
            patch_file(path)
            self.assertEqual(path.read_bytes(), patched)

    def test_drift_leaves_source_untouched(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "SwiftMcumgrFlutterPlugin.swift"
            drifted = patch(self.source).replace(b"milliseconds(250)", b"milliseconds(251)")
            path.write_bytes(drifted)
            with self.assertRaisesRegex(ValueError, "Swift source changed"):
                patch_file(path)
            self.assertEqual(path.read_bytes(), drifted)
        with self.assertRaises(ValueError):
            patch(self.source + b"\n")


if __name__ == "__main__":
    unittest.main()
