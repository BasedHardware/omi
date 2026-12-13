"""Keep the days of earlier snapshots when a newer snapshot covers a shorter window.

A refresh reads a recent window. Folding it into the stored history keeps every earlier day
as it was published and replaces the days the new window covers. A calendar week or month
is always taken from one run that read it from its first stored day, so the window of a
refresh starts at the first day of every week and month the stored history left open.
"""

import argparse
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
CALENDAR = ("week", "month")
# First NY day after the 2026-12-05T23:37Z nam5 -> omi-uc1 cutover (SCA-6184).
# Re-reading earlier days from omi-uc1 would overwrite stored pre-cutover history with copy timestamps.
CUTOVER_FLOOR = datetime(2026, 12, 6, tzinfo=NY)
CUTOVER_FLOOR_EPOCH = int(CUTOVER_FLOOR.timestamp())


def local_midnight(epoch):
    return datetime.fromtimestamp(epoch, NY).replace(hour=0, minute=0, second=0, microsecond=0)


def period_start(grain, day):
    return day - timedelta(days=day.weekday()) if grain == "week" else day.replace(day=1)


def period_end(grain, start_epoch):
    start = datetime.fromtimestamp(start_epoch, NY)
    if grain == "week":
        return int((start + timedelta(days=7)).timestamp())
    return int((start.replace(day=28) + timedelta(days=4)).replace(day=1).timestamp())


def history_start(series):
    return series.get("history_start", series["window_start"])


def window_start(end_midnight, days, previous=None):
    """First local midnight a run must read, given the stored history it will be folded into."""
    default = end_midnight - timedelta(days=days)
    if previous is None:
        return int(default.timestamp())
    stored_from = local_midnight(history_start(previous))
    resume = min(default, local_midnight(previous["cutoff"]))
    if end_midnight >= CUTOVER_FLOOR:
        floor = max(stored_from, CUTOVER_FLOOR)
        if resume <= floor:
            return int(floor.timestamp())
        aligned = min(period_start(grain, resume) for grain in CALENDAR)
        return int(max(aligned, floor).timestamp())
    if resume <= stored_from:
        return int(resume.timestamp())
    aligned = min(period_start(grain, resume) for grain in CALENDAR)
    return int(max(aligned, stored_from).timestamp())


def _kept_calendar(grain, start_epoch, run_start, stored_from, stored_until):
    """Whether a stored week or month stays (True), is replaced by the run (False), or is unusable."""
    if start_epoch >= run_start:
        return False
    if period_end(grain, start_epoch) <= run_start:
        return True
    # The run reads only the end of this period. The stored row must already be final,
    # unless the run was clamped at the Firestore cutover floor to preserve pre-cutover history.
    if start_epoch < CUTOVER_FLOOR_EPOCH and run_start == CUTOVER_FLOOR_EPOCH:
        return True
    if max(start_epoch, stored_from) >= run_start:
        return False
    if period_end(grain, start_epoch) <= stored_until:
        return True
    label = datetime.fromtimestamp(start_epoch, NY).date().isoformat()
    raise ValueError(f"The new window starts inside the {grain} of {label}, which the stored history left open")


def merge(previous_series, previous_latency, series, latency):
    """Return the series and latency of the new run with the earlier stored days in front."""
    if series.get("merged") or latency.get("merged"):
        raise ValueError("Fold in the files a run wrote, not a stored history")
    if (series["snapshot"], series["cutoff"]) != (latency["snapshot"], latency["cutoff"]):
        raise ValueError("Series and latency describe different snapshots")
    run_start, stored_from = series["window_start"], history_start(previous_series)
    stored_until = previous_series["cutoff"]
    if previous_series["cutoff"] != previous_latency["cutoff"]:
        raise ValueError("Stored series and latency describe different snapshots")
    if series["cutoff"] < stored_until:
        raise ValueError("The stored history is newer than this run")
    if run_start <= stored_from:
        return {**series, "history_start": run_start}, latency
    cutover_seam = run_start == CUTOVER_FLOOR_EPOCH and stored_until >= int((CUTOVER_FLOOR - timedelta(days=1)).timestamp())
    if stored_until < run_start and not cutover_seam:
        raise ValueError("The new window starts after the stored history ends; widen it with --days")

    def keep(period, start_epoch):
        if period == "day":
            return start_epoch < run_start
        if period in CALENDAR:
            return _kept_calendar(period, start_epoch, run_start, stored_from, stored_until)
        return False

    def fresh(period, start_epoch):
        if period == "day":
            return start_epoch >= run_start
        if period in CALENDAR:
            return not _kept_calendar(period, start_epoch, run_start, stored_from, stored_until)
        return True

    rows = [r for r in previous_series["rows"] if keep(r["period"], r["start"])]
    rows += [r for r in series["rows"] if fresh(r["period"], r["start"])]
    first_day = datetime.fromtimestamp(run_start, NY).date().isoformat()
    periods = {day: cell for day, cell in previous_latency["periods"].items() if day != "last7d" and day < first_day}
    periods.update({day: cell for day, cell in latency["periods"].items() if day == "last7d" or day >= first_day})
    calendar = {}
    for grain in CALENDAR:
        cells = {k: v for k, v in previous_latency["calendar"].get(grain, {}).items() if keep(grain, int(k))}
        cells.update({k: v for k, v in latency["calendar"].get(grain, {}).items() if fresh(grain, int(k))})
        calendar[grain] = cells
    merged_series = {**series, "rows": rows, "history_start": stored_from, "merged": True}
    merged_latency = {**latency, "periods": periods, "calendar": calendar, "merged": True}
    check(merged_series, merged_latency)
    return merged_series, merged_latency


def check(series, latency):
    """Every overall day, week and month has both its counts and its distributions, with no day missing."""
    overall = [r for r in series["rows"] if r["group"] == r["audio"] == "all"]
    days = sorted(r["start"] for r in overall if r["period"] == "day")
    labels = [datetime.fromtimestamp(d, NY).date() for d in days]
    if len(set(labels)) != len(labels):
        raise ValueError("A day appears twice in the history")
    if labels and (labels[-1] - labels[0]).days != len(labels) - 1:
        raise ValueError("The history has a missing day")
    if {d.isoformat() for d in labels} != set(latency["periods"]) - {"last7d"}:
        raise ValueError("Series and latency cover different days")
    for grain in CALENDAR:
        starts = {str(r["start"]) for r in overall if r["period"] == grain}
        if starts != set(latency["calendar"].get(grain, {})):
            raise ValueError(f"Series and latency cover different {grain}s")


def _write(path, data):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data))
    os.replace(temporary, path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("history", type=Path, help="Private directory holding the stored series.json and latency.json")
    parser.add_argument("series", type=Path, help="series.json written by this run")
    parser.add_argument("latency", type=Path, help="latency.json written by this run")
    args = parser.parse_args()
    new_series, new_latency = json.loads(args.series.read_text()), json.loads(args.latency.read_text())
    stored = [args.history / name for name in ("series.json", "latency.json")]
    if all(path.exists() for path in stored):
        new_series, new_latency = merge(*[json.loads(path.read_text()) for path in stored], new_series, new_latency)
    elif any(path.exists() for path in stored):
        parser.error("The history directory holds only one of series.json and latency.json")
    else:
        if (new_series["snapshot"], new_series["cutoff"]) != (new_latency["snapshot"], new_latency["cutoff"]):
            parser.error("Series and latency describe different snapshots")
        new_series = {**new_series, "history_start": new_series["window_start"]}
        check(new_series, new_latency)
    args.history.mkdir(parents=True, exist_ok=True)
    for path, data in zip(stored, (new_series, new_latency)):
        _write(path, data)
    first = datetime.fromtimestamp(history_start(new_series), NY).date()
    last = datetime.fromtimestamp(new_series["cutoff"] - 1, NY).date()
    print("history covers", first, "to", last, flush=True)
