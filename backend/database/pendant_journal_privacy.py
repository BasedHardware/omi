"""Current account/privacy fence for the new protocol only.

This is necessary, insufficient authority. Enrollment, effective funded-cloud
authorization, the separate recordings-deletion fence and processing/retention
permissions still need their own checks. A private archive never authorizes
training.
"""

from database.batch_pipeline_privacy import privacy_owner_key, read_batch_owner_snapshot
from database.pendant_journal_intake import IntakeDenied


def require_private_archive(client, tx, uid, key):
    if privacy_owner_key(uid) != key.owner_key:
        raise IntakeDenied('authenticated owner mismatch')
    rows = {}
    generation = read_batch_owner_snapshot(
        client,
        tx,
        uid,
        conversation_ids=(),
        expected_generation=key.generation,
        snapshots=rows,
        read_budget=None,
    )
    user = rows.get('user') or {}
    if (
        generation != key.generation
        or user.get('private_cloud_sync_enabled') is not True
        or user.get('data_protection_level') not in ('standard', 'enhanced')
    ):
        raise IntakeDenied('unavailable private archive authority')
    return user
