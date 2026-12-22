"""Synthetic PostHog fixtures only."""

import unittest
from datetime import timedelta

from pendant_reconnect import CANCEL, CONNECTED, ELIGIBLE, SHOWN, instant, readout

START = instant("2026-12-01T00:00:00Z")


def row(uid, event, hours=0, **props):
    return {
        "distinct_id": uid,
        "event": event,
        "timestamp": "2027-02-01T00:00:00Z",  # SDK delivery may be late.
        "properties": {
            "client_app_profile": "production",
            "occurred_at": (START + timedelta(hours=hours)).isoformat(),
            "hardware_family": "friend_pendant" if props.get("type") == "friendPendant" else "omi_cv1",
            **props,
        },
    }


class ReconnectTest(unittest.TestCase):
    def test_first_enrollment_includes_unshown_and_uses_exact_occurrence_window(self):
        rows = [
            row("a", ELIGIBLE, 24, arm="treatment"),
            row("a", ELIGIBLE, arm="treatment"),
            row("b", ELIGIBLE, arm="holdout"),
            row("c", ELIGIBLE, arm="treatment"),
            row("d", ELIGIBLE, 1, arm="holdout"),
            row("e", ELIGIBLE, arm="holdout", client_app_profile="mobile_beta"),
            row("a", CONNECTED, 168, type="friendPendant"),
            row("a", CONNECTED, 168, type="friendPendant"),
            row("b", CONNECTED, -1, type="omi"),
            row("b", CONNECTED, 0, type="omi"),
            row("b", CONNECTED, 1, type="appleWatch"),
            row("b", CONNECTED, 1, type="omi", hardware_family="omi_devkit"),
            row("b", CONNECTED, 1, type="omi", hardware_family="omi_neo"),
            row("b", CONNECTED, 1, type="omi", hardware_family="omi_glass"),
            row("b", CONNECTED, 1, type="omi", client_app_profile="local_dev"),
            row("c", CONNECTED, 168.001, type="omi"),
            row("d", CONNECTED, 24, type="omi"),
        ]
        result = readout(rows, START + timedelta(hours=168))
        self.assertEqual(result["unique_enrolled"], 4)
        metric = result["reconnected_168h"]
        self.assertEqual(metric["holdout"]["n"], 1)
        self.assertEqual(metric["holdout"]["rate"], 0)
        self.assertEqual(metric["treatment"]["n"], 2)
        self.assertEqual(metric["treatment"]["rate"], 0.5)
        self.assertAlmostEqual(metric["treatment"]["ci95"][0], 0.09453, places=5)
        self.assertEqual(metric["difference_pp"], 50)
        self.assertLess(metric["ci95_pp"][0], 0)
        self.assertLess(metric["ci95_pp"][1], 100)
        self.assertIsNone(result["stripe_cancellation_scheduled_30d"]["difference_pp"])
        late = readout(reversed(rows), START + timedelta(days=31))["reconnected_168h"]
        self.assertEqual(late["holdout"]["rate"], 0.5)
        self.assertEqual(late["treatment"]["rate"], 0.5)

    def test_secondary_and_repeat_exposure_mature_separately(self):
        rows = [
            row("a", ELIGIBLE, arm="treatment"),
            row("b", ELIGIBLE, arm="holdout"),
            row("c", ELIGIBLE, arm="treatment"),
            row("a", SHOWN, event_id="first"),
            row("a", SHOWN, 2, event_id="second"),
            row("c", SHOWN, 1, event_id="retry"),
            row("c", SHOWN, 1, event_id="retry"),
            row("c", SHOWN, 720, event_id="next"),
            row("a", CANCEL, 720, billing_source="stripe_webhook_authoritative_owner"),
            row("b", CANCEL, 721, billing_source="stripe_webhook_authoritative_owner"),
        ]
        result = readout(rows, START + timedelta(days=31))
        self.assertEqual(result["stripe_cancellation_scheduled_30d"]["difference_pp"], 50)
        self.assertEqual(result["repeat_shown_30d_treatment"]["rate"], 0.5)

    def test_sampled_exposures_or_outcomes_are_not_a_person_level_rate(self):
        for event in (ELIGIBLE, CONNECTED, SHOWN):
            with self.assertRaisesRegex(ValueError, "sampled"):
                readout([row("a", event, arm="holdout", type="omi", omi_sample_pct=2)], START)

    def test_bad_input_is_not_silently_reassigned_or_dated_by_delivery(self):
        a = row("a", ELIGIBLE, arm="holdout")
        with self.assertRaises(ValueError):
            readout([a, row("a", ELIGIBLE, arm="treatment")], START)
        with self.assertRaises(ValueError):
            readout([row("a", ELIGIBLE, arm="holdout", occurred_at="2026-12-01")], START)


if __name__ == "__main__":
    unittest.main()
