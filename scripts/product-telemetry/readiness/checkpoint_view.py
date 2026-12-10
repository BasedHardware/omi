"""Build a PostHog saved query with counts and observability for each readiness checkpoint."""

import argparse
import json
from pathlib import Path

from dashboard_views import view_sql


def checkpoint_view(data, reference):
    rows = []
    for period, c in data["periods"].items():
        n, batch, fallback = c["n"], c["batch"], c["fallback"]
        unknown_text = c["unknown_text"]
        unknown_rows = [
            r for r in reference["rows"] if r["period"] == period and r["group"] == "all" and r["audio"] == "unknown"
        ]
        unknown_with_record = sum(r["row"] for r in unknown_rows)
        if sum(r["n"] for r in unknown_rows) != unknown_text:
            raise ValueError(f"Unknown transcript counts disagree for {period}")
        if c.get("batch_transcript", 0) + c.get("fallback_transcript", 0) != c["transcript"]:
            raise ValueError(f"Transcript paths do not reconcile for {period}")
        if c.get("batch_both", 0) + c.get("fallback_both", 0) != c["both"]:
            raise ValueError(f"Combined paths do not reconcile for {period}")

        def add(rank, name, scope, total, passed, unknown):
            if not (unknown <= total and (passed is None or 0 <= passed <= total - unknown)):
                raise ValueError(f"Invalid checkpoint count for {period} at {name}")
            rows.append([period, rank, name, scope, total, passed, unknown, data["cutoff"]])

        add(1, "Last recorded speech · clock starts", "All eligible", n, n, 0)
        add(2, "Capture sealed / upload started", "Client clocks", n, None, n)
        for rank, name, stage in [
            (3, "Audio admitted", "admitted"),
            (5, "Recognition result ready", "recognized"),
            (6, "Result committed in order", "ordered"),
        ]:
            missing = c.get(stage + "_unknown", 0) - fallback
            if not (missing >= 0):
                raise ValueError(f"Fallback count exceeds unknown checkpoints for {period}")
            passed = c.get(stage + "_yes", 0)
            if passed + missing + c.get(stage + "_no", 0) != batch:
                raise ValueError(f"Batch checkpoint states do not reconcile for {period}")
            add(rank, name, "Matched batch", batch, passed, missing)
        add(4, "First worker lease", "Batch · fleet timing only", batch, None, batch)
        add(7, "Transcript persisted", "Matched batch", batch, c.get("batch_transcript", 0), 0)
        add(
            8,
            "Speech landed · fallback clock",
            "No batch match",
            fallback,
            c.get("fallback_transcript", 0),
            unknown_text,
        )
        add(9, "Transcript ready · metric 2", "All eligible", n, c["transcript"], unknown_text)
        add(10, "Builder wake / first pass", "Builder · no joined clock", n, None, n)
        add(11, "Record created · metric 1 endpoint", "All eligible", n, c["record"], 0)
        add(12, "Record and transcript · metric 3", "All eligible", n, c["both"], unknown_with_record)
    return view_sql(
        [
            "window_name",
            "stage_order",
            "checkpoint",
            "scope_name",
            "scope_size",
            "confirmed_count",
            "unknown_count",
            "cutoff_epoch",
        ],
        rows,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("checkpoints", type=Path)
    p.add_argument("reference", type=Path)
    args = p.parse_args()
    print(checkpoint_view(json.loads(args.checkpoints.read_text()), json.loads(args.reference.read_text())))
