"""Generate anonymous period totals for the PostHog conversation speed dashboard."""

import argparse
import json
import statistics
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from zoneinfo import ZoneInfo
from release_hour_reader import read_release_hours
from mobile_release import load_hours, score_with_release
from snapshot import Snapshot, connection_args, report

NY = ZoneInfo("America/New_York")


def stamp(ts):
    return int(ts)


def windows(finish):
    hour = int(finish // 3600) * 3600
    day = datetime.fromtimestamp(hour, NY).replace(hour=0, minute=0, second=0, microsecond=0)
    yield ("hour", hour)
    yield ("day", stamp(day.timestamp()))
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
    source = ap.add_mutually_exclusive_group()
    source.add_argument("--posthog-project", type=int, help="Read hourly build observations directly from PostHog")
    source.add_argument("--build-hours", type=Path, nargs="+", help="Private hourly release observation CSV exports")
    connection_args(ap)
    args = ap.parse_args()
    read_at = report.parse_time(args.snapshot) if args.snapshot else int(time.time() // 60) * 60
    if read_at is None or read_at % 60:
        ap.error("snapshot must be a whole-minute ISO timestamp")
    read_at = int(read_at)
    cutoff = int((read_at - 1200) // 3600) * 3600
    end_midnight = stamp(
        datetime.fromtimestamp(cutoff, NY).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    )
    start = int((datetime.fromtimestamp(end_midnight, NY) - timedelta(days=7)).timestamp())
    store = Snapshot(read_at, start, cutoff, project=args.project, configuration=args.gcloud_configuration)
    cohort_dir = args.cohort_dir
    segments = report.read_segments([f"{name}={cohort_dir / (name + '-ids.txt')}" for name in ("treatment", "control")])
    if segments["treatment"] & segments["control"]:
        raise ValueError("Treatment and control memberships overlap")
    groups = {account: group for group, accounts in segments.items() for account in accounts}
    hours = load_hours(args.build_hours) if args.build_hours else {}
    if args.posthog_project is not None:
        first_hour = (int(start - report.MAX_CONVERSATION_SECONDS) // 3600 - 1) * 3600
        hours = read_release_hours(args.posthog_project, first_hour, cutoff)
    legacy, by_user = defaultdict(Counter), defaultdict(list)
    first = int(start - report.MAX_CONVERSATION_SECONDS)
    bounds = [(t, min(t + 600, read_at)) for t in range(first, int(read_at), 600)]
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
    release_cells = defaultdict(Counter)
    score = partial(score_with_release, store=store, collect=collect, hours=hours, timezone=NY)
    with ThreadPoolExecutor(22) as pool:
        for i, (uid, counts, releases) in enumerate(pool.map(score, by_user.items())):
            for (day, release), totals in releases.items():
                cell = release_cells[day, release, groups.get(uid, "unassigned")]
                cell.update(totals)
                cell["accounts"] += 1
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
                legacy=round(100 * statistics.median(rate), 4) if rate else None,
                legacy_accounts=len(rate),
                legacy_conversations=legacy_vol[window, group] if rate else 0,
                **c,
            )
        )
    data = dict(snapshot=read_at, cutoff=cutoff, rows=rows)
    data["mobile_release_rows"] = [
        dict(day_epoch=day, mobile_release=release, rollout_assignment=group, **totals)
        for (day, release, group), totals in sorted(release_cells.items())
    ]
    args.output.write_text(json.dumps(data))
    print("published file rows", len(rows), flush=True)
