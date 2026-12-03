import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from unittest.mock import Mock

from release_hour_reader import read_release_hours
from mobile_release import load_hours, readiness_view, score_with_release


class ReleaseAttributionTest(unittest.TestCase):
    def test_same_account_moves_only_after_prior_hour_changes(self):
        hour = 1796306400
        observations = {("owner", hour): "ios/100", ("owner", hour + 3600): "mixed", ("owner", hour + 7200): "ios/101"}

        class Store:
            def score_account(self, item, collect):
                for offset in range(5):
                    start = hour + offset * 3600 + 5
                    conv = SimpleNamespace(account="owner", started_at=start, finished_at=start + 7200)
                    collect({}, conv, True, SimpleNamespace(bucket="le_5m"), [])
                missing_start = SimpleNamespace(account="owner", started_at=hour + 3605, finished_at=hour + 3605)
                collect({}, missing_start, True, SimpleNamespace(bucket="le_5m"), [])
                return "owner", {}

        _, _, releases = score_with_release(
            None, store=Store(), collect=lambda *args: None, hours=observations, timezone=ZoneInfo("America/New_York")
        )
        self.assertEqual(
            {release: c["combined"] for (_, release), c in releases.items()},
            {"unknown": 3, "ios/100": 1, "mixed": 1, "ios/101": 1},
        )

    def test_query_reader_splits_truncated_result_and_keeps_both_builds(self):
        cols = ["uid", "hour_epoch", "mobile_release", "expected_rows"]
        client = Mock()
        client.request.side_effect = [
            dict(columns=cols, results=[["test", 3600, "ios/100", 2]]),
            dict(columns=cols, results=[["test", 3600, "ios/100", 1]]),
            dict(columns=cols, results=[["test", 7200, "ios/101", 1]]),
        ]
        self.assertEqual(
            read_release_hours(1, 3600, 10800, client=client), {("test", 3600): "ios/100", ("test", 7200): "ios/101"}
        )

    def test_reject_partial_and_overlapping_exports(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "hours.csv"
            header = "uid,hour_epoch,mobile_release,expected_rows\n"
            path.write_text(header + "test,3600,ios/101,2\n")
            with self.assertRaisesRegex(ValueError, "Truncated"):
                load_hours([path])
            path.write_text(header + "test,3600,ios/101,1\n")
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                load_hours([path, path])
        self.assertIn("WHERE 0", readiness_view({"cutoff": 1}))
