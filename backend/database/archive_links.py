"""Owner-erased archive work. No transcript, title, client response or audio."""

import hashlib
import json
import time

from google.cloud import firestore
from google.api_core.exceptions import AlreadyExists

from database._client import db
from database.sync_content_documents import LEDGER_RETENTION_DAYS
from utils.sync.stage import collection_name

FINAL = 'final_conversation_ids'
UNCERTAIN = 'final_conversation_ids_uncertain'


def collection(client):
    return client.collection(collection_name('sync_archive_links'))


def key(*parts):
    return hashlib.sha256(json.dumps(parts, separators=(',', ':')).encode()).hexdigest()


def pending(client, uid, content):
    return collection(client).document(key('upload', uid, content))


def register(uid, content, path, hint):
    # Before create-only GCS upload, inside its owner fence. Even an interrupted
    # admission or an already completed content-cache hit now has a waiter.
    fields = {
        'owner': uid,
        'content': content,
        'paths': firestore.ArrayUnion([path]),
        'due': time.time() + 60,
        'state': 'waiting',
    }
    if hint:
        fields['hint'] = hint
    ref = pending(db, uid, content)
    try:
        ref.create({**fields, 'since': time.time(), 'waiting_since': time.time()})
    except AlreadyExists:
        # Replays cannot discard a terminal result or reset the oldest age.
        @firestore.transactional
        def append(tx):
            prior = ref.get(transaction=tx).to_dict()
            if not prior:
                tx.create(ref, {**fields, 'since': time.time(), 'waiting_since': time.time()})
            else:
                tx.update(ref, {k: v for k, v in fields.items() if k != 'state'})

        append(db.transaction())


def destinations(result):
    return sorted(set((result.get('new_memories') or []) + (result.get('updated_memories') or [])))


def suppressed(result):
    return bool(
        result.get('deleted_output_segments') or result.get('reason_code') in ('source_deleted', 'conversation_deleted')
    )


def prepare(client, transaction, binding, ledger):
    members = (ledger.get('coalescing') or {}).get('members') or []
    contents = {binding.content_id, *(member['content_id'] for member in members)}
    rows = []
    for content in contents:
        ref = pending(client, binding.owner_id, content)
        row = ref.get(transaction=transaction).to_dict()
        if row:
            rows.append((ref, bool(members), row))
    return rows


def publish(transaction, rows, result, previous=None, *, partial=False, completed_at=None):
    for ref, joined, prior in rows:
        ids = destinations(result)
        fields = {'due': time.time(), 'state': 'ready', 'partial': partial, 'offset': 0}
        fields.update(transition(prior, 'ready'))
        if completed_at is not None and not partial and not prior.get('expiry'):
            fields['expiry'] = fields['ready_expiry'] = completed_at + LEDGER_RETENTION_DAYS * 86400
        if suppressed(result):
            fields['suppressed'] = True
            ids = sorted(set(ids + destinations(previous or {})))
        if ids:
            fields['ids'] = sorted(set(prior.get('ids', []) + ids))
        if joined or len(ids) > 1:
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
    if row.get('expiry'):
        change[row['state'] + '_expiry'] = firestore.DELETE_FIELD
        change[state + '_expiry'] = row['expiry']
    return change


def manual_target(client, uid, cid, tx):
    # Same indexed lookup as conversation_merge_jobs.merged_away. Bound the
    # negative proof too: never select a convenient target from a truncated set.
    query = (
        client.collection('conversation_finalization_jobs')
        .where(filter=firestore.FieldFilter('conversation_ids', 'array_contains', cid))
        .select(['uid', 'kind', 'phase', 'status', 'merge_target_id'])
        .limit(11)
    )
    rows = [item.to_dict() for item in query.stream(transaction=tx, timeout=5)]
    targets = {
        job.get('merge_target_id')
        for job in rows
        if job.get('uid') == uid
        and job.get('kind') == 'conversation_merge'
        and job.get('phase') != 'rolled_back'
        and (job.get('status') == 'completed' or job.get('phase') == 'source_cleanup')
    }
    return targets.pop() if len(rows) <= 10 and len(targets) == 1 else None


def resolve(client, uid, cid, tx=None, edges=None):
    """Resolve a server redirect or proven manual cleanup. Absence proves nothing."""
    owner = client.collection('users').document(uid)
    seen = set()
    while isinstance(cid, str) and cid and '/' not in cid and cid not in seen and len(seen) < 32:
        seen.add(cid)
        snapshot = (
            owner.collection('conversations')
            .document(cid)
            .get(field_paths=['discarded', 'deleted', 'sync_merged_into'], transaction=tx)
        )
        row = snapshot.to_dict() or {}
        deleted = owner.collection('deleted_conversations').document(cid).get(transaction=tx).exists
        target = (row or {}).get('sync_merged_into')
        if deleted and not target:
            return cid, 'deleted'
        if not snapshot.exists and not deleted:
            target = manual_target(client, uid, cid, tx) or (edges or {}).get(cid)
        if not target:
            return cid, 'live' if snapshot.exists and not row.get('deleted') else 'unknown'
        if edges is not None:
            edges[cid] = target
        cid = target
    raise ValueError('unresolved archive redirect')


def missed(client, uid, blob, ids, *, uncertain=False):
    # One row per physical generation, even across several deletes/retries.
    ref = collection(client).document(key('missed', uid, blob.name, str(blob.generation)))
    fields = {
        'owner': uid,
        'path': blob.name,
        'generation': int(blob.generation),
        'state': 'missed',
    }
    if ids:
        fields['deleted'] = firestore.ArrayUnion(sorted(ids))
    if uncertain:
        fields['uncertain'] = True
    now = time.time()
    try:
        ref.create({**fields, 'since': now, 'missed_since': now, 'due': now + 86400})
    except AlreadyExists:
        ref.update(fields)


def observe_delete(uid, blob, cid, cache, merged_into):
    ids = final_ids(blob.metadata or {})
    for item in ids - cache.keys():
        cache[item] = resolve(db, uid, item)[0]
    if cid in ids or any(cache[item] == cid for item in ids):
        if not merged_into:
            missed(db, uid, blob, [cid], uncertain=(blob.metadata or {}).get(UNCERTAIN) == 'true')
            return
        # Audio cleanup precedes the source document removal. Do not interpret
        # it as a user deletion. Re-read the committed job after removal.
        ref = collection(db).document(key('merge', uid, blob.name, str(blob.generation), cid))
        now = time.time()
        try:
            ref.create(
                {
                    'state': 'ready',
                    'since': now,
                    'ready_since': now,
                    'due': now + 60,
                    'owner': uid,
                    'paths': [blob.name],
                    'generation': int(blob.generation),
                    'ids': sorted(ids | {cid}),
                    'merge_source': cid,
                }
            )
        except AlreadyExists:
            pass
