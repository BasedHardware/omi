"""Cover batch checkpoint timing for user-ended conversations."""

import json
import runpy
import sys
import tempfile
import unittest
from collections import Counter, defaultdict
from pathlib import Path
from unittest.mock import patch

import dashboard_end as end
import dashboard_end_checkpoints as checkpoints
from build import HERE
from snapshot import Snapshot, report

FINISH = int(report.parse_time("2025-01-10T15:00:00Z"))
ROW = dict(
    v3_derived=True,
    home_list_visible=True,
    manual_end=True,
    status="completed",
    source="omi",
    started_at=report._iso(FINISH - 20),
    finished_at=report._iso(FINISH),
    v3_recording_ids=["recording"],
)


def piece(**changes):
    values = dict(
        unit_id="unit",
        captured_from=FINISH - 20,
        captured_until=FINISH,
        admitted_at=FINISH + 5,
        ready_at=FINISH + 8,
        committed_at=FINISH + 9,
        written_at=FINISH + 12,
        recordings=("recording",),
    )
    return report.Piece(**{**values, **changes})


class ManualEndCheckpointTest(unittest.TestCase):
    def test_only_user_ended_conversations_with_an_end_time_are_read(self):
        conv = checkpoints.conversation("u", "c", ROW, FINISH + 30)
        self.assertEqual((conv.started_at, conv.finished_at, conv.recordings), (FINISH - 20, FINISH, ("recording",)))
        self.assertEqual(conv.document_created_at, FINISH + 30)
        for change in (dict(manual_end=False), dict(kind="media"), dict(finished_at=None), dict(source="desktop")):
            self.assertIsNone(checkpoints.conversation("u", "c", {**ROW, **change}, FINISH))

    def test_seconds_run_from_last_speech_and_the_last_stage_waits_for_the_record(self):
        conv = checkpoints.conversation("u", "c", ROW, FINISH + 30)
        counts = defaultdict(Counter)
        checkpoints.checkpoint_samples(counts, conv, 30.0, None, [piece()], week_start=FINISH - 1)
        cell = dict(admitted=5.0, recognized=8.0, ordered=9.0, written=12.0, record_tail=30.0)
        day = str(end.day_start(FINISH))
        self.assertEqual({k: dict(v) for k, v in counts.items()}, {p: dict(ended=1, cells=[cell]) for p in (day, "last7d")})
        # A stage without its timestamp is left out; the record stage needs the written transcript.
        counts = defaultdict(Counter)
        waiting = piece(committed_at=None, written_at=None)
        checkpoints.checkpoint_samples(counts, conv, 30.0, None, [waiting], week_start=FINISH + 1)
        self.assertEqual(dict(counts[day]), dict(ended=1, cells=[dict(admitted=5.0, recognized=8.0)]))
        self.assertNotIn("last7d", counts)
        # A conversation with no matched batch audio is counted but not timed.
        counts = defaultdict(Counter)
        checkpoints.checkpoint_samples(counts, conv, 30.0, None, [], week_start=FINISH + 1)
        self.assertEqual(dict(counts[day]), dict(ended=1))

    def test_collector_scores_accounts_and_writes_the_view(self):
        def rows(self, low, high, fields=None):
            assert fields == checkpoints.FIELDS
            if not low <= FINISH < high:
                return
            yield "u", "timed", ROW, FINISH + 30
            yield "u", "automatic", {**ROW, "manual_end": False}, FINISH + 30
            yield "u", "after-cutoff", {**ROW, "finished_at": "2025-01-12T17:10:00Z"}, FINISH + 30

        def score(self, item, collect):
            uid, conversations = item
            counts = defaultdict(Counter)
            for conv, record_seconds in conversations:
                collect(counts, conv, record_seconds, None, [piece()])
            return uid, counts

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(Snapshot, "conversation_rows", rows),
            patch.object(Snapshot, "score_account", score),
        ):
            output, sql = Path(tmp) / "out.json", Path(tmp) / "view.sql"
            argv = ["collector", str(output), "--sql", str(sql), "--snapshot", "2025-01-12T17:30:00Z", "--project", "test"]
            with patch.object(sys, "argv", argv):
                runpy.run_path(str(HERE / "dashboard_end_checkpoints.py"), run_name="__main__")
            data = json.loads(output.read_text())
            by_key = {(r[0], r[3]): r for r in data["rows"]}
            self.assertEqual({k[0] for k in by_key}, {"day", "week", "month", "last7d"})
            for kind in ("day", "week", "month", "last7d"):
                self.assertEqual(by_key[kind, "admitted"][4:9], [1, 1, 1, 5.0, 5.0])
                self.assertEqual(by_key[kind, "record_tail"][8], 30.0)
            self.assertEqual(len(data["days"]), 1)
            self.assertIn("'written', 1, 1, 1, 12.0", sql.read_text())

    def test_tiles_read_the_columns_the_view_publishes(self):
        query = (HERE / "queries" / "manual-end-batch-checkpoints.hogql").read_text()
        self.assertIn("FROM conversation_user_end_checkpoint_times", query)
        for column in ("window_kind", "start_epoch", "stage_name", "observed"):
            self.assertIn(column, end.COLUMNS)
            self.assertIn(column, query)
        from dashboard_latency import ALL_STAGES

        for stage in ALL_STAGES:
            self.assertIn(f"stage_name = '{stage}'", query)
        chart = json.loads((HERE / "visuals" / "time-to-each-batch-checkpoint-median.json").read_text())["chartSettings"]
        for column in [chart["xAxis"]["column"], *[series["column"] for series in chart["yAxis"]]]:
            self.assertIn(f"AS {column}", query)
        tiles = [t for t in json.loads((HERE / "dashboard.json").read_text())["tiles"] if t.get("sql") == "manual-end-batch-checkpoints"]
        self.assertEqual([t["parameters"]["stat"] for t in tiles], ["p50_seconds", "p90_seconds", "p99_seconds"])
        for tile in tiles:
            self.assertIn(tile["parameters"]["stat"], end.COLUMNS)
            self.assertTrue(tile["timeline"])


if __name__ == "__main__":
    unittest.main()
