"""Merge custody and destination evidence for original uploads."""

import json
import logging
import time
from contextlib import suppress
from datetime import datetime, timezone
from itertools import chain

from google.api_core.exceptions import NotFound
from google.cloud import firestore
from prometheus_client import Counter

from database import archive_links, recording_cuts, session_audio_purge_jobs as jobs
from database._client import get_firestore_client, run_in_transaction
from database.legal_holds import DestructiveOperationInProgress, external_write_fence
from database.privacy_check_metrics import ORIGINAL_DECISIONS

logger = logging.getLogger(__name__)
KEPT = Counter(
    'omi_sync_merge_originals_kept_total',
    'Merge original custody decisions and source recording outcomes.',
    ['record'],
)
for _record in ('written', 'failed', 'unlisted', 'uncounted'):
    KEPT.labels(_record)
# Seconds between the attempts to record, while another delete of the same account is at work.
_WAITS = (1, 3, 6)
_CLOCKS = (
    'original_due',
    'original_overdue_at',
    'original_open',
    'original_held',
    'dispatched_at',
    'original_review_due_at',
)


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
    """Record the merge destination without scheduling dispatch. Keep the first target and flag disagreements."""
    client = get_firestore_client()
    ref = jobs.originals_ref(client, uid, conversation_id)
    mark = client.collection('users').document(uid).collection(jobs.TOMBSTONES).document(merged_into)

    def write(tx):
        with external_write_fence(uid, firestore_client=client, transaction=tx):
            row = ref.get(transaction=tx, timeout=5).to_dict() or {}
            into = row.get('original_merged_into', merged_into)
            says = {'last_outcome': 'shared', 'original_merged_into': into}
            if into != merged_into:
                says['original_conflict'] = True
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


def forward(uid, source, target, ancestors):
    """Append a sealed merge step only to existing records whose chain reaches this source."""
    try:
        ids = list(dict.fromkeys(ancestors()))
        if not ids:
            return
        client = get_firestore_client()
        # Bound work for this source. Unrecorded steps confer no permission after job expiry.
        if len(ids) > 64:
            KEPT.labels('uncounted').inc(len(ids) - 64)
        refs = [jobs.originals_ref(client, uid, cid) for cid in ids[:64]]

        def write(tx):
            with external_write_fence(uid, firestore_client=client, transaction=tx):
                rows = list(client.get_all(refs, transaction=tx, timeout=5, retry=None))
                for snapshot in rows:
                    row = snapshot.to_dict() or {}
                    if row.get('original_owner') != uid or row.get('original_conflict'):
                        continue
                    steps = row.get('original_steps', {})
                    current = row.get('original_merged_into')
                    for _ in range(8):
                        if current == source:
                            if source not in steps:
                                tx.update(snapshot.reference, {'original_steps': {**steps, source: target}})
                            elif steps[source] != target:
                                tx.update(snapshot.reference, {'original_conflict': True})
                            break
                        if current not in steps:
                            break
                        current = steps[current]

        run_in_transaction(client, write)
    except Exception as error:
        KEPT.labels('uncounted').inc()
        logger.warning('event=merge_original_forward error_type=%s', type(error).__name__)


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
    elif paused():
        forward(uid, conversation_id, merged_into, ancestors)


def handle_originals(bucket, uid, cid, merged_into, keep_shared, owner_delete, source_of, real_gcs):
    """A paused merge records custody. The owner path separately checks each version."""
    from database import audio_purge

    if merged_into and keep_shared:
        leave(bucket, uid, cid, merged_into)
    else:
        audio_purge.delete_linked_originals(
            bucket, uid, cid, real_gcs=real_gcs, keep_shared=keep_shared, owner_delete=owner_delete, source_of=source_of
        )
