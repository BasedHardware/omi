"""Account-level release observations for the readiness snapshot and dashboard queries."""

import csv
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from dashboard_views import view_sql

QUERIES = Path(__file__).parent / "queries"
ASSIGNMENT = (
    "multiIf(person_id IN COHORT @@treatment@@ AND person_id IN COHORT @@control@@, 'overlap', "
    "person_id IN COHORT @@treatment@@, 'treatment', person_id IN COHORT @@control@@, 'control', 'unassigned')"
)


def release_query(sql, event_window):
    source = (QUERIES / "mobile-release-events.hogql").read_text().strip()
    return sql.replace("@@mobile_events@@", source.replace("@@event_window@@", event_window)).replace(
        "@@assignment@@", ASSIGNMENT
    )


def load_hours(paths):
    hours = {}
    for path in paths:
        with path.open(newline="") as handle:
            rows = csv.DictReader(handle)
            if rows.fieldnames != ["uid", "hour_epoch", "mobile_release", "expected_rows"]:
                raise ValueError("Expected a release-hour-export CSV with its original header")
            count = total = 0
            for row in rows:
                count += 1
                expected = int(row["expected_rows"])
                if count > 1 and expected != total:
                    raise ValueError("Inconsistent release export row counts")
                total = expected
                key = (row["uid"], int(row["hour_epoch"]))
                release = row["mobile_release"]
                if (
                    not key[0]
                    or key[1] % 3600
                    or not re.fullmatch(r"unknown|mixed|(ios|android)/[1-9][0-9]{0,9}", release)
                ):
                    raise ValueError("Invalid account-hour observation")
                if key in hours:
                    raise ValueError("Duplicate account-hour in release inputs")
                hours[key] = release
            if count != total:
                raise ValueError("Truncated release export: export shorter non-overlapping windows")
    return hours


def score_with_release(item, *, store, collect, hours, timezone):
    release_counts = defaultdict(Counter)

    def collect_both(counts, conv, row_early, outcome, pieces):
        collect(counts, conv, row_early, outcome, pieces)
        # Freeze evidence before capture starts, even for delayed uploads spanning an upgrade.
        prior_hour = int(conv.started_at // 3600 - 1) * 3600
        # The shared classifier substitutes finish for a missing start to time the transcript.
        release = hours.get((conv.account, prior_hour), "unknown") if conv.started_at < conv.finished_at else "unknown"
        day = datetime.fromtimestamp(conv.finished_at, timezone).replace(hour=0, minute=0, second=0, microsecond=0)
        text = outcome.bucket == "le_5m"
        release_counts[int(day.timestamp()), release].update(
            conversations=1, records=int(row_early), transcripts=int(text), combined=int(row_early and text)
        )

    uid, counts = store.score_account(item, collect_both)
    return uid, counts, release_counts


def readiness_view(series):
    columns = [
        "day_epoch",
        "mobile_release",
        "rollout_assignment",
        "accounts",
        "conversations",
        "records",
        "transcripts",
        "combined",
    ]
    columns.append("cutoff_epoch")
    rows = [tuple(row[k] for k in columns[:-1]) + (series["cutoff"],) for row in series.get("mobile_release_rows", [])]
    if rows:
        return view_sql(columns, rows)
    # Legacy snapshots and empty windows can still replace an older dashboard view.
    return view_sql(columns, [(0, "unknown", "unassigned", 0, 0, 0, 0, 0, series["cutoff"])]) + " WHERE 0"
