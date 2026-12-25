"""Produce the aggregate SQL backing the latency and five-minute stage charts."""

import argparse
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from dashboard_views import view_sql

NY = ZoneInfo("America/New_York")
METRICS = {"legacy": "Record created (legacy)", "text": "Transcript ready", "both": "Card and transcript"}
STAGES = ("admitted", "recognized", "ordered", "written", "record_tail")


def make_views(data, reference):
    daily = {
        datetime.fromtimestamp(r["start"], NY).date().isoformat(): r["start"]
        for r in reference["rows"]
        if r["period"] == "day"
    }
    window_start = next(r["start"] for r in reference["rows"] if r["period"] == "last7d")
    batch_both = {}
    for r in reference["rows"]:
        if r["group"] != "all" or r["audio"] not in ("fresh", "old") or r["period"] not in ("day", "last7d"):
            continue
        key = "last7d" if r["period"] == "last7d" else datetime.fromtimestamp(r["start"], NY).date().isoformat()
        batch_both[key] = batch_both.get(key, 0) + r["both"]
    latency, checkpoints = [], []
    for day, period in data["periods"].items():
        kind = "last7d" if day == "last7d" else "day"
        start = window_start if kind == "last7d" else daily[day]
        for metric, stats in period["timings"].items():
            values = [
                round(stats[k], 6) if stats[k] is not None else None for k in ("mean", "p50", "p90", "p95", "p99")
            ]
            latency.append(
                [kind, start, METRICS[metric], stats["eligible"], stats["observed"], *values, data["cutoff"]]
            )
        c = period["checkpoints"]
        times = [round(c.get("time_" + s, 0), 5) for s in STAGES]
        checkpoints.append(
            [
                kind,
                start,
                c["n"],
                c.get("batch", 0),
                c.get("traced", 0),
                *[c.get(s, 0) for s in STAGES[:-1]],
                batch_both.get(day, 0),
                *times,
                data["cutoff"],
            ]
        )
    return {
        "latency": view_sql(
            [
                "window_kind",
                "start_epoch",
                "metric_name",
                "eligible",
                "observed",
                "mean_seconds",
                "p50_seconds",
                "p90_seconds",
                "p95_seconds",
                "p99_seconds",
                "cutoff_epoch",
            ],
            latency,
        ),
        "stages": view_sql(
            [
                "window_kind",
                "start_epoch",
                "eligible",
                "batch",
                "traced",
                "admitted",
                "recognized",
                "ordered",
                "written",
                "batch_both",
                *["seconds_" + s for s in STAGES],
                "cutoff_epoch",
            ],
            checkpoints,
        ),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("latency", type=Path)
    p.add_argument("reference", type=Path)
    p.add_argument("view", choices=("latency", "stages"))
    args = p.parse_args()
    print(make_views(json.loads(args.latency.read_text()), json.loads(args.reference.read_text()))[args.view])
