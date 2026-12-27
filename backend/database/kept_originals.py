"""Merge custody and destination evidence for original uploads."""

import logging
from contextlib import suppress
from datetime import datetime, timezone
from itertools import chain

from google.api_core.exceptions import NotFound
from prometheus_client import Counter

from database import recording_cuts, session_audio_purge_jobs as jobs
from database._client import get_firestore_client

logger = logging.getLogger(__name__)
KEPT = Counter(
    'omi_sync_merge_originals_kept_total',
    'Merge original custody decisions and source recording outcomes.',
    ['record'],
)
for _record in ('written', 'failed', 'unlisted', 'uncounted'):
    KEPT.labels(_record)


def owe(uid, sources):
    """Record the time of owner intent on existing merge rows. This timestamp grants no authority."""
    try:
        client = get_firestore_client()
        refs = [jobs.originals_ref(client, uid, source) for source in dict.fromkeys(sources())]
        for row in client.get_all(refs, timeout=5, retry=None) if refs else ():
            said = row.to_dict() or {}
            if said.get('original_merged_into') and not said.get('original_owed_at'):
                with suppress(NotFound):
                    row.reference.update({'original_owed_at': datetime.now(timezone.utc)}, timeout=5, retry=None)
    except Exception as error:
        KEPT.labels('uncounted').inc()
        logger.warning('event=merge_original_owed uid=%s error_type=%s', uid, type(error).__name__)


def merged_by_hand(row: dict) -> dict[str, list[str]]:
    """What a merge made this row from. A voice sample names the conversation it was cut from."""
    merge = ((row.get('external_data') or {}).get('merge_metadata')) or {}
    return {
        **({'recordings': sorted(ids)} if (ids := recording_cuts.recording_ids(row)) else {}),
        'merge_sources': merge.get('source_conversation_ids') or [],
        'merge_ancestors': [*(merge.get('earlier_source_ids') or []), *(merge.get('joined_source_ids') or [])],
    }


def record_destination(uid, conversation_id, row, merged_into, paused):
    def ancestors():
        named = merged_by_hand(row)
        return chain(named['merge_sources'], named['merge_ancestors'])

    if not merged_into:
        owe(uid, ancestors)


def handle_originals(bucket, uid, cid, merged_into, keep_shared, owner_delete, source_of, real_gcs):
    """Apply the owner checks separately from ordinary merge cleanup."""
    from database import audio_purge

    audio_purge.delete_linked_originals(
        bucket, uid, cid, real_gcs=real_gcs, keep_shared=keep_shared, owner_delete=owner_delete, source_of=source_of
    )
