"""Cover the timing of user-ended conversations from their stored stamps."""

import json
import runpy
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import dashboard_end as end
from build import HERE
from snapshot import Snapshot, report

REQUESTED = "2025-01-10T15:00:00Z"
ROW = dict(v3_derived=True, home_list_visible=True, manual_end=True, status="completed", source="omi")


def at(seconds):
    return report._iso(report.parse_time(REQUESTED) + seconds)


def ended(**stamps):
    return {**ROW, "finished_at": at(-5), "v3_end_requested_at": REQUESTED, **stamps}


class UserEndTimingTest(unittest.TestCase):
    def test_only_listed_user_ended_phone_conversations_count(self):
        self.assertTrue(end.user_ended(ROW))
        for change in (
            dict(manual_end=False),
            dict(v3_derived=False),
            dict(home_list_visible=False),
            dict(discarded=True),
            dict(deleted=True),
            dict(status="in_progress"),
            dict(source="desktop"),
        ):
            self.assertFalse(end.user_ended({**ROW, **change}), change)

    def test_stage_ends_at_its_latest_stamp_and_never_before_the_request(self):
        requested = report.parse_time(REQUESTED)
        row = ended(v3_speech_landed_at=at(-30), v3_first_title_at=at(4), summary_completed_at=at(40))
        self.assertEqual(
            end.elapsed(row, requested - 600, requested),
            {"Card and transcript": 0.0, "Title": 4.0, "Summary": 40.0},
        )
        late_card = end.elapsed(ended(v3_speech_landed_at=at(20)), requested + 90, requested)
        self.assertEqual(late_card, {"Card and transcript": 90.0})
        # Without stored text the conversation is not ready, whenever its card was created.
        self.assertEqual(end.elapsed(ended(v3_created_delivered_at=at(7)), requested, requested), {"Post-processing": 7.0})

    def test_rows_keep_every_end_and_time_only_those_with_the_request(self):
        names = [name for name, _ in end.STAGES]
        rows = list(end.stage_rows(("day", 100), 5, [{"Title": 2.0, "Summary": 10.0}, {"Title": 4.0}], 999, names))
        self.assertEqual([r[3] for r in rows], [name for name, _ in end.STAGES])
        title, summary = rows[1], rows[2]
        self.assertEqual(title[:8], ["day", 100, 2, "Title", 5, 2, 2, 3.0])
        self.assertEqual(summary[4:9], [5, 2, 1, 10.0, 10.0])
        self.assertEqual(rows[0][5:8], [2, 0, None])
        self.assertEqual(next(end.stage_rows(("day", 100), 3, [], 999, names))[4:8], [3, 0, 0, None])

    def test_weeks_and_months_pool_the_ends_of_their_days(self):
        def day(label):
            return str(int(datetime.fromisoformat(label).replace(tzinfo=end.NY).timestamp()))

        days = {
            day("2025-01-31"): dict(ended=2, cells=[{"Title": 2.0}]),
            day("2025-02-01"): dict(ended=1, cells=[{"Title": 4.0}]),
            day("2025-02-03"): dict(ended=1, cells=[{"Title": 9.0}]),
        }
        rows = end.summarize(days, dict(ended=1, cells=[{"Title": 9.0}]), 999)
        titles = {(r[0], datetime.fromtimestamp(r[1], end.NY).date().isoformat()): r[4:8] for r in rows if r[3] == "Title"}
        self.assertEqual(titles["day", "2025-02-01"], [1, 1, 1, 4.0])
        # 31 January and 1 February share a week that began on Monday the 27th, in two months.
        self.assertEqual(titles["week", "2025-01-27"], [3, 2, 2, 3.0])
        self.assertEqual(titles["week", "2025-02-03"], [1, 1, 1, 9.0])
        self.assertEqual(titles["month", "2025-01-01"], [2, 1, 1, 2.0])
        self.assertEqual(titles["month", "2025-02-01"], [2, 2, 2, 6.5])
        self.assertEqual([r[:2] for r in rows if r[0] == "last7d"][0], ["last7d", 999 - 7 * 86400])

    def test_a_later_run_keeps_the_stored_days_it_did_not_read(self):
        stored = dict(cutoff=500, days={"100": "old", "200": "old", "300": "old"})
        self.assertEqual(end.merged_days(stored, {"200": "new", "300": "new", "400": "new"}, 200), {"100": "old", "200": "new", "300": "new", "400": "new"})
        self.assertEqual(end.merged_days(None, {"200": "new"}, 200), {"200": "new"})
        with self.assertRaisesRegex(ValueError, "widen it with --days"):
            end.merged_days(dict(cutoff=150, days={"100": "old"}), {"200": "new"}, 200)

    def test_collector_places_ends_by_request_time_and_writes_the_view(self):
        def rows(self, low, high, fields=None):
            assert fields == end.FIELDS
            if not low <= report.parse_time(REQUESTED) < high:
                return
            created = report.parse_time(REQUESTED) - 60
            yield "u", "timed", ended(v3_speech_landed_at=at(3), v3_first_title_at=at(8)), created
            yield "u", "automatic", {**ended(), "manual_end": False}, created
            yield "u", "unstamped", {**ROW, "finished_at": at(-20)}, created
            yield "u", "after-cutoff", {**ended(), "v3_end_requested_at": "2025-01-12T17:10:00Z"}, created

        with tempfile.TemporaryDirectory() as tmp, patch.object(Snapshot, "conversation_rows", rows):
            output, sql = Path(tmp) / "end.json", Path(tmp) / "view.sql"
            argv = ["dashboard_end", str(output), "--sql", str(sql), "--snapshot", "2025-01-12T17:30:00Z", "--project", "test"]
            with patch.object(sys, "argv", argv):
                runpy.run_path(str(HERE / "dashboard_end.py"), run_name="__main__")
            data = json.loads(output.read_text())
            self.assertEqual(data["cutoff"], report.parse_time("2025-01-12T17:00:00Z"))
            by_key = {(r[0], r[3]): r for r in data["rows"]}
            self.assertEqual({k[0] for k in by_key}, {"day", "week", "month", "last7d"})
            for kind in ("day", "week", "month", "last7d"):
                self.assertEqual(by_key[kind, "Card and transcript"][4:9], [2, 1, 1, 3.0, 3.0])
                self.assertEqual(by_key[kind, "Title"][4:8], [2, 1, 1, 8.0])
                self.assertEqual(by_key[kind, "Summary"][4:8], [2, 1, 0, None])
            self.assertEqual(list(data["days"].values()), [dict(ended=2, cells=[{"Card and transcript": 3.0, "Title": 8.0}])])
            self.assertIn("AS stage_name", sql.read_text())
            self.assertIn("'Card and transcript', 2, 1, 1, 3.0", sql.read_text())
            # A second run a week later keeps the first run's day in front of its own.
            later = [*argv[:1], str(Path(tmp) / "later.json"), "--snapshot", "2025-01-19T17:30:00Z", "--project", "test"]
            with patch.object(sys, "argv", [*later, "--previous", str(output)]):
                runpy.run_path(str(HERE / "dashboard_end.py"), run_name="__main__")
            self.assertEqual(json.loads((Path(tmp) / "later.json").read_text())["days"], data["days"])

    def test_after_end_clamps_post_cutover_previous_refresh_at_dec_6(self):
        dec5 = int(end.datetime(2026, 12, 5, tzinfo=end.NY).timestamp())
        dec6 = int(end.datetime(2026, 12, 6, tzinfo=end.NY).timestamp())
        previous = {"cutoff": dec5 + 17 * 3600, "days": {str(dec5): {"ended": 1, "cells": [{"Card and transcript": 2.0}]}}}
        start = end.end_window_start(end.datetime(2026, 12, 8, tzinfo=end.NY), 7, previous)
        self.assertEqual(start, dec6)
        merged = end.merged_days(previous, {str(dec6): {"ended": 3, "cells": []}}, start)
        self.assertEqual(set(merged), {str(dec5), str(dec6)})
        self.assertEqual(merged[str(dec5)]["ended"], 1)
        # Pre-cutover runs remain unclamped.
        self.assertEqual(
            end.end_window_start(end.datetime(2025, 1, 19, tzinfo=end.NY), 7, {"cutoff": 1, "days": {}}),
            int(end.datetime(2025, 1, 12, tzinfo=end.NY).timestamp()),
        )

    def test_tile_query_reads_the_columns_the_view_publishes(self):
        query = (HERE / "queries" / "after-end-stage-times.hogql").read_text()
        self.assertIn("FROM conversation_user_end_latency", query)
        for column in ("window_kind", "start_epoch", "stage_order", "observed", "p50_seconds", "p99_seconds", "mean_seconds"):
            self.assertIn(column, end.COLUMNS)
            self.assertIn(column, query)
        chart = json.loads((HERE / "visuals" / "after-end-stage-times.json").read_text())["chartSettings"]
        for column in [chart["xAxis"]["column"], *[series["column"] for series in chart["yAxis"]]]:
            self.assertIn(f"AS {column}", query)
        tiles = [t for t in json.loads((HERE / "dashboard.json").read_text())["tiles"] if t.get("sql") == "after-end-stage-times"]
        self.assertEqual([t["parameters"]["stage"] for t in tiles], ["1", "2", "3", "4"])
        self.assertTrue(all(t["timeline"] for t in tiles))

    def test_all_stages_chart_reads_one_statistic_per_tile(self):
        query = (HERE / "queries" / "after-end-time-to-each-stage.hogql").read_text()
        self.assertIn("FROM conversation_user_end_latency", query)
        chart = json.loads((HERE / "visuals" / "after-end-time-to-each-stage.json").read_text())["chartSettings"]
        self.assertEqual(len(chart["yAxis"]), len(end.STAGES))
        for column in [chart["xAxis"]["column"], *[series["column"] for series in chart["yAxis"]]]:
            self.assertIn(f"AS {column}", query)
        tiles = [t for t in json.loads((HERE / "dashboard.json").read_text())["tiles"] if t.get("sql") == "after-end-time-to-each-stage"]
        self.assertEqual([t["parameters"]["stat"] for t in tiles], ["p50_seconds", "p90_seconds", "p99_seconds"])
        for tile in tiles:
            self.assertIn(tile["parameters"]["stat"], end.COLUMNS)
            self.assertTrue(tile["timeline"])


if __name__ == "__main__":
    unittest.main()
