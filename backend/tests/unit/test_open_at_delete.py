"""Recording metadata on the first deletion of an open conversation."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from database import conversation_tombstones as deletes, legal_holds
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument

START = datetime(2026, 1, 1, tzinfo=timezone.utc)
END = START + timedelta(seconds=10)
LATER = timedelta(seconds=2)
CARD = ('users', 'u', 'conversations', 'c')
REC = (*CARD[:-1], 'r')
MARK = ('users', 'u', deletes.COLLECTION, 'c')
FIELD = 'open_at_delete'
CLAIM = {'conversation_id': 'c', 'start': START, 'end': END}


@pytest.fixture
def store(monkeypatch):
    class RecordingStore(StrictFirestore):
        reads: list[tuple[str, ...]]

    db = RecordingStore(
        {
            CARD: {
                'status': 'in_progress',
                'v3_derived': True,
                'v3_recording_ids': ['r'],
                'started_at': START,
                'finished_at': END,
            },
            REC: {'recording': True, 'record_lane_owner': 'batch_live_v1', 'claims': [CLAIM]},
        }
    )
    db.reads = []
    get = StrictFirestoreDocument.get

    def count(ref, *args, **kwargs):
        db.reads.append(ref.path)
        snapshot = get(ref, *args, **kwargs)
        setattr(snapshot, 'update_time', None)
        return snapshot

    monkeypatch.setattr(StrictFirestoreDocument, 'get', count)
    monkeypatch.setattr(deletes, 'db', db)
    monkeypatch.setattr(legal_holds, 'assert_account_deletion_permitted', lambda *a, **kw: None)
    monkeypatch.setattr('database.from_segments_chunks.purge_chunks', lambda *a, **kw: None)
    monkeypatch.setattr('database.batch_pipeline_purge.purge_batch_owner', lambda *a, **kw: None)
    return db


def delete(db, path):
    if path == 'accept':
        return deletes.accept_deletion('u', 'c', firestore_client=db)
    return deletes.record_deletion('u', 'c', expected_exists=True)


@pytest.mark.parametrize('path', ['accept', 'record'])
def test_document_counts(store, path):
    result = delete(store, path)
    (tx,) = store.transactions
    counts = len(store.reads), len(tx.creates) + len(tx.updates) + len(tx.sets)
    assert counts == ((4, 4) if path == 'accept' else (4, 3))  # Both hide the row.
    assert result == (None if path == 'accept' else frozenset({'c'}))
    first = deepcopy(store.rows[MARK])
    assert first[FIELD] == [{'recording_id': 'r', 'end': END, 'reason': None}]
    if path == 'accept':
        # StrictFirestore stores the transform. Firestore returns the resulting array on retry.
        blocked = store.rows[REC]['send_blocked_spans']
        assert blocked.values == [CLAIM]
        store.rows[REC]['send_blocked_spans'] = blocked.values
    store.rows[REC]['record_lane_owner'] = 'file'
    delete(store, path)
    assert store.rows[MARK] == first


@pytest.mark.parametrize('path', ['accept', 'record'])
@pytest.mark.parametrize(
    'patch', [{'status': 'completed'}, {'external_data': {'merge_metadata': {'source_conversation_ids': ['a']}}}]
)
def test_ineligible(store, path, patch):
    store.rows[CARD].update(patch)
    delete(store, path)
    assert FIELD not in store.rows[MARK]


def test_each_recording_is_independent(store):
    rows = {
        'file': {'record_lane_owner': 'upload'},
        'later': {'claims': [CLAIM, {**CLAIM, 'conversation_id': 'next', 'end': END + timedelta(seconds=2)}]},
        'null': {'claims': [{**CLAIM, 'end': None}]},
        'missing': {'claims': [CLAIM, {'conversation_id': 'next'}]},
        'odd': {
            'record_lane_owner': None,
            'capture_evidence': {'origin': 'live'},
            'claims': [{**CLAIM, 'start': None}],
        },
        'pieces': {'claims': [CLAIM, {**CLAIM, 'end': END + LATER}, {**CLAIM, 'end': END - LATER}]},
        'unclaimed': {'claims': []},
        'earlier': {'claims': [{**CLAIM, 'conversation_id': 'before', 'end': START + LATER}, CLAIM]},
        'same_end': {'claims': [CLAIM, {**CLAIM, 'conversation_id': 'next', 'start': END - LATER}]},
        'origin': {'record_lane_owner': None, 'capture_evidence': {'origin': 'live'}},
        'target': {'record_lane_owner': None, 'sync_live_target': True},
        'live_lane': {'record_lane_owner': 'batch_sync_v1', 'sync_live_target': True},
        'no_lane': {'record_lane_owner': None, 'sync_live_target': False},
    }
    for rid, patch in rows.items():
        store.rows[(*REC[:-1], rid)] = {**store.rows[REC], **patch}
    store.rows[CARD]['v3_recording_ids'] += [*rows, 'absent']
    delete(store, 'accept')
    assert {i['recording_id']: (i['end'], i['reason']) for i in store.rows[MARK][FIELD]} == {
        'r': (END, None),
        'file': (END, 'file'),
        'later': (END, 'other_conversation'),
        'null': (None, 'unreadable'),
        'missing': (END, 'unreadable'),
        'odd': (END, 'unreadable'),
        'pieces': (END + LATER, None),
        'unclaimed': (END, None),
        'earlier': (END, None),
        'same_end': (END, 'other_conversation'),
        'origin': (END, None),
        'target': (END, None),
        'live_lane': (END, None),
        'no_lane': (END, 'file'),
        'absent': (None, 'unreadable'),
    }


def test_bounded(store):
    store.rows[CARD]['v3_recording_ids'] = [str(i) for i in range(20)]
    delete(store, 'accept')
    assert len(store.rows[MARK][FIELD]) == 16


def test_failure_keeps_original_delete(store, monkeypatch):
    def fail(*args):
        raise ValueError

    monkeypatch.setattr(deletes, '_recording_at_delete', fail)
    delete(store, 'record')
    marker = store.rows[MARK]
    assert marker == {
        **deletes.deletion_metadata('c', store.rows[CARD], marker['deleted_at']),
        'erases_voice_samples': False,
        'delete_scope': 'not_by_person',
        'review_history_excluded': True,
        'client_session_id': None,
        'recording_claimants': [],
    }
    assert store.rows[REC]['deleted_spans'] == [CLAIM]


def test_retry_recomputes_from_committed_attempt(store, monkeypatch):
    original = deepcopy(store.rows)
    run = deletes._in_transaction  # pyright: ignore[reportPrivateUsage]

    def retry(client, body):
        run(client, body)
        assert client.rows[MARK][FIELD][0]['reason'] is None
        client.rows = original
        client.rows[REC]['record_lane_owner'] = 'upload'
        return run(client, body)

    monkeypatch.setattr(deletes, '_in_transaction', retry)
    delete(store, 'record')
    assert store.rows[MARK][FIELD] == [{'recording_id': 'r', 'end': END, 'reason': 'file'}]


def test_hold_preserves_claims(store):
    store.rows[(legal_holds.LEGAL_HOLDS_COLLECTION, 'u')] = {
        'active': True,
        'issuer': next(iter(legal_holds._AUTHORIZED_ISSUERS)),  # pyright: ignore[reportPrivateUsage]
        'schema_version': legal_holds.LEGAL_HOLD_SCHEMA_VERSION,
    }
    delete(store, 'record')
    assert store.rows[REC]['claims'] == [CLAIM]
    assert store.rows[MARK][FIELD][0]['end'] == END


def test_without_recordings(store, monkeypatch):
    run = deletes._in_transaction  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(
        deletes,
        '_commit_delete',
        lambda client, body, **kw: run(client, lambda tx: body(tx, False)),
    )
    delete(store, 'accept')
    assert store.rows[MARK][FIELD] == []
    assert REC not in store.reads
