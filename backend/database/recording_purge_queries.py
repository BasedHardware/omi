"""Bounded reads for recording approval. All proof queries join the claim transaction."""

from google.cloud.firestore_v1 import FieldFilter

RECEIPTS = 'recording_purge_receipts'


def receipts(client, slot):
    query = client.collection_group(RECEIPTS).where(filter=FieldFilter('slot', '==', slot))
    return list(query.limit(2).stream(timeout=5, retry=None))


def pending(client, cursor, limit, tx):
    query = (
        client.collection_group('conversations')
        .where(filter=FieldFilter('v3_audio_purge_pending', '==', True))
        .order_by('__name__')
        .select(['v3_audio_purge_retry_after', 'finished_at', 'created_at'])
    )
    if cursor is not None:
        query = query.start_after(cursor)
    return list(query.limit(limit).stream(transaction=tx, timeout=10, retry=None))


def dependencies(client, tx, uid, rid):
    # Even a terminal merge or a reserved raw route needs a different proof. Never
    # infer exclusive ownership from a truncated result or a missing status field.
    owner = client.collection('users').document(uid)
    for collection, field, op in (
        (client.collection('conversation_finalization_jobs'), 'conversation_ids', 'array_contains'),
        (owner.collection('raw_live_routes'), 'conversation_id', '=='),
        (client.collection('batch_pipeline_prod_intakes'), 'conversation_id', '=='),
        (client.collection('batch_pipeline_dev_intakes'), 'conversation_id', '=='),
    ):
        query = collection.where(filter=FieldFilter(field, op, rid))
        if list(query.limit(1).stream(transaction=tx)):
            return True
    return False
