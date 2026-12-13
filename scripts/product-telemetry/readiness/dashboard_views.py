"""Build the two snapshot-backed HogQL views from anonymous Firestore period totals."""

import argparse
import json
from pathlib import Path


def literal(value):
    if value is None:
        return "NULL"
    if isinstance(value, str):
        return "'" + value.replace("'", "''") + "'"
    return str(value)


def view_sql(columns, rows):
    projections = ",\n    ".join(f"tupleElement(point, {i}) AS {column}" for i, column in enumerate(columns, 1))
    tuples = ",\n        ".join("(" + ", ".join(map(literal, row)) + ")" for row in rows)
    return f"SELECT\n    {projections}\nFROM (\n    SELECT arrayJoin([\n        {tuples}\n    ]) AS point\n)"


def periods(data):
    columns = [
        "period_kind",
        "start_epoch",
        "cohort_name",
        "audio_kind",
        "eligible",
        "legacy_pct",
        "transcript_count",
        "combined_count",
        "text_5_30",
        "text_30_120",
        "cutoff_epoch",
        "record_count",
    ]
    rows = []
    for r in data["rows"]:
        if r["audio"] not in ("fresh", "old", "all"):
            continue
        if r["period"] == "hour" and (r["start"] < data["cutoff"] - 48 * 3600 or r["group"] != "all"):
            continue
        if not (0 <= r["both"] <= min(r["text"], r["row"]) and max(r["text"], r["row"]) <= r["n"]):
            raise ValueError("Readiness counts exceed the eligible population")
        if r["period"] in ("week", "month"):
            continue  # Published by calendar_view with the pooled distributions.
        rows.append(
            [
                r["period"],
                r["start"],
                r["group"],
                r["audio"],
                r["n"],
                r["legacy"],
                r["text"],
                r["both"],
                r.get("text_time_5_30m", 0),
                r.get("text_time_30m_2h", 0),
                data["cutoff"],
                r["row"],
            ]
        )
    return view_sql(columns, rows)


LABELS = {
    "card_after_transcript": "Record created late after transcript was ready",
    "streamed_text_late": "Streaming transcript arrived late",
    "no_piece_found": "Missing transcript timing evidence",
    "refused_unsupported_language": "Speech recognition declined the language",
    "waited_for_earlier_piece": "Server waited for an earlier audio piece",
    "older_audio_first": "Phone uploaded older audio first",
    "phone_silent": "Phone sent no other audio during the wait",
    "upload_queue": "Phone upload queue was behind",
    "piece_closed_late": "Phone audio file closed late",
    "live_recording_closed_late": "Live recording closed late",
    "fresh_queue_slow": "Server queue for fresh audio was slow",
    "slow_queue_new_audio": "Server queue for new audio was slow",
    "slow_queue_late_audio": "Server queue for late audio was slow",
}


def causes(data):
    rows = []
    for r in data["rows"]:
        if r["period"] not in ("last3h", "last7d") or r["audio"] != "all" or r["group"] != "all":
            continue
        rows.append(
            [
                r["period"],
                "Record created after the deadline",
                100 - r["legacy"] if r["legacy"] is not None else None,
                0,
                0,
            ]
        )
        n_text = n_both = 0
        for k, n in r.items():
            if not k.startswith("cause_") or not n:
                continue
            key = k.removeprefix("cause_")
            in_text = key != "card_after_transcript"
            label = LABELS.get(key, key.replace("_", " ").capitalize())
            rows.append(
                [r["period"], label, None, round(100 * n / r["n"], 5) if in_text else 0, round(100 * n / r["n"], 5)]
            )
            n_text += n if in_text else 0
            n_both += n
        if not (n_text + r["text"] == n_both + r["both"] == r["n"]):
            raise ValueError("Miss reasons do not reconcile to the eligible population")
    return view_sql(["period_kind", "reason", "legacy_pct", "transcript_pct", "combined_pct"], rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("view", choices=["periods", "causes"])
    args = parser.parse_args()
    print({"periods": periods, "causes": causes}[args.view](json.loads(args.data.read_text())))
