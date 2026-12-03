"""Archive infrastructure identity shared by WAL custody and privacy erasure."""

import os


def private_archive_bucket() -> str:
    return os.getenv('BUCKET_PRIVATE_CLOUD_SYNC', 'omi-private-cloud-sync')


def canonical_regional_bucket() -> str:
    name = os.getenv('BUCKET_AUDIO_CANONICAL_REGIONAL', '').strip()
    if name in {private_archive_bucket(), os.getenv('BUCKET_AUDIO_DERIVED', '').strip()}:
        return ''
    return name


def canonical_archive_buckets() -> tuple[str, ...]:
    private = private_archive_bucket()
    regional = canonical_regional_bucket()
    return (private, regional) if regional else (private,)


def new_record_wal_route(uid: str) -> str | None:
    """Choose a destination only while reserving a new logical WAL file."""
    from config.policy.batch import cohort_bucket

    regional = canonical_regional_bucket()
    if not regional:
        return None
    try:
        percent = float(os.getenv('AUDIO_CANONICAL_REGIONAL_WAL_PERCENT', '0'))
    except ValueError:
        return None
    if 0 < percent <= 100 and cohort_bucket(uid, 'canonical-regional-wal', bits=64) < percent:
        return regional
    return None
