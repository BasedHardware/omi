"""Upload originals that the cleanup of a merge leaves where they are while the audio purge is paused."""

import json
import logging
import time
from contextlib import suppress
from datetime import datetime, timezone

from google.api_core.exceptions import NotFound
from google.cloud import firestore
from prometheus_client import Counter

from database import archive_links, session_audio_purge_jobs as jobs
from database._client import get_firestore_client, run_in_transaction
from database.legal_holds import DestructiveOperationInProgress, external_write_fence
from database.privacy_check_metrics import ORIGINAL_DECISIONS

logger = logging.getLogger(__name__)
KEPT = Counter(
    'omi_sync_merge_originals_kept_total',
    'Upload originals that the cleanup of a merge left, by whether that was recorded. unlisted counts cleanups, and '
    'uncounted deletes of merged conversations that could not mark their records as owed',
    ['record'],
)
for _record in ('written', 'failed', 'unlisted', 'uncounted'):
    KEPT.labels(_record)
# Seconds between the attempts to record, while another delete of the same account is at work.
_WAITS = (1, 3, 6)
_CLOCKS = ('original_due', 'original_overdue_at', 'original_open', 'original_held', 'dispatched_at')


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
    then leads to itself. If the owner has deleted the merged conversation by now, the original is owed at once."""
    client = get_firestore_client()
    ref = jobs.originals_ref(client, uid, conversation_id)
    mark = client.collection('users').document(uid).collection(jobs.TOMBSTONES).document(merged_into)

    def write(tx):
        with external_write_fence(uid, firestore_client=client, transaction=tx):
            row = ref.get(transaction=tx, timeout=5).to_dict() or {}
            into = conversation_id if row.get('original_merged_into', merged_into) != merged_into else merged_into
            says = {'last_outcome': 'shared', 'original_merged_into': into}
            gone = mark.get(transaction=tx, timeout=5)
            if gone.exists and not (gone.to_dict() or {}).get('kept_by_merge'):
                says['original_owed_at'] = row.get('original_owed_at') or datetime.now(timezone.utc)
            if row:
                stopped = dict.fromkeys(_CLOCKS, firestore.DELETE_FIELD)
                tx.update(ref, {**stopped, **says})
                return () if row.get('last_outcome') == 'shared' else ('shared',)
            source = dict(
                originals=True, original_owner=uid, original_id=conversation_id, armed_at=datetime.now(timezone.utc)
            )
            tx.set(ref, {**source, **says})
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


def owe(uid, sources):
    """The owner deleted the conversation that merges had put the words of ``sources`` into. What a merge left of them is
    owed from now on: it is counted, with its age, until a delete takes it. This erases nothing, never raises and does
    not wait for long. ``sources`` is called here, so a list that cannot be read does not stop the delete either."""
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
