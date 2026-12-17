"""Exercise the snapshot entry points together without Firestore or PostHog credentials."""

import json
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import card_trace
from build import HERE, saved_views
from batch_quantile_view import daily_stage_medians
from snapshot import Snapshot, report


class ReadinessTest(unittest.TestCase):
    def test_trace_joins_card_and_claims_and_deduplicates_deliveries(self):
        conv = report.Conversation("owner", "card", 10, 20, ("a", "b"), document_created_at=50)
        window = card_trace.tag(10000, 20000, ["a", "b"])
        card = card_trace.tag("owner", "card")
        line = f"event=v3_card_pass card={card} window={window} claims=c task=t request_ms=30000 due_ms=35000 pass_ms=42000 seen_ms=50002 birth=1 listed=1 decision=publish next_ms=0 delivery_retry=1 txn_tries=1"
        earlier = (
            line.replace("birth=1 listed=1 decision=publish", "birth=0 listed=0 decision=defer")
            .replace("seen_ms=50002", "seen_ms=25000")
            .replace(f"card={card}", "card=prior")
        )
        sibling = earlier.replace("claims=c", "claims=sibling").replace("decision=defer", "decision=retry")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "logs"
            path.write_text("\n".join([line, line, earlier, sibling, line.replace("seen_ms=50002", "seen_ms=99999")]))
            receipts = card_trace.read_receipts(path, 70)
        times, decisions = card_trace.match(receipts, conv, 50, 28)
        self.assertEqual(
            times, dict(listed=30, pass_create=8, pass_publish=8, request_due=5, due_pass=7, saved_request=2)
        )
        self.assertEqual(decisions, {"publish", "defer", "redelivery"})
        other = report.Conversation("owner", "other", 10, 20, ("a", "b"))
        self.assertEqual(card_trace.match(receipts, other, 50, 28), ({}, {"no_decision"}))
        changed = report.Conversation("owner", "card", 11, 20, ("a", "b"))
        self.assertEqual(card_trace.match(receipts, changed, 50, 28), ({}, {"no_decision"}))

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
            self.assertAlmostEqual(week["card_trace"]["creation"]["p90"], 10)
            self.assertEqual(week["card_trace"]["creation"]["observed"], 8)
            self.assertEqual(week["checkpoints"]["card_no_decision"], 8)
            self.assertIsNone(week["card_trace"]["request_due"]["p90"])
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
            self.assertEqual(len(views), 9)
            self.assertIn("'interval_p50', 'all', 'all', 5.0, 495.0", views["conversation_readiness_calendar"])
            self.assertIn("'interval_p50', 'all', 'old', 600.0, 20.0", views["conversation_readiness_calendar"])


if __name__ == "__main__":
    unittest.main()
