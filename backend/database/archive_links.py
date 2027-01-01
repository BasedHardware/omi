"""Owner-erased archive work. No transcript, title, client response or audio."""

import hashlib
import json
import time
from datetime import datetime, timezone

from google.cloud import firestore
from google.api_core.exceptions import AlreadyExists, NotFound
from google.api_core.retry import Retry

from config.policy import kill_switch
from database._client import get_firestore_client, run_in_transaction
from database.legal_holds import external_write_fence
from database.privacy_check_metrics import ORIGINAL_DECISIONS
from database.sync_content_documents import LEDGER_RETENTION_DAYS
from utils.sync.stage import collection_name, current_stage

FIRST_CREATION = datetime(2026, 12, 25, 18, 51, tzinfo=timezone.utc)
FINAL = 'final_conversation_ids'
UNCERTAIN = 'final_conversation_ids_uncertain'
INCOMPLETE = 'incomplete'
LEGACY = 'legacy'
_REGISTER_RETRY = Retry(initial=0.1, maximum=1, timeout=5)


def enabled():
    return kill_switch('SYNC_ARCHIVE_FOLLOWUP_ENABLED', log=False)


def collection(client):
    return client.collection(collection_name('sync_archive_links'))


def key(*parts):
    return hashlib.sha256(json.dumps(parts, separators=(',', ':')).encode()).hexdigest()


def pending(client, uid, content):
    return collection(client).document(key('upload', uid, content))


LINK_LIMIT = 2000
_CLOCKS = ('registered', 'since', 'ready_at', 'published_at')


def open_paths(uid, *, firestore_client=None, empty_only=False, tx=None):
    """The originals whose words are not all delivered yet, however long ago they were sent. None if that is not sure."""
    work = collection(firestore_client if firestore_client is not None else get_firestore_client())
    paths = set()
    # Finished receipts last as long as their file, so they must not use up the limit.
    query = (
        work.where(filter=firestore.FieldFilter('owner', '==', uid))
        .where(filter=firestore.FieldFilter('state', 'in', ['waiting', 'ready', 'unresolved']))
        .limit(1 if empty_only else LINK_LIMIT)
    )
    if empty_only:
        # An approval transaction needs only a negative proof. The first
        # unfinished upload blocks the whole recording, regardless of path.
        return None if list(query.stream(transaction=tx, timeout=2, retry=None)) else set()
    for index, snapshot in enumerate(query.stream(timeout=2, retry=None), 1):
        row = snapshot.to_dict()
        if index == LINK_LIMIT:
            ORIGINAL_DECISIONS.labels('lookup_limit').inc()
            return None
        if row['owner'] != uid:
            return None
        names = row['paths']
        if (
            not isinstance(names, list)
            or not names
            or not all(
                isinstance(n, str) and n.startswith((f'raw-mobile-batch/{uid}/', f'raw-sync/{uid}/')) for n in names
            )
        ):
            return None
        if 'generation' in row and (type(row['generation']) is not int or row['generation'] <= 0):
            return None
        if not all(isinstance(row.get(clock, 0), (int, float)) for clock in _CLOCKS):
            return None
        paths.update(names)
    return paths


def cleanup_enabled():
    return kill_switch('AUDIO_LINK_CLEANUP_ENABLED', log=False)


def register(uid, content, path, hint, *, firestore_client=None):
    if not enabled():
        return
    # Before create-only GCS upload, inside its owner fence. Even an interrupted
    # admission or an already completed content-cache hit now has a waiter.
    fields = {
        'owner': uid,
        'content': content,
        'registered': time.time(),
        'paths': firestore.ArrayUnion([path]),
        'due': time.time() + 60,
        'state': 'waiting',
    }
    if hint:
        fields['hint'] = hint
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = pending(client, uid, content)
    now = time.time()
    expiry = now + LEDGER_RETENTION_DAYS * 86400
    initial = {**fields, 'since': now, 'waiting_since': now, 'expiry': expiry, 'waiting_expiry': expiry}
    patch = {k: v for k, v in fields.items() if k != 'state'}
    patch['due'] = firestore.Minimum(fields['due'])
    if cleanup_enabled():

        def write(tx):
            with external_write_fence(uid, firestore_client=client, transaction=tx):
                if ref.get(transaction=tx, timeout=5).exists:
                    tx.update(ref, {**patch, 'wait_reason': firestore.DELETE_FIELD})
                else:
                    tx.create(ref, initial)

        return run_in_transaction(client, write)
    try:
        ref.create(initial, timeout=5, retry=_REGISTER_RETRY)
    except AlreadyExists:
        # Replays cannot discard a terminal result or reset the oldest age.
        try:
            ref.update(patch, timeout=5, retry=_REGISTER_RETRY)
        except NotFound:
            # Delivery retired it between create and update. A concurrent
            # re-creation can safely make this upload retry before GCS.
            ref.create(initial, timeout=5, retry=_REGISTER_RETRY)


WAIT_REASONS = (
    'answered_success',
    'deferred_open_record',
    'audio_coverage_unproven',
    'record_jobs_missing',
    'record_capture_conflict',
    'other',
)


def note_wait(uid, content, reason, archived_at, *, firestore_client=None):
    # Repairs, clock rejections, legacy fences, Go refusals and exceptions can leave the prior reason or "other".
    # A successful annotation can invalidate a worker snapshot, delaying delivery by one sweep.
    try:
        if not enabled():
            return
        client = firestore_client if firestore_client is not None else get_firestore_client()
        ref = pending(client, uid, content)
        snap = ref.get(field_paths=['state', 'wait_reason', 'registered'], timeout=0.4, retry=None)
        row = snap.to_dict() or {}
        if row.get('state') != 'waiting' or row.get('registered', 0) > archived_at:
            return
        if row.get('wait_reason', 'other') != reason:
            ref.update(
                {'wait_reason': reason},
                option=client.write_option(last_update_time=snap.update_time),
                timeout=0.4,
                retry=None,
            )
    except Exception:
        pass


def destinations(result):
    return sorted(set((result.get('new_memories') or []) + (result.get('updated_memories') or [])))


def suppressed(result):
    return bool(
        any(
            result.get(k)
            for k in ('deleted_output_segments', 'erased_segments', 'superseded_segments', 'privacy_deleted_segments')
        )
        or result.get('reason_code') in ('source_deleted', 'conversation_deleted')
    )


def evidence(result, *, partial=False):
    # Loading sync_ledger with storage would bind sync_jobs to Redis before the runtime is configured.
    from database.sync_ledger import is_valid_completed_sync_content_result

    if not partial and not is_valid_completed_sync_content_result(result):
        return 'unknown'
    if suppressed(result):
        return INCOMPLETE
    if destinations(result):
        return 'linked'
    if (
        not partial
        and not result.get('reason_code')
        and not result.get('speech_detected_no_text')
        and (
            result.get('outcome') == 'expected_silence'
            or (
                result.get('total_segments', 0) > 0
                and result.get('no_recoverable_speech_segments', 0) + result.get('silent_segments', 0)
                == result.get('archive_total_segments', result['total_segments'])
            )
        )
    ):
        return 'empty'
    return 'unknown'


def legacy(result, *, joined=False):
    # Member receipts replace total_segments with their original unit count.
    # A single original unit can still represent a joined multipart result.
    return bool(
        destinations(result)
        and (joined or result.get('total_segments', 0) > 1)
        and result.get('archive_evidence_version') != 1
    )


def cut_fields(intake):
    return {'archive_cut': bool(intake.get('wal_overlap_repair') or intake.get('archive_cut'))}


def ledger_cut(client, uid, content, ledger, transaction=None):
    if 'archive_cut' in ledger or ledger.get('dispatch_protocol') != 'batch_v1' or not ledger.get('job_id'):
        return cut_fields(ledger)
    # Older admissions kept the repair only on the server's intake.
    ref = client.collection(f'batch_pipeline_{current_stage()}_intakes').document(ledger['job_id'])
    intake = (
        ref.get(
            transaction=transaction,
            field_paths=[
                'owner_id',
                'content_id',
                'wal_overlap_repair',
                'archive_cut',
                'coalesce_target',
            ],
        ).to_dict()
        or {}
    )
    if intake.get('owner_id') != uid or intake.get('content_id') != content:
        return cut_fields({'archive_cut': True})
    return {**cut_fields(intake), "joined": bool(intake.get("coalesce_target"))}


def covered(tx, uid, content, ids):
    """A server coverage acknowledgement has no projection or ledger."""
    if not enabled() or not hasattr(tx, 'client'):
        return
    ref = pending(tx.client, uid, content)
    row = ref.get(transaction=tx.transaction).to_dict()
    if row:
        tx.transaction.update(
            ref,
            {
                **transition(row, 'ready'),
                'ids': sorted(set(row.get('ids', ())).union(ids)),
                'suppressed': True,
                'covered': True,
                'offset': 0,
                'due': time.time(),
            },
        )


def prepare(client, transaction, binding, ledger):
    if not enabled():
        return []
    members = (ledger.get('coalescing') or {}).get('members') or []
    contents = {binding.content_id, *(member['content_id'] for member in members)}
    rows = []
    cut = None
    for content in contents:
        ref = pending(client, binding.owner_id, content)
        row = ref.get(transaction=transaction).to_dict()
        if row:
            if cut is None:
                cut = ledger_cut(client, binding.owner_id, binding.content_id, ledger, transaction)
            rows.append((ref, bool(members), {**row, **cut}))
    return rows


def publish(transaction, rows, result, previous=None, *, partial=False, completed_at=None):
    for ref, joined, prior in rows:
        ids = destinations(result)
        proof = INCOMPLETE if prior.get('archive_cut') or suppressed(result) else evidence(result, partial=partial)
        fields: dict = {
            'due': time.time(),
            'state': 'ready',
            'published_at': time.time(),
            'partial': partial,
            'offset': 0,
            'empty': proof == 'empty',
        }
        if not partial and proof == 'unknown' and not ids:
            fields['state'] = 'waiting'
        fields.update(transition(prior, fields['state']))
        if completed_at is not None and not partial:
            fields['expiry'] = fields[fields['state'] + '_expiry'] = completed_at + LEDGER_RETENTION_DAYS * 86400
        if proof == INCOMPLETE:
            fields['suppressed'] = True
            ids = sorted(set(ids + destinations(previous or {})))
        if ids:
            fields['ids'] = sorted(set(prior.get('ids', []) + ids))
        if joined or partial or len(ids) > 1:
            fields['uncertain'] = True
        transaction.update(ref, fields)


def final_ids(metadata):
    ids = json.loads(metadata.get(FINAL, '[]'))
    if not isinstance(ids, list) or not all(isinstance(cid, str) and cid and '/' not in cid for cid in ids):
        raise ValueError('invalid archive linkage')
    return set(ids)


def transition(row, state):
    if row['state'] == state:
        return {}
    change = {'state': state, row['state'] + '_since': firestore.DELETE_FIELD, state + '_since': row['since']}
    if state == 'ready' and 'ready_at' not in row:
        change['ready_at'] = time.time()
    if row.get('expiry'):
        change[row['state'] + '_expiry'] = firestore.DELETE_FIELD
        change[state + '_expiry'] = row['expiry']
    return change


def manual_target(client, uid, cid, tx, *, sure=False, **limits):
    # Same indexed lookup as conversation_merge_jobs.merged_away. Bound the
    # negative proof too: never select a convenient target from a truncated set.
    # ``sure``: raise then, so that None means that no such merge is known.
    query = (
        client.collection('conversation_finalization_jobs')
        .where(filter=firestore.FieldFilter('conversation_ids', 'array_contains', cid))
        .select(['uid', 'kind', 'phase', 'status', 'merge_target_id'])
        .limit(11)
    )
    rows = [item.to_dict() for item in query.stream(transaction=tx, **{'timeout': 5, **limits})]
    targets = {
        job.get('merge_target_id')
        for job in rows
        if job.get('uid') == uid
        and job.get('kind') == 'conversation_merge'
        and job.get('phase') != 'rolled_back'
        and (job.get('status') == 'completed' or job.get('phase') == 'source_cleanup')
    }
    if sure and any(
        job.get('uid') == uid
        and job.get('kind') == 'conversation_merge'
        and (job.get('phase') in ('rolled_back', 'held') or job.get('status') == 'queued')
        for job in rows
    ):
        raise UnresolvedRedirect('unsettled manual merge')
    if len(rows) <= 10 and len(targets) == 1:
        return targets.pop()
    if sure and (len(rows) > 10 or targets):
        raise UnresolvedRedirect('unresolved manual merge')
    return None


class UnresolvedRedirect(ValueError):
    pass


def resolve(client, uid, cid, tx=None, edges=None, *, charge=None, manual=True, **limits):
    """Resolve a server redirect or proven manual cleanup. Absence proves nothing. ``limits``: of each read."""
    owner = client.collection('users').document(uid)
    seen = set()
    while isinstance(cid, str) and cid and '/' not in cid and cid not in seen and len(seen) < 32:
        if charge:
            charge(2)
        seen.add(cid)
        snapshot = (
            owner.collection('conversations')
            .document(cid)
            .get(field_paths=['discarded', 'deleted', 'sync_merged_into'], transaction=tx, **limits)
        )
        row = snapshot.to_dict() or {}
        deleted = owner.collection('deleted_conversations').document(cid).get(transaction=tx, **limits).exists
        target = (row or {}).get('sync_merged_into')
        if deleted and not target:
            return cid, 'deleted'
        if manual and not snapshot.exists and not deleted:
            if charge:
                charge(11)
            target = manual_target(client, uid, cid, tx, **limits) or (edges or {}).get(cid)
        if not target:
            return cid, 'live' if snapshot.exists and not row.get('deleted') else 'unknown'
        if edges is not None:
            edges[cid] = target
        cid = target
    raise UnresolvedRedirect('unresolved archive redirect')
