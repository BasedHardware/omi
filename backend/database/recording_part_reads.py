"""Bounded deletion and retention reads for conversation recording parts."""

from datetime import datetime

from google.cloud.firestore_v1 import FieldFilter

from database.late_rollover_reads import DELETION_PAGE

COLLECTION = 'recording_part_jobs'


def deletion_markers(client, uid: str, since: datetime, transaction):
    """Read the time bounds of recent deletions in the same snapshot as the owner."""
    query = (
        client.collection('users')
        .document(uid)
        .collection('deleted_conversations')
        .where(filter=FieldFilter('deleted_at', '>=', since))
        .select(['started_at', 'finished_at', 'has_merged_sources', 'kept_by_merge', 'sync_merged_into'])
        .limit(DELETION_PAGE)
    )
    return list(query.stream(transaction=transaction))


def due_reviews(client, now: datetime):
    """List one page of stored recordings eligible for a fresh coverage check."""
    return list(
        client.collection_group(COLLECTION)
        .where(filter=FieldFilter('state', '==', 'stored'))
        .where(filter=FieldFilter('review_at', '<=', now))
        .limit(16)
        .stream()
    )
