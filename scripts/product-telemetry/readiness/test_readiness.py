"""Exercise the snapshot entry points together without Firestore or PostHog credentials."""

import json
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from build import HERE, saved_views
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
            build_hours = root / "observed.csv"
            build_hours.write_text(
                "uid,hour_epoch,mobile_release,expected_rows\n"
                f"test-account,{finish - 7200},ios/101,2\n"
                f"test-account,{finish - 3600},ios/102,2\n"
            )
            run("dashboard_series", series, "--snapshot", read_at, "--cohort-dir", root, "--build-hours", build_hours)
            releases = json.loads(series.read_text())["mobile_release_rows"]
            self.assertEqual(
                [(r["mobile_release"], r["rollout_assignment"], r["conversations"], r["combined"]) for r in releases],
                [("ios/101", "treatment", 6, 0), ("unknown", "control", 1, 1)],
            )
            self.assertNotIn("test-account", series.read_text())
            run("dashboard_checkpoints", series, checkpoints)
            run("dashboard_latency", series, latency)
            data = json.loads(latency.read_text())
            week = data["periods"]["last7d"]
            self.assertEqual(week["timings"]["legacy"]["observed"], 6)
            self.assertEqual(week["timings"]["legacy"]["p50"], 0)
            self.assertEqual(week["timings"]["both"]["p50"], 520)
            self.assertEqual(week["stage_timings"]["unit_recognized"]["observed"], 1)
            self.assertEqual(week["stage_timings"]["interval_recognized"]["p99"], 495)
            self.assertEqual(week["checkpoints"]["total_seconds"], 6 * 300)
            self.assertEqual(week["checkpoints"]["both5"], 1)
            self.assertEqual(
                len(saved_views(json.loads(series.read_text()), json.loads(checkpoints.read_text()), data)), 7
            )


if __name__ == "__main__":
    unittest.main()
