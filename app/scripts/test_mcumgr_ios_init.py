#!/usr/bin/env python3
"""Check the patch against the actual pinned pub dependency."""

import json
from pathlib import Path
import tempfile
import unittest
from urllib.parse import unquote, urlparse

import hashlib

from patch_mcumgr_ios_init import INIT_PATCHED_SHA256, ORIGINAL_SHA256, REPLACEMENTS, _apply, patch, patch_file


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
            self.assertIn(
                b"asyncAfter(deadline: .now() + .seconds(2)) { [weak self] in\n"
                b"                guard let self, central.state != .poweredOn else { return }",
                patched,
            )
            patch_file(path)
            self.assertEqual(path.read_bytes(), patched)

    def test_cache_patched_by_the_first_stage_upgrades_to_the_same_output(self):
        # Pod install patches the pub cache in place, so machines already hold the first stage.
        digest = hashlib.sha256(self.source).hexdigest()
        if digest == INIT_PATCHED_SHA256:
            init_patched = self.source
        elif digest == ORIGINAL_SHA256:
            init_patched = _apply(self.source.decode(), REPLACEMENTS).encode()
        else:
            self.skipTest("pub cache already holds the final patch")
        self.assertEqual(hashlib.sha256(init_patched).hexdigest(), INIT_PATCHED_SHA256)
        self.assertEqual(patch(init_patched), patch(self.source))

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
