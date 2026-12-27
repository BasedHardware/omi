"""Upload originals that the cleanup of a merge leaves where they are while the audio purge is paused."""

import hashlib
import json
import logging
import time
from datetime import datetime, timezone

from google.cloud import firestore
from prometheus_client import Counter

from database import archive_links, session_audio_purge_jobs as jobs
from database._client import get_firestore_client, run_in_transaction
from database.legal_holds import DestructiveOperationInProgress, external_write_fence
from database.privacy_check_metrics import ORIGINAL_DECISIONS

logger = logging.getLogger(__name__)
KEPT = Counter(
    'omi_sync_merge_originals_kept_total',
    'Upload originals that the cleanup of a merge left, by whether that was recorded; unlisted counts cleanups',
    ['record'],
)
for _record in ('written', 'failed', 'unlisted'):
    KEPT.labels(_record)
# Seconds between the attempts to record, while another delete of the same account is at work.
_WAITS = (1, 3, 6)
_CLOCKS = ('original_due', 'original_overdue_at', 'original_open', 'dispatched_at')


def _named(metadata):
    """Each list of its own: one that cannot be read must not hide what another says."""
    names = {metadata.get('conversation_id')}
    for field in ('conversation_ids', archive_links.FINAL):
        try:
            names.update(name for name in json.loads(metadata.get(field) or '[]') if isinstance(name, str))
        except (TypeError, ValueError):
            continue
    return names


def _record_source(uid, conversation_id, merged_into):
    """The row a delete writes for an original it had to leave, and where the merge took the words.

    It has no due time, so nothing erases by it. A row that still had one, from a delete that waits for a link, loses
    it: that look would not know of the merge. Two merges that took one source say no more where its words are: the row
    then leads to itself."""
    client = get_firestore_client()
    job = hashlib.sha256(f'originals\x00{uid}\x00{conversation_id}'.encode()).hexdigest()[:40]
    ref = client.collection(jobs.SESSION_AUDIO_COLLECTION).document(job)  # As in ``jobs.owe_originals``.

    def write(tx):
        with external_write_fence(uid, firestore_client=client, transaction=tx):
            row = ref.get(transaction=tx, timeout=5).to_dict() or {}
            into = conversation_id if row.get('original_merged_into', merged_into) != merged_into else merged_into
            if row:
                stopped = dict.fromkeys(_CLOCKS, firestore.DELETE_FIELD)
                tx.update(ref, {**stopped, 'last_outcome': 'shared', 'original_merged_into': into})
                return () if row.get('last_outcome') == 'shared' else ('shared',)
            source = dict(
                originals=True, original_owner=uid, original_id=conversation_id, armed_at=datetime.now(timezone.utc)
            )
            tx.set(ref, {**source, 'last_outcome': 'shared', 'original_merged_into': into})
            return 'opened', 'shared'

    for wait in (*_WAITS, None):
        try:
            for decision in run_in_transaction(client, write):
                ORIGINAL_DECISIONS.labels(decision).inc()
            return
        except DestructiveOperationInProgress:
            if wait is None:
                raise
            time.sleep(wait)


def leave(bucket, uid, conversation_id, merged_into):
    """Erase no original of this source, and record it if there is one, so that a later delete by the owner finds it.

    Never raises: the merge goes on. A record that could not be changed keeps its due time. The counter tells."""
    count, record = 1, 'unlisted'
    try:
        count = sum(
            conversation_id in _named(blob.metadata or {})
            for prefix in ('raw-sync', 'raw-mobile-batch')
            for blob in bucket.list_blobs(prefix=f'{prefix}/{uid}/', versions=True)
        )
        record = 'failed'
        if count:
            _record_source(uid, conversation_id, merged_into)
        record = 'written'
    except Exception as error:
        logger.warning(
            'event=merge_original_kept record=%s uid=%s conversation_id=%s error_type=%s',
            record,
            uid,
            conversation_id,
            type(error).__name__,
        )
    KEPT.labels(record).inc(count)
