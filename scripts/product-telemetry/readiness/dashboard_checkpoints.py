"""Reconstruct five-minute checkpoint evidence at the same read time as the dashboard."""

import argparse
import json
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from snapshot import Snapshot, connection_args, report

STAGES = dict(admitted="admitted_at", recognized="ready_at", ordered="committed_at")


def stage_states(conv, local):
    pieces = report.conversation_pieces(conv, local)
    if not pieces:
        return {stage: "unknown" for stage in STAGES}
    spans, target, tolerance = report.speech_coverage(conv, pieces)
    deadline = conv.finished_at + report.TARGET_SECONDS
    states = {}
    for stage, attr in STAGES.items():
        observed = [
            (getattr(p, attr), p) for p in pieces if getattr(p, attr) is not None and getattr(p, attr) <= deadline
        ]
        if report.first_cover(observed, spans, target, tolerance)[0] is not None:
            states[stage] = "yes"
            continue
        missing = [p for p in pieces if getattr(p, attr) is None]
        possible = observed + [(deadline, p) for p in missing]
        states[stage] = (
            "unknown" if missing and report.first_cover(possible, spans, target, tolerance)[0] is not None else "no"
        )
    return states


def collect(counts, conv, row_on_time, outcome, pieces):
    evidence = stage_states(conv, pieces)
    text = outcome.bucket == "le_5m"
    route = "batch" if outcome.audio in ("fresh", "old") else "fallback"
    for period, start in starts.items():
        if conv.finished_at < start:
            continue
        c = counts[period]
        c.update(
            n=1,
            record=int(row_on_time),
            transcript=int(text),
            both=int(text and row_on_time),
            batch=int(route == "batch"),
            fallback=int(route == "fallback"),
            unknown_text=int(outcome.bucket == "unknown"),
            record_only=int(row_on_time and not text),
            transcript_only=int(text and not row_on_time),
            neither=int(not row_on_time and not text),
        )
        for stage, state in evidence.items():
            c[stage + "_" + state] += 1
        for stage, success in [("transcript", text), ("both", text and row_on_time)]:
            c[route + "_" + stage] += int(success)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("output", type=Path)
    connection_args(parser)
    args = parser.parse_args()
    reference = json.loads(args.reference.read_text())
    if reference.get("merged"):
        parser.error("the reference must be the series.json this run wrote, not the stored history")
    periods = {"last3h", "today", "last7d"}
    expected = {
        r["period"]: r for r in reference["rows"] if r["period"] in periods and r["group"] == r["audio"] == "all"
    }
    starts = {k: r["start"] for k, r in expected.items()}
    cutoff, read_at = reference["cutoff"], reference["snapshot"]
    scan_end = reference.get("scan_end", read_at)
    start = min(starts.values())
    store = Snapshot(read_at, start, cutoff, project=args.project, configuration=args.gcloud_configuration, database=args.database)
    first = int(start - report.MAX_CONVERSATION_SECONDS)
    bounds = [(t, min(t + 600, scan_end)) for t in range(first, scan_end, 600)]
    accounts = defaultdict(list)
    with ThreadPoolExecutor(16) as pool:
        for i, (_, records) in enumerate(pool.map(partial(store.scan_slice, buckets=lambda _: ()), bounds)):
            for conv, early in records:
                accounts[conv.account].append((conv, early))
            if i % 400 == 0:
                print("scanned", i, "of", len(bounds), flush=True)
    totals = defaultdict(Counter)
    with ThreadPoolExecutor(24) as pool:
        for i, (_, counts) in enumerate(pool.map(partial(store.score_account, collect=collect), accounts.items())):
            for period, cell in counts.items():
                totals[period].update(cell)
            if i % 400 == 0:
                print("scored", i, "of", len(accounts), flush=True)
    for period, ref in expected.items():
        c = totals[period]
        if (c["n"], c["record"], c["transcript"], c["both"]) != (ref["n"], ref["row"], ref["text"], ref["both"]):
            raise ValueError(f"Snapshot totals disagree for {period}")
        if c["record_only"] + c["transcript_only"] + c["neither"] + c["both"] != c["n"]:
            raise ValueError(f"Deadline outcomes do not partition {period}")
        for s in STAGES:
            if sum(c[s + "_" + v] for v in ("yes", "no", "unknown")) != c["n"]:
                raise ValueError(f"Checkpoint states do not partition {period} for {s}")
    args.output.write_text(json.dumps(dict(snapshot=read_at, cutoff=cutoff, periods=totals), indent=2))
    print("reconciled three windows", flush=True)
