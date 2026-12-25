"""Time from a person's End request to each stored result of the conversation it ended.

Reads only stamps the server already keeps on a user-ended conversation row. The clock starts when the
End request reached the server (``v3_end_requested_at``), which the summary pass writes on the row for every
account. An End whose summary pass has not settled yet carries no such stamp and is counted in ``ended`` only.

The private output keeps each day's elapsed seconds so a later run can add its days to the stored ones
(``--previous``) and pool whole weeks and months again; the published view holds only the statistics.
"""

import argparse
import json
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from dashboard_latency import distribution
from dashboard_views import view_sql
from history import CUTOVER_FLOOR, CUTOVER_FLOOR_EPOCH, period_start
from snapshot import Snapshot, connection_args, report

NY = ZoneInfo("America/New_York")
# Stage name and the stamps that must all be stored for it; the stage ends at the latest of them.
STAGES = (
    ("Card and transcript", ("_created", "v3_speech_landed_at")),
    ("Title", ("v3_first_title_at",)),
    ("Summary", ("summary_completed_at",)),
    ("Post-processing", ("v3_created_delivered_at",)),
)
FIELDS = (
    "finished_at",
    "v3_derived",
    "home_list_visible",
    "manual_end",
    "discarded",
    "deleted",
    "status",
    "source",
    "v3_end_requested_at",
    *[stamp for _, stamps in STAGES for stamp in stamps if stamp != "_created"],
)
COLUMNS = [
    "window_kind",
    "start_epoch",
    "stage_order",
    "stage_name",
    "ended",
    "eligible",
    "observed",
    "mean_seconds",
    "p50_seconds",
    "p90_seconds",
    "p95_seconds",
    "p99_seconds",
    "cutoff_epoch",
]


def user_ended(row):
    """A conversation Home lists that a person closed with End (desktop captures are out of scope)."""
    return bool(
        row.get("v3_derived")
        and row.get("home_list_visible")
        and row.get("manual_end") is True
        and not row.get("discarded")
        and not row.get("deleted")
        and row.get("status") != "in_progress"
        and row.get("source") != "desktop"
    )


def elapsed(row, created, requested):
    """Seconds from the End request to each stage; zero when the result was already stored at End."""
    times = {"_created": created, **{k: report.parse_time(row.get(k)) for k in FIELDS if k.endswith("_at")}}
    result = {}
    for name, stamps in STAGES:
        if all(times.get(stamp) is not None for stamp in stamps):
            result[name] = max(0.0, max(times[stamp] for stamp in stamps) - requested)
    return result


def day_start(instant):
    return int(datetime.fromtimestamp(instant, NY).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def stage_rows(key, ended, cells, cutoff, names):
    for order, name in enumerate(names, 1):
        stats = distribution([cell[name] for cell in cells if name in cell], len(cells))
        values = [round(stats[k], 3) if stats[k] is not None else None for k in ("mean", "p50", "p90", "p95", "p99")]
        yield [*key, order, name, ended, stats["eligible"], stats["observed"], *values, cutoff]


def summarize(days, last7d, cutoff, names=tuple(name for name, _ in STAGES)):
    """View rows per day, per calendar week and month pooled from their days, and for the trailing week."""
    pooled = {}
    for start, day in days.items():
        local = datetime.fromtimestamp(int(start), NY)
        for grain in ("day", "week", "month"):
            first = local if grain == "day" else period_start(grain, local)
            cell = pooled.setdefault((grain, int(first.timestamp())), dict(ended=0, cells=[]))
            cell["ended"] += day["ended"]
            cell["cells"] += day["cells"]
    rows = []
    for key in sorted(pooled):
        rows += stage_rows(key, pooled[key]["ended"], pooled[key]["cells"], cutoff, names)
    return rows + list(stage_rows(("last7d", cutoff - 7 * 86400), last7d["ended"], last7d["cells"], cutoff, names))


def end_window_start(end_midnight, days, previous=None):
    """First local midnight an After End run must read, preserving pre-cutover stored days."""
    start = int((end_midnight - timedelta(days=max(days, 7))).timestamp())
    if previous is not None and end_midnight >= CUTOVER_FLOOR:
        return max(start, CUTOVER_FLOOR_EPOCH)
    return start


def merged_days(previous, days, start):
    """The new run's days after the stored days it did not read."""
    if previous is None:
        return days
    cutover_seam = start == CUTOVER_FLOOR_EPOCH and previous["cutoff"] >= int((CUTOVER_FLOOR - timedelta(days=1)).timestamp())
    if previous["cutoff"] < start and not cutover_seam:
        raise ValueError("The new window starts after the stored days end; widen it with --days")
    kept = {k: v for k, v in previous["days"].items() if int(k) < start}
    return {**kept, **days}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("output", type=Path)
    ap.add_argument("--sql", type=Path, help="Also write the saved-view SQL here")
    ap.add_argument("--snapshot")
    ap.add_argument("--days", type=int, default=7, help="Whole local days to read before the cutoff's day")
    ap.add_argument("--previous", type=Path, help="Output of an earlier run whose earlier days are kept")
    connection_args(ap)
    args = ap.parse_args()
    read_at = report.parse_time(args.snapshot) if args.snapshot else int(time.time() // 60) * 60 - 120
    if read_at is None or read_at % 60:
        ap.error("snapshot must be a whole-minute ISO timestamp")
    read_at = int(read_at)
    cutoff = int((read_at - 1200) // 3600) * 3600
    end_midnight = datetime.fromtimestamp(cutoff - 1, NY).replace(hour=0, minute=0, second=0, microsecond=0)
    previous = json.loads(args.previous.read_text()) if args.previous else None
    start = end_window_start(end_midnight, args.days, previous)
    store = Snapshot(read_at, start, cutoff, project=args.project, configuration=args.gcloud_configuration, database=args.database)
    first = int(start - report.MAX_CONVERSATION_SECONDS)
    bounds = [(t, min(t + 600, read_at)) for t in range(first, read_at, 600)]
    days, last7d, scanned = defaultdict(lambda: dict(ended=0, cells=[])), dict(ended=0, cells=[]), 0

    def read(bound):
        return list(store.conversation_rows(*bound, FIELDS))

    with ThreadPoolExecutor(12) as pool:
        for done, rows in enumerate(pool.map(read, bounds)):
            if done % 200 == 0:
                print("slices", done, "/", len(bounds), flush=True)
            scanned += len(rows)
            for _uid, _cid, row, created in rows:
                if not user_ended(row):
                    continue
                requested = report.parse_time(row.get("v3_end_requested_at"))
                # A row without the End stamp is placed by its last speech so the day's total stays whole.
                instant = requested if requested is not None else report.parse_time(row.get("finished_at"))
                if instant is None or not start <= instant < cutoff:
                    continue
                for period in (days[str(day_start(instant))], *([last7d] if instant >= cutoff - 7 * 86400 else [])):
                    period["ended"] += 1
                    if requested is not None:
                        period["cells"].append({k: round(v, 3) for k, v in elapsed(row, created, requested).items()})
    try:
        days = merged_days(previous, dict(days), start)
    except ValueError as error:
        ap.error(str(error))
    rows = summarize(days, last7d, cutoff)
    args.output.write_text(
        json.dumps(dict(snapshot=read_at, cutoff=cutoff, window_start=start, scanned=scanned, days=days, columns=COLUMNS, rows=rows))
    )
    if args.sql:
        args.sql.write_text(view_sql(COLUMNS, rows) + "\n")
    print("rows scanned", scanned, "days", len(days), flush=True)
