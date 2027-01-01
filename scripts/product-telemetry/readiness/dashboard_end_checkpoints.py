"""Time from last speech to each batch checkpoint, for conversations a person closed with End.

The readiness collectors time only conversations that ended by themselves. This one applies the same
checkpoint calculation to the user-ended ones, so the two sets can be read side by side. The clock starts at
the conversation's last speech (``finished_at``), which every row carries, not at the End request, which the
server has stored only since December 3, 2026.

The private output keeps each day's elapsed seconds so a later run can add its days to the stored ones
(``--previous``) and pool whole weeks and months again; the published view holds only the statistics.
"""

import argparse
import json
import statistics
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path

from dashboard_end import COLUMNS, NY, day_start, end_window_start, merged_days, summarize, user_ended
from dashboard_latency import ALL_STAGES, checkpoint_elapsed
from dashboard_views import view_sql
from snapshot import Snapshot, connection_args, report

FIELDS = (*report.CONVERSATION_FIELDS, "source", "v3_end_requested_at")


def conversation(uid, cid, row, created):
    """The user-ended conversation in a row, or nothing when the row is out of scope or has no end time."""
    finish = report.parse_time(row.get("finished_at"))
    if finish is None or not user_ended(row) or row.get("kind") in report.MEDIA_KINDS:
        return None
    return report.Conversation(
        uid,
        cid,
        report.parse_time(row.get("started_at")) or finish,
        finish,
        tuple(row.get("v3_recording_ids") or ()),
        report.parse_time(row.get("v3_speech_landed_at")),
        created,
    )


def checkpoint_samples(counts, conv, record_seconds, _outcome, local, *, week_start):
    """Count the conversation in its day and, when batch audio matches it, keep its seconds per checkpoint."""
    periods = [str(day_start(conv.finished_at)), *(["last7d"] if conv.finished_at >= week_start else [])]
    pieces = report.conversation_pieces(conv, local)
    cell = None
    if pieces:
        elapsed, _ = checkpoint_elapsed(conv, pieces)
        both = None if elapsed[-1] is None else max(elapsed[-1], record_seconds)
        cell = {name: round(v, 3) for name, v in zip(ALL_STAGES, [*elapsed, both]) if v is not None}
    for period in periods:
        counts[period]["ended"] += 1
        if cell is not None:
            counts[period].setdefault("cells", []).append(cell)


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
    store = Snapshot(
        read_at, start, cutoff, project=args.project, configuration=args.gcloud_configuration, database=args.database
    )
    first = int(start - report.MAX_CONVERSATION_SECONDS)
    bounds = [(t, min(t + 600, read_at)) for t in range(first, read_at, 600)]
    accounts, gaps, scanned = defaultdict(list), [], 0

    def read(bound):
        return list(store.conversation_rows(*bound, FIELDS))

    with ThreadPoolExecutor(12) as pool:
        for done, rows in enumerate(pool.map(read, bounds)):
            if done % 200 == 0:
                print("slices", done, "/", len(bounds), flush=True)
            scanned += len(rows)
            for uid, cid, row, created in rows:
                conv = conversation(uid, cid, row, created)
                if conv is None or not start <= conv.finished_at < cutoff:
                    continue
                accounts[uid].append((conv, max(0.0, created - conv.finished_at)))
                requested = report.parse_time(row.get("v3_end_requested_at"))
                if requested is not None:
                    gaps.append(requested - conv.finished_at)
    print("accounts", len(accounts), flush=True)
    totals = defaultdict(lambda: dict(ended=0, cells=[]))
    collect = partial(checkpoint_samples, week_start=cutoff - 7 * 86400)
    with ThreadPoolExecutor(24) as pool:
        for done, (_, cells) in enumerate(pool.map(partial(store.score_account, collect=collect), accounts.items())):
            for period, cell in cells.items():
                totals[period]["ended"] += cell["ended"]
                totals[period]["cells"] += cell.get("cells", [])
            if done % 400 == 0:
                print("scored", done, len(accounts), flush=True)
    last7d = totals.pop("last7d", dict(ended=0, cells=[]))
    try:
        days = merged_days(previous, dict(totals), start)
    except ValueError as error:
        ap.error(str(error))
    rows = summarize(days, last7d, cutoff, ALL_STAGES)
    args.output.write_text(
        json.dumps(dict(snapshot=read_at, cutoff=cutoff, window_start=start, scanned=scanned, days=days, columns=COLUMNS, rows=rows))
    )
    if args.sql:
        args.sql.write_text(view_sql(COLUMNS, rows) + "\n")
    if gaps:
        # How far the End request trails the last speech, for the rows that carry the request time.
        gaps.sort()
        print("end request after last speech: median", round(statistics.median(gaps), 1), "s, n", len(gaps), flush=True)
    print("rows scanned", scanned, "days", len(days), flush=True)
