"""Where an upload goes when it names a conversation that merges have taken away.

A merge erases the conversations that had joined its sources and leaves a deletion mark for each, with
``sync_merged_into`` for the conversation that has their words now. The owner's delete leaves a mark without it. Only
the first can be followed, so a mark that doesn't say is treated as the owner's.
"""

from typing import Any, Literal

from google.cloud import firestore
from prometheus_client import Counter

Reason = Literal['mark_without_target', 'trail_ends']
REFUSED = Counter(
    'omi_merged_upload_target_refused_total',
    'Reads that refused an upload because its named conversation has a mark without a target, or its trail ends',
    ['reason'],
)
for _reason in ('mark_without_target', 'trail_ends'):
    REFUSED.labels(_reason)

# As many as ``conversation_merge_jobs.merged_away`` reads. One conversation is in one finished merge.
JOBS = 10


def refused(reason: Reason) -> None:
    REFUSED.labels(reason).inc()


def marked_target(mark: Any) -> str | None:
    """Where the merge that left this deletion mark took the words, or None: the owner's delete, or it doesn't say."""
    into = (mark.to_dict() or {}).get('sync_merged_into')
    return into if isinstance(into, str) and into and '/' not in into else None


def merged_target(transaction: Any, uid: str, conversation_id: str, *, client: Any = None) -> str | None:
    """Where a finished merge took a conversation that has neither a row nor a mark. Its job is kept for 90 days."""
    from database.conversation_merge_jobs import COLLECTION, KIND, client_for

    query = (
        client_for(client)
        .collection(COLLECTION)
        .where(filter=firestore.FieldFilter('conversation_ids', 'array_contains', conversation_id))
    )
    targets = {
        job.get('merge_target_id')
        for job in (snapshot.to_dict() or {} for snapshot in query.limit(JOBS).stream(transaction=transaction))
        if job.get('kind') == KIND
        and job.get('uid') == uid
        and (job.get('status') == 'completed' or job.get('phase') == 'source_cleanup')
    }
    target = targets.pop() if len(targets) == 1 else None
    return target if isinstance(target, str) and target and '/' not in target else None
