"""Bounded indexed discovery. Mutations re-read each candidate under its queue fence."""

from google.cloud.firestore_v1.field_path import FieldPath


def candidates(store, backlog, clock_field, cutoff, after, limit, *, census=False):
    if clock_field not in ('enqueued_at', 'audio_staged_at', 'idle_clock_check_at', '__name__'):
        raise ValueError('bounded staging clock required')
    coll = store.client.collection(f'{store.namespace}_jobs')
    query = coll.where('state', '==', 'ready' if backlog else 'allowance_held')
    if backlog:
        query = query.where('priority', '==', 3)
    if clock_field == '__name__':
        # A field-ordered index omits legacy rows that lack both timestamps.
        query = query.order_by(FieldPath.document_id())
        if after is not None:
            query = query.start_after({FieldPath.document_id(): coll.document(after[1])})
        if census:
            fields = ['audio_staged_at', 'enqueued_at', 'capture_at', 'invalid_capture_at', 'idle_clock_check_at']
            return [(doc.id, doc.to_dict()) for doc in query.select(fields).limit(limit).stream()]
        return [(doc.id, doc.id) for doc in query.select([]).limit(limit).stream()]
    query = query.where(clock_field, '<=', cutoff).order_by(clock_field).order_by(FieldPath.document_id())
    if after is not None:
        query = query.start_after({clock_field: after[0], FieldPath.document_id(): coll.document(after[1])})
    return [(doc.id, doc.to_dict().get(clock_field)) for doc in query.select([clock_field]).limit(limit).stream()]


def owner_processing(store, owner_key):
    query = (
        store.client.collection(f'{store.namespace}_jobs')
        .where('owner_key', '==', owner_key)
        .where('priority', '==', 3)
        .where('state', 'in', ['ready', 'leased'])
    )
    return any(True for _ in query.select([]).limit(1).stream())


def rollback_page(store, limit):
    jobs = store.client.collection(f'{store.namespace}_jobs')
    return [
        doc.id for doc in jobs.where('priority', '==', 3).where('state', '==', 'ready').select([]).limit(limit).stream()
    ]


def legacy_stock(store, cutoff):
    jobs = store.client.collection(f'{store.namespace}_jobs')
    query = jobs.where('state', '==', 'allowance_held').where('capture_at', '<', cutoff)
    return int(query.count().get()[0][0].value)
