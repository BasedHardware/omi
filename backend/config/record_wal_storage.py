"""Archive infrastructure identity shared by WAL custody and privacy erasure."""

import os

from config.rollout_cohorts import runtime_ceiling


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


def _env_percent(env: str) -> float:
    """The env percent in (0, 100]; anything else is 0."""
    try:
        percent = float(os.getenv(env, '0'))
    except ValueError:
        return 0.0
    return percent if 0 < percent <= 100 else 0.0


def _new_canonical_route(uid: str, env: str, cohort: str, *, ceiling: bool = False) -> str | None:
    from config.policy.batch import cohort_bucket

    regional = canonical_regional_bucket()
    if not regional:
        return None
    percent = _env_percent(env)
    if percent and ceiling:
        # The ceiling can only lower: no document value raises the reviewed env percent.
        percent = min(percent, runtime_ceiling(cohort))
    if percent and cohort_bucket(uid, cohort, bits=64) < percent:
        return regional
    return None


def new_record_wal_route(uid: str) -> str | None:
    """Choose a destination only while reserving a new logical WAL file."""
    return _new_canonical_route(uid, 'AUDIO_CANONICAL_REGIONAL_WAL_PERCENT', 'canonical-regional-wal')


def raw_live_regional_bucket() -> str:
    # WAL may provision the shared destination independently. Raw-live
    # reservations and discovery are separate and stay enabled across rollback.
    if os.getenv('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED', '').lower() == 'true':
        return canonical_regional_bucket()
    return ''


def raw_live_env_percent() -> float:
    """The env percent while raw-live can choose the regional bucket, else 0 (no ceiling read)."""
    return _env_percent('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT') if raw_live_regional_bucket() else 0.0


def new_raw_live_route(uid: str) -> str | None:
    """Choose a destination only while reserving a conversation-linked raw-live pack."""
    if not raw_live_regional_bucket():
        return None
    return _new_canonical_route(
        uid, 'AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT', 'canonical-regional-raw-live', ceiling=True
    )
