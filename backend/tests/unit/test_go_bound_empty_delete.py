"""Empty-row cleanup keeps a live row while Go transcribes an upload bound to it (sync_batch_session_id)."""

import copy
import logging
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from database import conversation_tombstones, go_conversation_purge, recording_sessions, server_batch_audio
from database import conversation_batch_purge_jobs as purge_jobs
from database import conversations as conversations_db
from models.conversation_enums import ConversationStatus
from routers.listen import conversations as listen
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_recording_sessions import _FakeFirestore
from utils.conversations import finalizer, lifecycle, live_continuation, typesense_index

BINDING = go_conversation_purge.GO_SESSION_BINDING
BOUND = {BINDING: 'bss_upload'}
# Go clears the binding with a null when every piece was silent or failed (batchconv DiscardEmpty).
SILENT = {BINDING: None}
SPEECH = {
    **BOUND,
    'has_content': True,
    'transcript_segments': [{'text': 'recovered words'}],
    'sync_content_revision': 1,
}
ROW = ('users', 'u', 'conversations', 'c')
SESSION = ('users', 'u', 'recording_sessions', 's')
ORDINARY = {'id': 'c', 'status': 'in_progress', 'transcript_segments': [], 'has_content': False}
CLOSED_BATCH = {
    **ORDINARY,
    'record_lane_owner': 'batch_live_v1',
    'server_batch_only': True,
    'server_batch_audio_closed': True,
    'server_batch_audio_received': False,
}


@pytest.fixture(autouse=True)
def side_effects(monkeypatch):
    monkeypatch.setattr(recording_sessions, 'invalidate_people_stats_cache', lambda *a: None)
    monkeypatch.setattr(conversations_db, 'delete_conversation_photos', lambda *a: None)
    monkeypatch.setattr(typesense_index, 'delete_conversation_index_doc', lambda *a: None)


@pytest.fixture
def db(monkeypatch):
    store = _FakeFirestore(
        {
            SESSION: {
                'uid': 'u',
                'conversation_id': 'c',
                'recording_session_id': 's',
                'lifecycle_phase': 'in_progress',
                'lifecycle_sequence': 0,
            }
        }
    )
    monkeypatch.setattr(recording_sessions.firestore, 'transactional', lambda fn: fn)
    monkeypatch.setattr(recording_sessions, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(recording_sessions, 'stop_quiet_check_for_conversation', lambda *a, **kw: None)
    return store


def clean(db, **kwargs):
    return recording_sessions.tombstone_and_delete_empty_conversation('u', 'c', 's', firestore_client=db, **kwargs)


@pytest.mark.parametrize(
    'shape,options', [(ORDINARY, {}), (CLOSED_BATCH, {'allow_empty_server_batch': True})], ids=['ordinary', 'batch']
)
def test_a_bound_empty_row_survives_until_go_lets_go(db, shape, options):
    db.documents[ROW] = {**shape, **BOUND}
    before = copy.deepcopy(db.documents)
    assert clean(db, **options) is False
    assert db.documents == before  # Neither the row nor its session was touched.

    db.documents[ROW].update(SILENT)
    assert clean(db, **options) is True
    assert ROW not in db.documents
    assert db.documents[SESSION]['lifecycle_phase'] == 'discarded'


@pytest.mark.parametrize('shape,options', [(ORDINARY, {}), (CLOSED_BATCH, {'allow_empty_server_batch': True})])
def test_a_never_bound_empty_row_is_still_deleted(db, shape, options):
    db.documents[ROW] = dict(shape)
    assert clean(db, **options) is True
    assert ROW not in db.documents


def test_a_binding_that_lands_mid_delete_wins_the_retried_transaction(db, monkeypatch):
    db.documents[ROW] = dict(ORDINARY)
    attempts = []

    def contended(body):
        def run(transaction, *args, **kwargs):
            before = copy.deepcopy(db.documents)
            attempts.append(body(transaction, *args, **kwargs))
            # Go's bind commits first, so Firestore aborts this attempt and runs the body again.
            db.documents.clear()
            db.documents.update(before)
            db.documents[ROW].update(BOUND)
            attempts.append(body(transaction, *args, **kwargs))
            return attempts[-1]

        return run

    monkeypatch.setattr(recording_sessions.firestore, 'transactional', contended)
    assert clean(db) is False
    assert attempts == [True, False]
    assert db.documents[ROW] == {**ORDINARY, **BOUND}
    assert db.documents[SESSION]['lifecycle_phase'] == 'in_progress'


def controller_for(db, monkeypatch):
    """The real listen controller over the fake store; only the encrypted read is replaced."""

    async def call(fn, *args, **kwargs):
        if fn is listen.conversations_db.get_conversation:
            return copy.deepcopy(db.documents.get(('users', args[0], 'conversations', args[1])))
        return fn(*args, **kwargs)

    host = SimpleNamespace(
        persistence=SimpleNamespace(call=call),
        request=SimpleNamespace(uid='u', source='omi'),
        recording_session_ids_by_conversation={'c': 's'},
        state=SimpleNamespace(current_conversation_id=None, active=False),
    )
    controller = listen.LiveConversationController(host)
    controller.schedule_finalization = AsyncMock(return_value=True)
    return controller


@pytest.mark.asyncio
@pytest.mark.parametrize('outcome', ['speech', 'silence'])
async def test_listen_keeps_a_bound_row_for_the_next_stale_recovery(db, monkeypatch, caplog, outcome):
    db.documents[ROW] = {**ORDINARY, **BOUND}
    controller = controller_for(db, monkeypatch)
    with caplog.at_level(logging.INFO):
        assert await controller.process_conversation('c') is False
    assert 'outcome=empty_delete_refused' in caplog.text
    controller.schedule_finalization.assert_not_awaited()
    assert db.documents[ROW]['status'] == 'in_progress'  # What the stale-recovery page selects.

    db.documents[ROW].update(SPEECH if outcome == 'speech' else SILENT)
    assert await controller.process_conversation('c') is True
    if outcome == 'speech':
        controller.schedule_finalization.assert_awaited_once_with('c')
        assert ROW in db.documents
    else:
        controller.schedule_finalization.assert_not_awaited()
        assert ROW not in db.documents


@pytest.mark.asyncio
async def test_a_failed_rotation_keeps_its_bound_successor_for_stale_recovery(db, monkeypatch, caplog):
    db.documents[ROW] = {**CLOSED_BATCH, **BOUND}
    monkeypatch.setattr(server_batch_audio, 'get_firestore_client', lambda: db)
    monkeypatch.setattr(listen.redis_db, 'set_in_progress_conversation_id', lambda *a: None)
    controller = controller_for(db, monkeypatch)
    await controller._clear_failed_successor('previous', {'c': 's'}, RuntimeError('create failed'))
    assert 'outcome=successor_kept' in caplog.text
    assert db.documents[ROW]['status'] == 'in_progress'


def test_a_reconnect_moves_on_and_keeps_the_bound_retired_row(db, monkeypatch):
    db.documents[ROW] = {**ORDINARY, **BOUND}
    adopted = {'conversation_id': 'next', 'recording_session_id': 'next-session'}
    monkeypatch.setattr(
        live_continuation.listen_continuations,
        'resolve_live_continuation',
        lambda *a, **kw: (adopted, {'conversation_id': 'c', 'recording_session_id': 's'}),
    )
    resolved = live_continuation.resolve_live_continuation(
        'u', 'origin', source='omi', device_id=None, now=datetime.now(timezone.utc), timeout=120, proposed=adopted
    )
    assert resolved == adopted
    assert db.documents[ROW]['status'] == 'in_progress'


@pytest.fixture
def finalize(db, monkeypatch):
    db.documents[ROW] = {**CLOSED_BATCH, 'status': 'processing', 'external_data': {'recording_session_id': 's'}}
    model = SimpleNamespace(status=ConversationStatus.processing, transcript_segments=[])
    monkeypatch.setattr(
        finalizer,
        '_load_admitted_conversation',
        AsyncMock(side_effect=lambda *a: (None, copy.deepcopy(db.documents[ROW]), model)),
    )
    bound = go_conversation_purge.go_bound
    # The strict store models the field mask that this read uses.
    monkeypatch.setattr(
        finalizer, 'go_bound', lambda uid, cid: bound(uid, cid, firestore_client=StrictFirestore(db.documents))
    )
    retryable = Mock(return_value=True)
    monkeypatch.setattr(finalizer.finalization_jobs_db, 'mark_finalization_retryable', retryable)

    async def run():
        return await finalizer.finalize_persisted_conversation(
            'u', 'c', finalization_job_id='job', dispatch_generation=2, lease_epoch=3
        )

    return run, retryable


@pytest.mark.asyncio
async def test_the_finalizer_waits_for_go_without_spending_an_attempt(db, finalize):
    run, retryable = finalize
    db.documents[ROW].update(BOUND)
    assert await run() is finalizer.ConversationFinalizationDisposition.deferred
    retryable.assert_called_once_with(
        'job', 2, 3, finalizer.finalization_jobs_db.LIVE_ARCHIVE_UNCOMMITTED, count_attempt=False
    )
    assert ROW in db.documents

    retryable.return_value = False  # Another worker took the lease.
    assert await run() is finalizer.ConversationFinalizationDisposition.fenced

    db.documents[ROW].update(SILENT)
    assert await run() is finalizer.ConversationFinalizationDisposition.fenced
    assert ROW not in db.documents


@pytest.mark.asyncio
async def test_the_finalizer_still_fails_an_unexplained_refusal(db, finalize, monkeypatch):
    run, retryable = finalize
    monkeypatch.setattr(lifecycle, 'delete_empty_recording_conversation', Mock(return_value=False))
    with pytest.raises(RuntimeError, match='empty cleanup fenced'):
        await run()
    retryable.assert_not_called()


def test_a_person_still_deletes_a_bound_row_and_go_is_told(monkeypatch):
    store = StrictFirestore({ROW: {**ORDINARY, **BOUND}})
    monkeypatch.setattr('database.legal_holds.assert_account_deletion_permitted', lambda uid: None)
    assert clean(store) is False

    conversation_tombstones.accept_deletion('u', 'c', firestore_client=store, deleted_by_person=True)
    assert store.rows[ROW]['deleted'] is True
    assert ('users', 'u', 'deleted_conversations', 'c') in store.rows
    ref = store.collection('users').document('u').collection('conversations').document('c')
    go_conversation_purge.delete_document(store, ref, 'u', 'c')
    assert ROW not in store.rows
    notices = [row for path, row in store.rows.items() if path[0] == purge_jobs.COLLECTION and 'go_owner' in row]
    assert [(n['go_owner'], n['conversation_id']) for n in notices] == [('u', 'c')]
    assert notices[0]['deleted_by_person'] is True and 'go_notice_due_at' in notices[0]
