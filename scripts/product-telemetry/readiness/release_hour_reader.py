"""Load recent account/build observations into memory during the Firestore refresh."""

import os
import sys
from pathlib import Path

from mobile_release import QUERIES, release_query

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "posthog"))
from apply import Client


def read_release_hours(project, start, end, *, host="https://us.posthog.com", client=None):
    if client is None:
        key = os.environ.get("POSTHOG_PERSONAL_API_KEY")
        if not key:
            raise ValueError("--posthog-project needs POSTHOG_PERSONAL_API_KEY with query read access")
        client = Client(host, key, project)
    template = (QUERIES / "release-hour-export.hogql").read_text()
    hours = {}

    def read_slice(lo, hi):
        sql = release_query(template, f"timestamp >= toDateTime({lo}) AND timestamp < toDateTime({hi})")
        result = client.request(
            "POST", f"/api/projects/{project}/query/", {"query": {"kind": "HogQLQuery", "query": sql}}
        )
        if result.get("columns") != ["uid", "hour_epoch", "mobile_release", "expected_rows"]:
            raise ValueError("Unexpected PostHog build observation result")
        rows = result["results"]
        if result.get("hasMore") or (rows and int(rows[0][3]) != len(rows)):
            mid = (lo + (hi - lo) // 2) // 3600 * 3600
            if mid <= lo:
                raise ValueError("PostHog truncated a one-hour observation query")
            read_slice(lo, mid)
            read_slice(mid, hi)
            return
        for uid, hour, release, _ in rows:
            hours[uid, int(hour)] = release

    for lo in range(start, end, 86400):
        read_slice(lo, min(lo + 86400, end))
    return hours
