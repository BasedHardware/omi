"""Generate anonymous period totals for the PostHog conversation speed dashboard."""

import argparse
import json
import statistics
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import partial
from pathlib import Path
from zoneinfo import ZoneInfo
from calendar_view import calendar_windows
from history import window_start
from snapshot import Snapshot, connection_args, report

NY = ZoneInfo("America/New_York")


def stamp(ts):
    return int(ts)


def windows(finish):
    hour = int(finish // 3600) * 3600
    day = datetime.fromtimestamp(hour, NY).replace(hour=0, minute=0, second=0, microsecond=0)
    yield ("hour", hour)
    yield ("day", stamp(day.timestamp()))
    yield from calendar_windows(day)
    if finish >= cutoff - 10800:
        yield ("last3h", cutoff - 10800)
    if finish >= cutoff - 7 * 86400:
        yield ("last7d", cutoff - 7 * 86400)
    if finish >= end_midnight:
        yield ("today", end_midnight)


def collect(counts, c, row_early, outcome, _pieces):
    text = outcome.bucket == "le_5m"
    for window in windows(c.finished_at):
        for audio in ("all", outcome.audio):
            cell = counts[(window, audio)]
            cell.update(
                n=1,
                text=int(text),
                both=int(row_early and text),
                row=int(row_early),
                missing=int(outcome.bucket == "unknown"),
            )
            cell["text_time_" + outcome.bucket] += 1
            if not row_early and text:
                cell["cause_card_after_transcript"] += 1
            if not text:
                cell["cause_" + (outcome.server_cause or outcome.device_cause or "unattributed")] += 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("output", type=Path)
    ap.add_argument("--cohort-dir", required=True, type=Path)
    ap.add_argument("--snapshot")
    ap.add_argument("--days", type=int, default=7, help="Whole local days to read before the cutoff's day")
    ap.add_argument("--previous", type=Path, help="Stored history series.json this run will be folded into")
    ap.add_argument("--cutoff", help="End the window at this earlier whole hour to rebuild a closed range")
    connection_args(ap)
    args = ap.parse_args()
    read_at = report.parse_time(args.snapshot) if args.snapshot else int(time.time() // 60) * 60
    if read_at is None or read_at % 60:
        ap.error("snapshot must be a whole-minute ISO timestamp")
    read_at = int(read_at)
    cutoff = int((read_at - 1200) // 3600) * 3600
    scan_end = read_at
    if args.cutoff:
        chosen = report.parse_time(args.cutoff)
        if chosen is None or chosen % 3600 or chosen > cutoff:
            ap.error("cutoff must be a whole-hour ISO timestamp at least 20 minutes before the snapshot")
        # A conversation row is created before its last speech, so nothing later belongs to the window.
        cutoff = scan_end = int(chosen)
    if args.days < 7:
        ap.error("the trailing-week cards need at least seven days")
    end_midnight = stamp(
        datetime.fromtimestamp(cutoff, NY).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    )
    previous = json.loads(args.previous.read_text()) if args.previous else None
    start = window_start(datetime.fromtimestamp(end_midnight, NY), args.days, previous)
    print("window starts", datetime.fromtimestamp(start, NY).date(), flush=True)
    store = Snapshot(read_at, start, cutoff, project=args.project, configuration=args.gcloud_configuration, database=args.database)
    cohort_dir = args.cohort_dir
    segments = report.read_segments([f"{name}={cohort_dir / (name + '-ids.txt')}" for name in ("treatment", "control")])
    if segments["treatment"] & segments["control"]:
        raise ValueError("Treatment and control memberships overlap")
    groups = {account: group for group, accounts in segments.items() for account in accounts}
    legacy, by_user = defaultdict(Counter), defaultdict(list)
    first = int(start - report.MAX_CONVERSATION_SECONDS)
    bounds = [(t, min(t + 600, scan_end)) for t in range(first, scan_end, 600)]
    with ThreadPoolExecutor(16) as pool:
        for i, (rows, convs) in enumerate(pool.map(partial(store.scan_slice, buckets=windows), bounds)):
            for key, val in rows.items():
                legacy[key].update(val)
            for c, early in convs:
                by_user[c.account].append((c, early))
            if i % 400 == 0:
                print("slices", i, "/", len(bounds), flush=True)
    rates = defaultdict(list)
    legacy_vol = Counter()
    for (window, uid), v in legacy.items():
        if v["n"] < 5:
            continue
        for group in ["all"] + ([groups[uid]] if uid in groups else []):
            rates[window, group].append(v["yes"] / v["n"])
            legacy_vol[window, group] += v["n"]
    cells = defaultdict(Counter)
    with ThreadPoolExecutor(22) as pool:
        for i, (uid, counts) in enumerate(pool.map(partial(store.score_account, collect=collect), by_user.items())):
            for (window, audio), counter in counts.items():
                for group in ["all"] + ([groups[uid]] if uid in groups else []):
                    cell = cells[window, group, audio]
                    cell.update(counter)
                    cell["accounts"] += 1
            if i % 500 == 0:
                print("accounts", i, "/", len(by_user), flush=True)
    rows = []
    for (window, group, audio), c in sorted(cells.items()):
        if audio != "all" and group != "all":
            continue
        rate = rates[window, group] if audio == "all" else []
        rows.append(
            dict(
                period=window[0],
                start=window[1],
                group=group,
                audio=audio,
                legacy=round(100 * statistics.median(rate), 8 if window[0] in ("week", "month") else 4) if rate else None,
                legacy_accounts=len(rate),
                legacy_conversations=legacy_vol[window, group] if rate else 0,
                **c,
            )
        )
    args.output.write_text(json.dumps(dict(snapshot=read_at, cutoff=cutoff, window_start=start, scan_end=scan_end, rows=rows)))
    print("published file rows", len(rows), flush=True)
