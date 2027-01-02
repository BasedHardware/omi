"""Buckets an account wipe must be able to reach before it may report success.

Owns the list of required settings and the check; `utils/other/storage.py` owns the purge itself.
Constraint: pure configuration, read at call time. Errors name settings, never values or owners.
"""

from __future__ import annotations

from collections.abc import Mapping
import os

from config.deployment_identity import is_production_deployment

RECORDINGS_BUCKET = 'BUCKET_MEMORIES_RECORDINGS'

# Purged by ``storage.delete_all_user_storage_objects``.
OWNER_STORAGE_BUCKETS = (
    'BUCKET_SPEECH_PROFILES',
    'BUCKET_AUDIO_DERIVED',
    'BUCKET_AUDIO_CANONICAL_REGIONAL',
    'BUCKET_TEMPORAL_SYNC_LOCAL',
    'BUCKET_CHAT_FILES',
    'BUCKET_SCREEN_FRAMES',
    'BUCKET_OMIGLASS',
)
REQUIRED_DELETION_BUCKETS = (*OWNER_STORAGE_BUCKETS, RECORDINGS_BUCKET)

# Read by the wipe, but an unset value cannot hide stored objects.
OPTIONAL_DELETION_BUCKETS = {
    'BUCKET_PRIVATE_CLOUD_SYNC': 'an unset value resolves to a default bucket, which is purged',
    'BUCKET_CANONICAL_AUDIO': 'audio packs are written only where this is set',
    'BUCKET_FRAME_REQUESTS': 'uploads and promotion raise without it',
    'BUCKET_FRAME_REQUESTS_TEMPORARY': 'uploads raise without it',
}


class DeletionBucketNotConfigured(RuntimeError):
    """The purge could not look everywhere it must, so it is unfinished and has to be retried."""

    def __init__(self, names: tuple[str, ...]):
        self.names = names
        super().__init__(f'deletion buckets not configured: {", ".join(names)}')


def require_deletion_buckets(names: tuple[str, ...], env: Mapping[str, str] | None = None) -> None:
    """Raise when a production deployment leaves one of ``names`` unset or blank."""
    env = os.environ if env is None else env
    if not is_production_deployment(env):
        return
    missing = tuple(name for name in names if not (env.get(name) or '').strip())
    if missing:
        raise DeletionBucketNotConfigured(missing)
