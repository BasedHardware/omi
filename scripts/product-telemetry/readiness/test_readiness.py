"""Exercise the snapshot entry points together without Firestore or PostHog credentials."""

import json
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from build import HERE, saved_views
from batch_quantile_view import daily_stage_medians
from snapshot import Snapshot, report


class ReadinessTest(unittest.TestCase):
    def test_shared_audio_and_streaming_fallback(self):
        read_at = "2025-01-02T17:30:00Z"
        finish = int(report.parse_time("2025-01-02T16:00:00Z"))

        def rows(_store, low, high):
            if low <= finish < high:
                for i in range(6):
                    yield (
                        "test-account",
                        str(i),
                        {
                            "v3_derived": True,
                            "home_list_visible": True,
                            "started_at": finish - 20,
                            "finished_at": finish,
                            "v3_recording_ids": ["recording"],
                        },
                        finish - 1,
                    )
                yield (
                    "old-account",
                    "old",
                    {
                        "v3_derived": True,
                        "home_list_visible": True,
                        "started_at": finish - 20,
                        "finished_at": finish,
                        "v3_recording_ids": ["late-recording"],
                    },
                    finish + 10,
                )
                yield (
                    "stream-account",
                    "stream",
                    {
                        "v3_derived": True,
                        "home_list_visible": True,
                        "started_at": finish - 30,
                        "finished_at": finish,
                        "v3_speech_landed_at": finish + 1,
                    },
                    finish + 10,
                )

        piece = report.Piece(
            "audio",
            finish - 20,
            finish,
            finish + 5,
            ready_at=finish + 500,
            committed_at=finish + 510,
            written_at=finish + 520,
            recordings=("recording",),
        )

        def pieces(_store, _collection, owner, _since):
            if owner == "old-account":
                return [
                    report.Piece(
                        "late-unit", finish - 20, finish, finish + 600,
                        ready_at=finish + 620, written_at=finish + 680, recordings=("late-recording",),
                    )
                ]
            return [piece] if owner == "test-account" else []

        def run(script, *args):
            with patch.object(sys, "argv", [script, *map(str, args), "--project", "test"]):
                runpy.run_path(str(HERE / (script + ".py")), run_name="__main__")

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(Snapshot, "conversation_rows", rows),
            patch.object(report, "read_account_pieces", pieces),
            patch.object(Snapshot, "batch_get", return_value={}),
        ):
            root = Path(tmp)
            for label, owner in [("control", "stream-account"), ("treatment", "test-account")]:
                (root / (label + "-ids.txt")).write_text(owner)
            series, checkpoints, latency = [root / name for name in ("series", "checkpoints", "latency")]
            run("dashboard_series", series, "--snapshot", read_at, "--cohort-dir", root)
            run("dashboard_checkpoints", series, checkpoints)
            run("dashboard_latency", series, latency)
            data = json.loads(latency.read_text())
            week = data["periods"]["last7d"]
            self.assertEqual(week["timings"]["legacy"]["observed"], 6)
            self.assertEqual(week["timings"]["legacy"]["p50"], 0)
            self.assertEqual(week["timings"]["both"]["p50"], 520)
            self.assertEqual(week["stage_timings"]["unit_recognized"]["observed"], 2)
            self.assertEqual(week["stage_timings"]["interval_recognized"]["p99"], 495)
            self.assertEqual(week["checkpoints"]["total_seconds"], 6 * 300)
            self.assertEqual(week["checkpoints"]["both5"], 1)
            self.assertEqual(len(data["calendar"]["week"]), 1)
            month = next(iter(data["calendar"]["month"].values()))
            self.assertEqual(month["interval_medians_by_audio"]["old"]["recognized"], 20)
            self.assertEqual(month["stage_timings"]["interval_recognized"]["p50"], 495)
            daily = data["periods"]["2025-01-02"]
            self.assertEqual(daily["interval_medians_by_audio"]["fresh"]["recognized"], 495)
            self.assertEqual(daily["interval_medians_by_audio"]["old"]["recognized"], 20)
            self.assertIsNone(daily["interval_medians_by_audio"]["old"]["ordered"])
            sql = daily_stage_medians(data, json.loads(series.read_text()))
            self.assertIn("'old', 600", sql)
            self.assertIn("'fresh', 5", sql)
            views = saved_views(json.loads(series.read_text()), json.loads(checkpoints.read_text()), data)
            self.assertEqual(len(views), 8)
            self.assertIn("'interval_p50', 'all', 'all', 5.0, 495.0", views["conversation_readiness_calendar"])
            self.assertIn("'interval_p50', 'all', 'old', 600.0, 20.0", views["conversation_readiness_calendar"])


if __name__ == "__main__":
    unittest.main()
