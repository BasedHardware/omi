"""Publish anonymous uncapped checkpoint and stage-duration distributions."""

import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from dashboard_views import view_sql

NAMES = {
    "admitted": ("Audio admitted", "Last speech to admission", "Capture end to admission"),
    "recognized": ("Recognition ready", "Admission to recognition", "Admission to recognition"),
    "ordered": ("Committed in order", "Recognition to ordered commit", "Recognition to ordered commit"),
    "written": ("Transcript written", "Commit to transcript write", "Commit to transcript write"),
    "record_tail": ("Record and transcript", "Transcript to both ready", None),
}


def make_view(data, reference):
    zone = ZoneInfo("America/New_York")
    starts = {
        datetime.fromtimestamp(r["start"], zone).date().isoformat(): r["start"]
        for r in reference["rows"]
        if r["period"] == "day"
    }
    starts["last7d"] = next(r["start"] for r in reference["rows"] if r["period"] == "last7d")
    rows = []
    for period, cell in data["periods"].items():
        for stage, data_row in cell["stage_timings"].items():
            mode, key = stage.split("_", 1)
            rank = list(NAMES).index(key) + 1
            label = NAMES[key][("elapsed", "interval", "unit").index(mode)]
            rows.append(
                [
                    "last7d" if period == "last7d" else "day",
                    starts[period],
                    mode,
                    key,
                    label,
                    rank,
                    data_row["eligible"],
                    data_row["observed"],
                    *[round(data_row[q], 6) if data_row[q] is not None else None for q in ("p50", "p90", "p99")],
                    data["cutoff"],
                ]
            )
    return view_sql(
        [
            "window_kind",
            "start_epoch",
            "measurement",
            "stage_key",
            "stage_label",
            "stage_order",
            "eligible",
            "observed",
            "p50_s",
            "p90_s",
            "p99_s",
            "cutoff_epoch",
        ],
        rows,
    )


def daily_stage_medians(data, reference):
    rows = []
    for r in reference["rows"]:
        if (r["period"], r["group"], r["audio"]) != ("day", "all", "all"):
            continue
        day = datetime.fromtimestamp(r["start"], ZoneInfo("America/New_York")).date().isoformat()
        cell = data["periods"][day]
        if "interval_medians_by_audio" not in cell:
            raise ValueError("Re-run dashboard_latency.py at the series snapshot to build audio-specific medians")
        by_age = cell["interval_medians_by_audio"]
        for age in ("all", "fresh", "old"):
            values = [
                cell["stage_timings"][f"interval_{stage}"]["p50"] if age == "all" else by_age[age][stage]
                for stage in NAMES
            ]
            rows.append([r["start"], age, *[round(v, 6) if v is not None else None for v in values]])
    return view_sql(["start_epoch", "audio_kind", *[k + "_seconds" for k in NAMES]], rows)


if __name__ == "__main__":
    print(make_view(*[json.loads(Path(p).read_text()) for p in sys.argv[1:]]))
