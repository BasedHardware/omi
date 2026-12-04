"""Render the weekly and monthly rows used by the dashboard's Timeline queries."""

from datetime import timedelta

from dashboard_latency_views import STAGES
from dashboard_views import view_sql


def calendar_windows(day):
    """Yield local calendar boundaries from a timezone-aware local midnight."""
    monday = day - timedelta(days=day.weekday())
    return (("week", int(monday.timestamp())), ("month", int(day.replace(day=1).timestamp())))


def calendar_view(series, latency):
    rows = []

    def add(grain, start, metric, group, audio, values):
        values = [None if v is None else round(float(v), 8) for v in values]
        rows.append([grain, start, metric, group, audio, *values])

    for r in series["rows"]:
        grain, start = r["period"], r["start"]
        if grain not in ("week", "month") or r["audio"] not in ("all", "fresh", "old"):
            continue
        add(grain, start, "readiness", r["group"], r["audio"], [r[k] for k in ("n", "row", "text", "both", "legacy")])
        if r["group"] != "all" or r["audio"] != "all":
            continue
        cell = latency["calendar"][grain][str(start)]
        for metric, stats in cell["timings"].items():
            add(grain, start, "latency_" + metric, "all", "all", [stats[k] for k in ("p50", "p90", "p95", "p99", "mean")])
        for mode in ("elapsed", "interval"):
            for stat in ("p50", "p90", "p99"):
                values = [cell["stage_timings"][mode + "_" + stage][stat] for stage in STAGES]
                add(grain, start, mode + "_" + stat, "all", "all", values)
        for age, medians in cell["interval_medians_by_audio"].items():
            add(grain, start, "interval_p50", "all", age, [medians[stage] for stage in STAGES])
    if not rows:
        raise ValueError("Regenerate series and latency at the same snapshot to build calendar distributions")
    return view_sql(["grain", "start_epoch", "metric", "cohort_name", "audio_kind", "v1", "v2", "v3", "v4", "v5"], rows)
