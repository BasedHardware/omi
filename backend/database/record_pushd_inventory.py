"""Bounded reads and stale-marker reconciliation for pushd rollback."""

import time

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from database.record_producer_marker import PUSHD_TOKENS_HELD, holds_pushd_token

PATH_LIMIT = 50


def marked_conversations(client):
    return client.collection_group('conversations').where(filter=FieldFilter(PUSHD_TOKENS_HELD, '==', True))


def inventory_count(client, *, timeout=10):
    rows = marked_conversations(client).count(alias='held').get(timeout=timeout, retry=None)
    count = rows[0][0].value
    # The Python SDK decodes an integer zero through its double-value fallback.
    if type(count) is float and count == 0.0:
        return 0
    if type(count) is not int or count < 0:
        raise ValueError('invalid producer token count')
    return count


def marked_paths(client, *, timeout=10):
    query = marked_conversations(client).select([]).limit(PATH_LIMIT)
    return [snapshot.reference.path for snapshot in query.stream(timeout=timeout, retry=None)]


def reconcile_stale_marker(client, path, *, timeout=3):
    ref = client.document(path)

    @firestore.transactional
    def commit(tx):
        fields = ref.get(transaction=tx, timeout=timeout, retry=None).to_dict() or {}
        sessions = fields.get('record_upload_sessions')
        if (
            fields.get(PUSHD_TOKENS_HELD) is True
            and (sessions is None or isinstance(sessions, dict))
            and not holds_pushd_token(sessions)
        ):
            tx.update(ref, {PUSHD_TOKENS_HELD: firestore.DELETE_FIELD})

    commit(client.transaction(max_attempts=1))


def count_receipt(client, *, clock=time.time, timeout=10):
    # Stamp before the read. A slow query must not make older evidence fresh.
    captured_at = clock()
    return {'captured_at': captured_at, 'count': inventory_count(client, timeout=timeout)}
