"""Merge custody and destination evidence for original uploads."""

import json
import logging
import time
from datetime import datetime, timezone
from itertools import chain

from google.cloud import firestore
from prometheus_client import Counter

from database import (
    archive_links,
    audio_purge,
    conversation_tombstones,
    recording_cuts,
    session_audio_purge_jobs as jobs,
)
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


def _record_source(uid, conversation_id, merged_into, has_upload):
    """Keep the first destination. Schedule a review if its owner already deleted it."""
    client = get_firestore_client()
    ref = jobs.originals_ref(client, uid, conversation_id)
    mark = client.collection('users').document(uid).collection(jobs.TOMBSTONES).document(merged_into)

    def write(tx):
        with external_write_fence(uid, firestore_client=client, transaction=tx):
            row = ref.get(transaction=tx, timeout=5).to_dict() or {}
            if row and row.get('original_owner') != uid:
                raise ValueError('original owner changed')
            source_ref = client.collection('users').document(uid).collection('conversations').document(conversation_id)
            current = source_ref.get(transaction=tx, field_paths=['claims'])
            into = row.get('original_merged_into', merged_into)
            # Keep the destination for a late arrival, without consuming a shared review turn.
            outcome = 'shared' if has_upload else 'lineage'
            says = {'last_outcome': outcome, 'original_merged_into': into}
            if current.exists:
                claims = conversation_tombstones.recording_claimants(current.to_dict() or {})
                says['original_claimants'] = sorted(set(row.get('original_claimants', ())) | set(claims))
            if into != merged_into:
                says['original_conflict'] = True
            gone = mark.get(transaction=tx, timeout=5)
            evidence = gone.to_dict() or {}
            if row.get('original_owed_at') or (
                not evidence.get('kept_by_merge')
                and (conversation_tombstones.ERASES_VOICE_SAMPLES in evidence or evidence.get('recording_purge'))
            ):
                says['original_owed_at'] = row.get('original_owed_at') or datetime.now(timezone.utc)
            if says.get('original_owed_at'):
                says.update(jobs.owed_fields(says['original_owed_at']))
                if not has_upload:
                    says['last_outcome'] = 'open'
            if row:
                stopped = dict.fromkeys(_CLOCKS, firestore.DELETE_FIELD)
                tx.update(ref, {**stopped, **says})
                return ('shared',) if says['last_outcome'] == 'shared' and row.get('last_outcome') != 'shared' else ()
            source = dict(
                originals=True, original_owner=uid, original_id=conversation_id, armed_at=datetime.now(timezone.utc)
            )
            tx.set(ref, {**source, **says}, merge=True)
            return ('opened', 'shared') if says['last_outcome'] == 'shared' else ('opened',)

    for wait in (*_WAITS, None):
        try:
            decisions = run_in_transaction(client, write)
            for decision in decisions:
                ORIGINAL_DECISIONS.labels(decision).inc()
            return
        except DestructiveOperationInProgress:
            if wait is None:
                raise
            time.sleep(wait)


def leave(bucket, uid, conversation_id, merged_into, *, donors=()):
    """Record the destination even before the first upload."""
    count, record = 1, 'unlisted'
    try:
        # An upload can name a donor alone. Its taker then carries the destination proof for that file.
        names = {conversation_id, *donors}
        count = sum(
            not names.isdisjoint(_named(blob.metadata or {}))
            for prefix in ('raw-sync', 'raw-mobile-batch')
            for blob in bucket.list_blobs(prefix=f'{prefix}/{uid}/', versions=True)
        )
        record = 'failed'
        _record_source(uid, conversation_id, merged_into, bool(count))
        record = 'written'
    except Exception as error:
        logger.warning(
            'event=merge_original_kept record=%s uid=%s conversation_id=%s error_type=%s',
            record,
            uid,
            conversation_id,
            type(error).__name__,
        )
        raise
    finally:
        KEPT.labels(record).inc(count)


def forward(uid, source, target, ancestors):
    """Append a sealed merge step only to existing records whose chain reaches this source."""
    try:
        ids = list(dict.fromkeys(ancestors()))
        if not ids:
            return
        client = get_firestore_client()
        # Bound each transaction, not the merge: a source can hold more than 64 earlier conversations.
        refs = [jobs.originals_ref(client, uid, cid) for cid in ids]
        # Preserve the count outside the first transaction's budget, even though we now continue.
        if len(refs) > 64:
            KEPT.labels('uncounted').inc(len(refs) - 64)

        def write(tx, refs):
            with external_write_fence(uid, firestore_client=client, transaction=tx):
                step = jobs.originals_ref(client, uid, source).get(transaction=tx, timeout=5).to_dict() or {}
                if step and step.get('original_owner') != uid:
                    raise ValueError('merge step ownership changed')
                rows = list(client.get_all(refs, transaction=tx, timeout=5, retry=None))
                for snapshot in rows:
                    row = snapshot.to_dict() or {}
                    # A conflict already keeps the originals. It must not stop every later merge.
                    if not row or row.get('original_conflict'):
                        continue
                    if row.get('original_owner') != uid:
                        raise ValueError('merge ancestor ownership changed')
                    steps = row.get('original_steps', {})
                    current = row.get('original_merged_into')
                    for _ in range(8):
                        if current == source:
                            if (
                                steps.get(source, target) != target
                                or step.get('original_conflict')
                                or step.get('original_merged_into', target) != target
                            ):
                                # Preserve the first sealed destination even if a conflicting writer arrives first.
                                first = steps.get(source, step.get('original_merged_into', target))
                                tx.update(
                                    snapshot.reference,
                                    {'original_conflict': True, 'original_steps': {**steps, source: first}},
                                )
                                KEPT.labels('uncounted').inc()
                                break
                            update = {'original_steps': {**steps, source: target}}
                            if 'original_claimants' in step:
                                history = row.get('original_step_claimants', {})
                                claims = sorted(set(history.get(source, ())) | set(step['original_claimants']))
                                update['original_step_claimants'] = {**history, source: claims}
                            tx.update(snapshot.reference, update)
                            break
                        if current not in steps:
                            break
                        current = steps[current]
                    else:
                        # The reader stops at the same depth and keeps the original, so the merge can go on.
                        KEPT.labels('uncounted').inc()

        for start in range(0, len(refs), 64):
            run_in_transaction(client, write, refs[start : start + 64])
    except Exception as error:
        KEPT.labels('uncounted').inc()
        logger.warning('event=merge_original_forward error_type=%s', type(error).__name__)
        raise


def owe(uid, sources):
    """Rearm each ancestor before removing the last list that names it."""
    try:
        ids = list(dict.fromkeys(sources()))
        if not ids:
            return
        client = get_firestore_client()

        def arm(tx, ref):
            with external_write_fence(uid, firestore_client=client, transaction=tx):
                row = ref.get(transaction=tx, timeout=5, retry=None).to_dict() or {}
                if row.get('original_merged_into'):
                    if row.get('original_owner') != uid:
                        raise ValueError('original owner changed')
                    fields = jobs.owed_fields(row.get('original_owed_at') or datetime.now(timezone.utc))
                    if row.get('last_outcome') == 'lineage':
                        # Look once for late uploads on dispatch. Empty records need no shared turn.
                        fields['last_outcome'] = 'open'
                    tx.update(ref, fields)

        for source in ids:
            ref = jobs.originals_ref(client, uid, source)
            run_in_transaction(client, arm, ref)
    except Exception:
        KEPT.labels('uncounted').inc()
        raise


def merged_by_hand(row: dict) -> dict[str, list[str]]:
    """What a merge made this row from. A voice sample names the conversation it was cut from."""
    merge = ((row.get('external_data') or {}).get('merge_metadata')) or {}
    return {
        **({'recordings': sorted(ids)} if (ids := recording_cuts.recording_ids(row)) else {}),
        'merge_sources': merge.get('source_conversation_ids') or [],
        'merge_ancestors': [*(merge.get('earlier_source_ids') or []), *(merge.get('joined_source_ids') or [])],
    }


def record_destination(uid, conversation_id, row, merged_into):
    def ancestors():
        named = merged_by_hand(row)
        return chain(named['merge_sources'], named['merge_ancestors'])

    if not merged_into:
        owe(uid, ancestors)
    else:
        forward(uid, conversation_id, merged_into, ancestors)


def check_cleanup(uid, cid, target, cleanup, source_of):
    """Validate the active cleanup and every other listing together under the gate."""
    client = get_firestore_client()
    user = client.collection('users').document(uid)

    def check(tx):
        mark = user.collection(jobs.TOMBSTONES).document(cid).get(transaction=tx).to_dict() or {}
        current = user.collection('conversations').document(cid).get(transaction=tx)
        row = current.to_dict() or {}
        if (
            cleanup
            and cleanup.target != target
            or row.get('sync_merged_into') not in (None, target, source_of)
            or mark.get('sync_merged_into') not in (None, target, source_of)
        ):
            raise conversation_tombstones.CleanupRefused('refused_destination')
        if audio_purge.recording_needed(
            client, uid, cid, mark, tx=tx, current=current, cleanup=cleanup, besides=source_of, into=target
        ):
            raise conversation_tombstones.CleanupRefused('refused_claims')

    run_in_transaction(client, check)
