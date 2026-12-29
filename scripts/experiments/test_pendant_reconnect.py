"""Synthetic PostHog fixtures only."""

import unittest
from datetime import timedelta

from pendant_reconnect import CANCEL, ELIGIBLE, HEALTH, SHOWN, instant, readout

START = instant("2026-12-01T00:00:00Z")


def row(uid, event, hours=0, **props):
    return {
        "distinct_id": uid,
        "event": event,
        "timestamp": "2027-02-01T00:00:00Z",  # SDK delivery may be late.
        "properties": {
            "client_app_profile": "production",
            "occurred_at": (START + timedelta(hours=hours)).isoformat(),
            "$timezone": "UTC",
            **props,
        },
    }


class ReconnectTest(unittest.TestCase):
    def test_first_enrollment_and_mature_missing_accounts_in_both_arms(self):
        rows = [
            row("a", ELIGIBLE, 24, arm="treatment"),
            row("a", ELIGIBLE, arm="treatment"),
            row("b", ELIGIBLE, arm="holdout"),
            row("c", ELIGIBLE, arm="treatment"),
            row("d", ELIGIBLE, arm="holdout"),
            row("e", ELIGIBLE, arm="holdout", client_app_profile="mobile_beta"),
            row("a", HEALTH, 48, day="2026-12-02", device_model="Omi CV 1", connected_seconds=1),
            row("b", HEALTH, 336, day="2026-12-08", device_model="Friend Pendant", connected_seconds=1),
            row("c", HEALTH, 24, day="2026-12-01", device_model="Omi CV 1", connected_seconds=1),
            row("d", HEALTH, 216, day="2026-12-09", device_model="Omi CV 1", connected_seconds=1),
        ]
        self.assertEqual(readout(rows, START + timedelta(hours=359))["reconnected_7_local_days"]["holdout"]["n"], 0)
        result = readout(reversed(rows + rows), START + timedelta(days=15))
        self.assertEqual(result["unique_enrolled"], 4)
        self.assertEqual(result["no_health_row"], {"holdout": 1, "treatment": 1})
        metric = result["reconnected_7_local_days"]
        for arm in ("treatment", "holdout"):
            self.assertEqual(metric[arm]["n"], 2)
            self.assertEqual(metric[arm]["rate"], 0.5)
        self.assertAlmostEqual(metric["treatment"]["ci95"][0], 0.09453, places=5)
        self.assertEqual(metric["difference_pp"], 0)
        self.assertIsNone(result["stripe_cancellation_scheduled_30d"]["difference_pp"])

    def test_pending_links_missing_seconds_and_other_models(self):
        rows = [row("a", ELIGIBLE, arm="holdout"), row("b", ELIGIBLE, arm="treatment")]
        for model in ("Friend", "Limitless Pendant", "Omi Device", "Omi DevKit", None):
            rows.append(row("a", HEALTH, 48, day="2026-12-02", device_model=model, connected_seconds=10))
        for seconds in (0, None):
            rows.append(row("b", HEALTH, 48, day="2026-12-02", device_model="Omi CV 1",
                            connected_seconds=seconds, connected_time_fraction=1))
        result = readout(rows, START + timedelta(days=15))
        self.assertEqual(result["no_health_row"], {"holdout": 0, "treatment": 0})
        self.assertEqual(result["no_eligible_pendant_row"], {"holdout": 1, "treatment": 0})
        for arm in ("treatment", "holdout"):
            self.assertEqual(result["reconnected_7_local_days"][arm]["rate"], 0)

    def test_enrollment_local_date_and_dst_backfill_boundary(self):
        rows = [
            row("a", ELIGIBLE, arm="holdout", occurred_at="2027-03-14T04:30:00Z",
                **{"$timezone": "America/New_York"}),
            row("a", HEALTH, occurred_at="2027-03-15T05:00:00Z", day="2027-03-14",
                device_model="Omi CV 1", connected_seconds=1),
        ]
        end = instant("2027-03-28T04:00:00Z")
        self.assertEqual(readout(rows, end - timedelta(seconds=1))["reconnected_7_local_days"]["holdout"]["n"], 0)
        self.assertEqual(readout(rows, end)["reconnected_7_local_days"]["holdout"]["rate"], 1)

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
        for event in (ELIGIBLE, HEALTH, SHOWN):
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
