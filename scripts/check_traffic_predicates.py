"""Dry-run active predicates with python3 scripts/check_traffic_predicates.py.

Add a named predicate for each proposed route. Use only measured dimensions.
A match proves reachability on the fixture, not eligibility under other guards.
"""

# K-087, Cloud Run backend-sync, 2026-12-19 19:30 to 12-20 19:30 UTC.
# Project all uploads onto their common query keys. No values or identifiers.
TRAFFIC = [
    {
        "count": 1_715_075,
        "service": "backend-sync",
        "method": "POST",
        "path": "/v2/sync-local-files",
        "query_keys": {"audio_start_seconds", "audio_end_seconds"},
    },
]


def sync_upload(request):
    return request["method"] == "POST" and request["path"] == "/v2/sync-local-files"


ACTIVE = {
    "sync upload": sync_upload,
    "backend-sync audio bounds": lambda r: sync_upload(r)
    and r["service"] == "backend-sync"
    and {"audio_start_seconds", "audio_end_seconds"} <= r["query_keys"],
}


def check(predicates, traffic):
    total = sum(row["count"] for row in traffic)
    failed = False
    for name, matches in predicates.items():
        hits = sum(row["count"] for row in traffic if matches(row))
        percent = f"{hits / total:.4%}" if hits else "0%"
        print(f"{name}: {percent} match ({hits}/{total})")
        failed |= hits == 0
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(check(ACTIVE, TRAFFIC))
