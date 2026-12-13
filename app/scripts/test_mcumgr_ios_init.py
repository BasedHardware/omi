#!/usr/bin/env python3
"""The vendored mcumgr_flutter iOS plugin keeps its first-attempt initialization fix."""

from pathlib import Path
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "packages/mcumgr_flutter/ios/Classes/SwiftMcumgrFlutterPlugin.swift"


class McumgrIosInitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = SOURCE.read_text()

    def test_the_request_is_queued_before_the_central_can_report_its_state(self):
        self.assertIn(
            "initManagerResultQueue.enqueue((call: call, result: result))\n"
            "            centralManager = CBCentralManager(delegate: self, queue: nil)",
            self.source,
        )
        self.assertNotIn("centralManager = CBCentralManager()", self.source)

    def test_an_accessory_grant_counts_and_a_missing_peripheral_is_retried_once(self):
        self.assertIn('transports?.contains("Bluetooth") == true', self.source)
        self.assertIn("case .unauthorized where !supportsAccessoryBluetooth", self.source)
        self.assertEqual(self.source.count(".milliseconds(250)"), 1)
        self.assertIn("retryRetrieval: false", self.source)


if __name__ == "__main__":
    unittest.main()
