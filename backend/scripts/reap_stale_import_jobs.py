"""Reap stale pending/processing import jobs across the fleet.

Dry-run by default; pass ``--apply`` to transition stale jobs to ``failed``
and delete any staged GCS import archives. Prints only aggregate counts and
non-PII job metadata (job_id, status, source_type, age_seconds) — never UIDs.

    python scripts/reap_stale_import_jobs.py
    python scripts/reap_stale_import_jobs.py --dry-run --stale-minutes 30 --limit 500
    python scripts/reap_stale_import_jobs.py --apply --stale-minutes 30 --limit 500
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import sys
from pathlib import Path
from typing import Any, Dict, Optional

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from database import import_jobs as import_jobs_db  # noqa: E402
from database._client import get_firestore_client  # noqa: E402
from utils.other import storage  # noqa: E402


def _freshest_age_seconds(job: Dict[str, Any], now: datetime) -> Optional[int]:
    timestamps = [
        ts
        for field in ('lease_expires_at', 'heartbeat_at', 'started_at', 'created_at')
        if (ts := import_jobs_db._parse_job_timestamp(job.get(field))) is not None
    ]
    if not timestamps:
        return None
    return max(0, int((now - max(timestamps)).total_seconds()))


def reap_stale_jobs(
    client: Any,
    *,
    apply: bool = False,
    stale_minutes: int = 30,
    limit: int = 500,
    now: Optional[datetime] = None,
) -> Dict[str, int]:
    """Scan active import jobs and optionally reap stale ones."""
    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=timezone.utc)
    stale_after_seconds = max(60, int(stale_minutes) * 60)

    active_jobs = import_jobs_db.list_active_import_jobs(limit=limit, firestore_client=client)
    counts = {
        'scanned': len(active_jobs),
        'stale': 0,
        'reaped': 0,
        'skipped_active': 0,
        'archives_deleted': 0,
    }

    for job in active_jobs:
        job_id = str(job.get('id') or '')
        status = str(job.get('status') or 'unknown')
        source_type = str(job.get('source_type') or 'unknown')
        if not job_id or not import_jobs_db.is_import_job_stale(
            job, now=current_time, stale_after_seconds=stale_after_seconds
        ):
            counts['skipped_active'] += 1
            continue

        counts['stale'] += 1
        age_seconds = _freshest_age_seconds(job, current_time)
        print(
            f'stale_job id={job_id} status={status} source_type={source_type} '
            f'age_seconds={age_seconds if age_seconds is not None else "unknown"}'
        )

        if not apply:
            continue

        reaped = import_jobs_db.reap_stale_import_job_if_stale(
            job_id,
            now=current_time,
            stale_after_seconds=stale_after_seconds,
            firestore_client=client,
        )
        if reaped is not None:
            counts['reaped'] += 1
            upload_bucket = reaped.get('upload_bucket') or job.get('upload_bucket')
            upload_blob = reaped.get('upload_blob') or job.get('upload_blob')
            if upload_bucket and upload_blob:
                storage.delete_import_archive(upload_bucket, upload_blob)
                counts['archives_deleted'] += 1

    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Reap stale pending/processing import jobs.')
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        '--dry-run', action='store_true', help='Preview stale jobs without mutating Firestore (default).'
    )
    mode_group.add_argument('--apply', action='store_true', help='Fail stale jobs and remove staged GCS archives.')
    parser.add_argument('--stale-minutes', type=int, default=30, help='Stale threshold in minutes (default: 30).')
    parser.add_argument('--limit', type=int, default=500, help='Maximum active jobs to scan (default: 500).')
    args = parser.parse_args(argv)

    counts = reap_stale_jobs(
        get_firestore_client(),
        apply=bool(args.apply),
        stale_minutes=args.stale_minutes,
        limit=args.limit,
    )
    mode_label = 'applied' if args.apply else 'dry_run'
    summary = ' '.join(f'{k}={v}' for k, v in counts.items())
    print(f'{mode_label} {summary}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
