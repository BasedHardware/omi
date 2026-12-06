"""Rebuild conversation latency distributions and the first five minutes from one Firestore snapshot."""

import argparse
import json
import math
import statistics
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import partial
from pathlib import Path
from zoneinfo import ZoneInfo

import card_trace
from calendar_view import calendar_windows
from snapshot import Snapshot, connection_args, report

NY = ZoneInfo("America/New_York")
ATTRS = ["admitted_at", "ready_at", "committed_at", "written_at"]
STAGES = ["admitted", "recognized", "ordered", "written"]
ALL_STAGES = [*STAGES, "record_tail"]
SAMPLE_KEYS = [mode + "_" + stage for mode in ("elapsed", "interval") for stage in ALL_STAGES]
CARD_STAGES = tuple(card_trace.STAGES)
receipts = {}
SAMPLE_KEYS += ["unit_" + stage for stage in STAGES]


AGE_INTERVAL_KEYS = [f"{age}_interval_{stage}" for age in ("fresh", "old") for stage in ALL_STAGES]


def periods(finish):
    day = datetime.fromtimestamp(finish, NY).replace(hour=0, minute=0, second=0, microsecond=0)
    yield day.date().isoformat()
    yield from calendar_windows(day)
    if finish >= week_start:
        yield "last7d"


def checkpoint_elapsed(conv, pieces):
    """Seconds from last speech until enough of its speech passed each batch checkpoint, and when its text was saved."""
    spans, target, tolerance = report.speech_coverage(conv, pieces)
    elapsed, stamp = [], None
    for attr in ATTRS:
        timed = [(getattr(p, attr), p) for p in pieces if getattr(p, attr) is not None]
        stamp = report.first_cover(timed, spans, target, tolerance)[0]
        elapsed.append(None if stamp is None else max(0.0, stamp - conv.finished_at))
    return elapsed, stamp


def latency_samples(counts, conv, record_seconds, outcome, local):
    pieces = report.conversation_pieces(conv, local)
    saved_at = conv.text_landed_at
    if pieces:
        elapsed, saved_at = checkpoint_elapsed(conv, pieces)
        text_seconds = elapsed[-1]
    else:
        elapsed = []
        text_seconds = None if conv.text_landed_at is None else max(0.0, conv.text_landed_at - conv.finished_at)
    combined = None if text_seconds is None else max(text_seconds, record_seconds)
    if pieces:
        # A recording may contribute to several conversations. A unit is sampled once per owner.
        seen = counts["_internal"].setdefault("seen", set())
        for piece in pieces:
            if piece.unit_id in seen or not collection_start <= piece.captured_until < cutoff:
                continue
            seen.add(piece.unit_id)
            stamps = [piece.captured_until, *[getattr(piece, attr) for attr in ATTRS]]
            for period in periods(piece.captured_until):
                cell = counts[period]
                cell["units"] += 1
                for name, left, right in zip(STAGES, stamps, stamps[1:]):
                    if left is not None and right is not None and right >= left:
                        cell.setdefault("unit_" + name, []).append(right - left)
    times, decisions = card_trace.match(receipts, conv, conv.document_created_at, saved_at)
    if (text_seconds is not None and text_seconds <= 300) != (outcome.bucket == "le_5m"):
        raise ValueError("Transcript completion disagrees with five-minute classification")
    for period in periods(conv.finished_at):
        cell = counts[period]
        cell["n"] += 1
        for stage, seconds in times.items():
            cell.setdefault("card_" + stage, []).append(seconds)
        for decision in decisions:
            cell["card_" + decision] += 1
        cell.setdefault("card_creation", []).append(record_seconds)
        if text_seconds is not None:
            cell.setdefault("card_saved", []).append(text_seconds)
            cell.setdefault("card_after_saved", []).append(max(0.0, record_seconds - text_seconds))
            cell["card_already_created"] += record_seconds <= text_seconds
        cell["row5"] += record_seconds <= 300
        cell["text5"] += text_seconds is not None and text_seconds <= 300
        cell["both5"] += combined is not None and combined <= 300
        if combined is not None:
            cell.setdefault("text", []).append(text_seconds)
            cell.setdefault("both", []).append(combined)
        if not elapsed:
            continue
        cell["batch"] += 1
        checkpoints = [0.0, *elapsed, combined]
        for name, previous, current in zip(ALL_STAGES, checkpoints, checkpoints[1:]):
            if current is not None:
                cell.setdefault("elapsed_" + name, []).append(current)
            if current is not None and previous is not None and current >= previous:
                duration = current - previous
                cell.setdefault("interval_" + name, []).append(duration)
                if period != "last7d":
                    cell.setdefault(f"{outcome.audio}_interval_{name}", []).append(duration)
        for name, value in zip(STAGES, elapsed):
            cell[name] += value is not None and value <= 300
        # Only full, chronologically consistent traces can be divided into disjoint intervals.
        if any(x is None for x in elapsed) or elapsed != sorted(elapsed):
            continue
        cell["traced"] += 1
        previous = 0.0
        for name, value in zip([*STAGES, "record_tail"], [*elapsed, combined]):
            current = min(300.0, value)
            cell["time_" + name] += current - previous
            previous = current
        cell["total_seconds"] += min(300.0, combined)


def quantile(values, p):
    index = (len(values) - 1) * p
    i = math.floor(index)
    return values[i] + (values[math.ceil(index)] - values[i]) * (index - i)


def distribution(values, eligible):
    values.sort()
    stats = [statistics.fmean(values), *[quantile(values, p) for p in (0.5, 0.9, 0.95, 0.99)]] if values else [None] * 5
    return dict(eligible=eligible, observed=len(values), **dict(zip(("mean", "p50", "p90", "p95", "p99"), stats)))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("reference", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--card-pass-log", type=Path, help="Cloud Logging textPayload export of v3_card_pass lines")
    connection_args(p)
    args = p.parse_args()
    ref = json.loads(args.reference.read_text())
    if ref.get("merged"):
        p.error("the reference must be the series.json this run wrote, not the stored history")
    read_at, cutoff = ref["snapshot"], ref["cutoff"]
    scan_end = ref.get("scan_end", read_at)
    receipts = card_trace.read_receipts(args.card_pass_log, read_at)
    selected = [r for r in ref["rows"] if r["period"] in ("day", "last7d") and r["group"] == r["audio"] == "all"]
    expected = {
        ("last7d" if r["period"] == "last7d" else datetime.fromtimestamp(r["start"], NY).date().isoformat()): r
        for r in selected
    }
    week_start = expected["last7d"]["start"]
    start = collection_start = ref.get("window_start", min(r["start"] for r in selected))
    expected.update({
        (r["period"], r["start"]): r for r in ref["rows"]
        if r["period"] in ("week", "month") and r["group"] == r["audio"] == "all"
    })
    store = Snapshot(read_at, start, cutoff, project=args.project, configuration=args.gcloud_configuration, database=args.database)
    first = int(start - report.MAX_CONVERSATION_SECONDS)
    bounds = [(t, min(t + 600, scan_end)) for t in range(first, scan_end, 600)]
    legacy, accounts = defaultdict(list), defaultdict(list)
    with ThreadPoolExecutor(16) as pool:
        for i, (old, listed) in enumerate(pool.map(partial(store.scan_slice, buckets=periods, latencies=True), bounds)):
            for key, values in old.items():
                legacy[key].extend(values)
            for conv, delay in listed:
                accounts[conv.account].append((conv, delay))
            if i % 400 == 0:
                print("scanned", i, len(bounds), flush=True)
    grouped = defaultdict(list)
    for (period, uid), values in legacy.items():
        if len(values) >= 5:
            grouped[period].extend(values)
    del legacy
    print("accounts", len(accounts), flush=True)
    totals = defaultdict(Counter)
    with ThreadPoolExecutor(24) as pool:
        for i, (_, cells) in enumerate(
            pool.map(partial(store.score_account, collect=latency_samples), accounts.items())
        ):
            cells.pop("_internal", None)
            for period, cell in cells.items():
                dst = totals[period]
                for key in ("text", "both", *("card_" + stage for stage in CARD_STAGES), *SAMPLE_KEYS, *AGE_INTERVAL_KEYS):
                    dst.setdefault(key, []).extend(cell.pop(key, []))
                dst.update(cell)
            if i % 400 == 0:
                print("scored", i, len(accounts), flush=True)
    if expected.keys() != totals.keys():
        raise ValueError("Observed latency periods differ from the series snapshot")
    result = {}
    calendar = defaultdict(dict)
    for period, cell in totals.items():
        r = expected[period]
        if (cell["n"], cell["row5"], cell["text5"], cell["both5"]) != (r["n"], r["row"], r["text"], r["both"]):
            raise ValueError(f"Readiness totals disagree for {period}")
        if r["legacy_conversations"] != len(grouped[period]):
            raise ValueError(f"Record counts disagree for {period}")
        if not (abs(sum(cell["time_" + k] for k in [*STAGES, "record_tail"]) - cell["total_seconds"]) < 0.01):
            raise ValueError(f"Stage durations disagree with elapsed time for {period}")
        timings = {k: distribution(cell.pop(k), cell["n"]) for k in ("text", "both")}
        timings["legacy"] = distribution(grouped[period], len(grouped[period]))
        stages = {
            key: distribution(cell.pop(key), cell["units"] if key.startswith("unit_") else cell["batch"])
            for key in SAMPLE_KEYS
        }
        medians = {}
        for stage in ALL_STAGES:
            observed = 0
            for age in ("fresh", "old"):
                sample = cell.pop(f"{age}_interval_{stage}")
                observed += len(sample)
                medians.setdefault(age, {})[stage] = statistics.median(sample) if sample else None
            if period != "last7d" and observed != stages[f"interval_{stage}"]["observed"]:
                raise ValueError(f"Audio ages do not partition {stage} in {period}")
        record_evidence = {
            "at_or_before_end": sum(v == 0 for v in grouped[period]),
            "under_one_second": sum(v < 1 for v in grouped[period]),
        }
        summary = {
            "card_trace": {stage: distribution(cell.pop("card_" + stage), cell["n"]) for stage in CARD_STAGES},
            "timings": timings,
            "checkpoints": cell,
            "stage_timings": stages,
            "record_evidence": record_evidence,
        }
        if period != "last7d":
            summary["interval_medians_by_audio"] = medians
        if isinstance(period, tuple):
            grain, start_epoch = period
            calendar[grain][str(start_epoch)] = summary
        else:
            result[period] = summary
    args.output.write_text(json.dumps(dict(snapshot=read_at, cutoff=cutoff, periods=result, calendar=calendar), indent=2))
    print("verified", len(result), "periods", flush=True)
