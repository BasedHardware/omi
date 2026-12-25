"""Archive infrastructure identity shared by WAL custody and privacy erasure."""

import os


class PrivateArchiveBucketUnset(RuntimeError):
    """This server has no private audio storage, so nothing was saved, read or erased."""

    def __init__(self) -> None:
        super().__init__('BUCKET_PRIVATE_CLOUD_SYNC is not configured')


def private_archive_bucket() -> str | None:
    """The configured bucket name. ``None`` (no default) on a server without private audio storage."""
    return (os.getenv('BUCKET_PRIVATE_CLOUD_SYNC') or '').strip() or None


def required_private_archive_bucket() -> str:
    """For saving and erasing: an unset bucket must fail, never look like an empty one."""
    if name := private_archive_bucket():
        return name
    raise PrivateArchiveBucketUnset


def canonical_regional_bucket() -> str:
    name = os.getenv('BUCKET_AUDIO_CANONICAL_REGIONAL', '').strip()
    if name in {private_archive_bucket(), os.getenv('BUCKET_AUDIO_DERIVED', '').strip()}:
        return ''
    return name


def configured_archive_buckets() -> tuple[str, ...]:
    """For recognising an address: only names this server has, possibly none. Erasure uses the next one."""
    return tuple(filter(None, (private_archive_bucket(), canonical_regional_bucket())))


def canonical_archive_buckets() -> tuple[str, ...]:
    private = required_private_archive_bucket()
    regional = canonical_regional_bucket()
    return (private, regional) if regional else (private,)


def _new_canonical_route(uid: str, env: str, cohort: str) -> str | None:
    from config.policy.batch import cohort_bucket

    regional = canonical_regional_bucket()
    if not regional:
        return None
    try:
        percent = float(os.getenv(env, '0'))
    except ValueError:
        return None
    if 0 < percent <= 100 and cohort_bucket(uid, cohort, bits=64) < percent:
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


def new_raw_live_route(uid: str) -> str | None:
    """Choose a destination only while reserving a conversation-linked raw-live pack."""
    if not raw_live_regional_bucket():
        return None
    return _new_canonical_route(uid, 'AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT', 'canonical-regional-raw-live')
