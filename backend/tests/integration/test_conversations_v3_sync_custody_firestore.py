"""Emulator tests for Firestore revisions and rollback across V3 and sync writers."""

import hashlib
import json
import os
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from unittest.mock import AsyncMock

from fastapi import FastAPI
from google.api_core.exceptions import Aborted, InvalidArgument
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1.types import BeginTransactionRequest
import httpx
import pytest

from database import conversations as db
from database import conversations_v3 as v3, conversations_v3_leases as leases
from database import conversations_v3_fence as fence, conversations_v3_processing as writers
from database._client import in_transaction_body
from database.conversations_v3_fence import PersistenceDecline, ProcessingPersistenceFenced
from database.conversations_v3_sync_repair import repair
from models.finalization_owner import ENGINE_FIELD, EPOCH_FIELD
from routers import conversations_v3_tasks as route
from utils.conversations import process_conversation
from utils.conversations.v3 import Conflict, created, metrics, service
from utils.other import object_lake
from utils.sync.assignment import assign_in_transaction
from tests.unit.fixtures.card_cut import cut_card


@pytest.fixture
def owner():
    if not os.environ.get('FIRESTORE_EMULATOR_HOST'):
        pytest.skip('requires the Firestore emulator')
    client = firestore.Client(project='demo-v3-sync-custody', credentials=AnonymousCredentials())
    user = client.collection('users').document('custody-test-' + uuid4().hex)
    try:
        yield client, user, user.collection('conversations')
    finally:
        client.recursive_delete(user)
        client.close()


def source(cid, start, text):
    return {
        'id': cid,
        'recording': True,
        'source': 'omi',
        'status': 'completed',
        'data_protection_level': 'standard',
        'started_at': start,
        'finished_at': start + timedelta(seconds=20),
        'sync_content_revision': 1,
        'transcript_segments': [{'id': cid, 'start': 0, 'end': 20, 'text': text}],
    }


def seed(owner):
    _, _, coll = owner
    begin = datetime(2026, 11, 20, tzinfo=timezone.utc)
    early = source('early', begin, 'The first synthetic speaker described a distinct topic.')
    late = source('late', begin + timedelta(seconds=180), 'The other synthetic speaker discussed navigation.')
    card = {
        'id': 'card',
        'v3_derived': True,
        'status': 'completed',
        'started_at': late['started_at'],
        'finished_at': late['finished_at'],
        'structured': {'title': 'Original edited title'},
        'v3_recording_ids': ['late'],
        'transcript_segments': late['transcript_segments'],
    }
    late['claims'] = [{'conversation_id': 'card', 'start': late['started_at'], 'end': late['finished_at']}]
    for row in (early, late, card):
        coll.document(row['id']).set(row)
    return begin, late['claims']


def test_stale_reconcile_cannot_put_claims_back_after_sync_redirect(owner):
    client, user, coll = owner
    begin, claims = seed(owner)
    token = leases.acquire(user.id, 'builder', firestore_client=client)
    stale = v3.recording_input(user.id, coll.document('late').get())
    stale_card = coll.document('card').get().to_dict()

    @firestore.transactional
    def merge(tx):
        return assign_in_transaction(
            tx,
            user,
            source('bridge', begin + timedelta(seconds=90), 'Unrelated synthetic speech about the weather.'),
            candidate_id='late',
            decode=deepcopy,
            encode=deepcopy,
            invalidate=lambda payload: None,
        )

    # The bridge upload already has an early anchor on retry. The two explicit hints
    # make both sources known without relying on separately seeded assignment indexes.
    coll.document('bridge').set(source('bridge', begin, 'Unrelated synthetic speech about the weather.'))
    result, _, _ = merge(client.transaction())
    assert result['id'] == 'bridge'
    assert coll.document('late').get().to_dict()['claims'] == []
    assert coll.document('bridge').get().to_dict()['claims'] == claims

    with pytest.raises(Conflict, match='source_changed'):
        v3.commit_projection(user.id, token, {'late': stale}, {}, [], {}, firestore_client=client)
    assert coll.document('late').get().to_dict()['claims'] == []
    assert coll.document('card').get().to_dict()['v3_recording_ids'] == ['bridge']

    user.collection('deleted_conversations').document('card').set({'conversation_id': 'card'})
    cut_card(user.id, stale_card, cid='card', firestore_client=client)
    bridge = coll.document('bridge').get().to_dict()
    assert bridge['claims'] == []
    assert bridge['deleted_spans'] == claims


@pytest.mark.parametrize('field', ['deleted_spans', 'send_blocked_spans'])
@pytest.mark.parametrize('holder', ['late', 'early'])
def test_a_recording_that_shows_a_deletion_keeps_its_claims(owner, field, holder):
    """A redirect would carry the deleted speech away from the mark that keeps it back."""
    client, user, coll = owner
    _, claims = seed(owner)
    coll.document('late').update({'deleted': True, 'discarded': True, 'sync_merged_into': 'early'})
    coll.document('early').update({'sync_merged_from': ['late']})
    coll.document(holder).update({field: [{**claims[0], 'conversation_id': 'gone'}]})
    result = repair(client, user.id, 'late', mode='preview')
    assert result['outcome'] == 'skipped' and result['reason'] in ('deletion_custody', 'audio_or_deletion_custody')
    assert coll.document('late').get().to_dict()['claims'] == claims


@pytest.mark.parametrize('field', ['deleted_spans', 'send_blocked_spans'])
def test_an_upload_does_not_absorb_a_recording_that_shows_a_deletion(owner, field):
    client, user, coll = owner
    begin, claims = seed(owner)
    # The deleted card listed this recording but held no claim on it.
    coll.document('late').update({'claims': [], field: [{**claims[0], 'conversation_id': 'gone'}]})
    coll.document('bridge').set(source('bridge', begin, 'Unrelated synthetic speech about the weather.'))

    @firestore.transactional
    def merge(tx):
        return assign_in_transaction(
            tx,
            user,
            source('bridge', begin + timedelta(seconds=90), 'Unrelated synthetic speech about the weather.'),
            candidate_id='late',
            decode=deepcopy,
            encode=deepcopy,
            invalidate=lambda payload: None,
        )

    result, _, _ = merge(client.transaction())
    assert result['id'] == 'bridge'
    assert 'navigation' not in ' '.join(line['text'] for line in result['transcript_segments'])
    assert not coll.document('late').get().to_dict().get('sync_merged_into')


def test_historical_repair_preview_retry_rollback_and_races(owner):
    client, user, coll = owner
    _, claims = seed(owner)
    late = coll.document('late')
    card = coll.document('card')
    early = coll.document('early')
    late.update({'deleted': True, 'discarded': True, 'sync_merged_into': 'middle'})
    coll.document('middle').set({'deleted': True, 'sync_merged_into': 'early', 'recording': True})
    early.update(
        {
            'sync_merged_from': ['late', 'middle'],
            'transcript_segments': [
                *early.get().to_dict()['transcript_segments'],
                {**late.get().to_dict()['transcript_segments'][0], 'start': 180, 'end': 200},
            ],
        }
    )

    def run(mode='preview', receipt=None):
        return repair(client, user.id, 'late', mode=mode, receipt=receipt)

    before = card.get().to_dict()
    preview = run()
    assert preview['chain'] == ['late', 'middle', 'early']
    assert preview['patches']['early']['claims'] == claims
    assert card.get().to_dict() == before
    card.update({'structured.title': 'Edited after preview'})
    assert run('apply', preview['receipt']) == {'outcome': 'skipped', 'reason': 'preview_changed'}
    receipt = run()['receipt']
    assert run('apply', receipt) == run('apply', receipt) == {'outcome': 'applied', 'receipt': receipt}
    assert late.get().to_dict()['claims'] == []
    assert card.get().to_dict()['v3_recording_ids'] == ['early']
    assert card.get().to_dict()['structured']['title'] == 'Edited after preview'
    assert run('rollback', receipt) == run('rollback', receipt) == {'outcome': 'rolled_back', 'receipt': receipt}
    assert 'claims' not in early.get().to_dict()
    assert late.get().to_dict()['claims'] == claims
    assert card.get().to_dict()['v3_recording_ids'] == ['late']

    receipt = run()['receipt']
    assert run('apply', receipt)['outcome'] == 'applied'
    card.update({'structured.title': 'Edited after apply'})
    assert run('rollback', receipt) == {'outcome': 'skipped', 'reason': 'changed_since_apply'}
    assert card.get().to_dict()['structured']['title'] == 'Edited after apply'
    user.collection('deleted_conversations').document('card').set({'conversation_id': 'card'})
    assert run('rollback', receipt) == {'outcome': 'skipped', 'reason': 'tombstoned'}
    assert early.get().to_dict()['claims'] == claims


@pytest.mark.parametrize('failure', ['expired_read', 'aborted_commit'])
def test_projection_restarts_with_fresh_transaction(owner, monkeypatch, failure):

    client, user, coll = owner
    seed(owner)
    token = leases.acquire(user.id, 'builder', firestore_client=client)
    source_snapshot = coll.document('early').get()
    recording = v3.recording_input(user.id, source_snapshot)
    api = client._firestore_api
    original_begin = api.begin_transaction
    began = []
    retry_ids = []

    def begin(*args, **kwargs):
        request = BeginTransactionRequest(kwargs['request'])
        retry_ids.append(request.options.read_write.retry_transaction)
        result = original_begin(*args, **kwargs)
        began.append(result.transaction)
        return result

    monkeypatch.setattr(api, 'begin_transaction', begin)
    method = 'batch_get_documents' if failure == 'expired_read' else 'commit'
    original = getattr(api, method)

    def fail_once(*args, **kwargs):
        if len(began) == 1:
            if failure == 'expired_read':
                raise InvalidArgument('The referenced transaction has expired or is no longer valid')
            raise Aborted('cross-transaction contention')
        return original(*args, **kwargs)

    monkeypatch.setattr(api, method, fail_once)
    original_rollback = api.rollback

    def rollback(*args, **kwargs):
        original_rollback(*args, **kwargs)
        raise InvalidArgument('The referenced transaction has expired or is no longer valid')

    monkeypatch.setattr(api, 'rollback', rollback)
    assert v3.commit_projection(user.id, token, {'early': recording}, {}, [], [], firestore_client=client) == set()
    assert len(began) == 2 and began[0] != began[1]
    assert retry_ids == [b'', b'']
    assert coll.document('early').get().to_dict()['v3_pending'] is False


def test_projection_splits_33_pointer_backed_rows(owner, monkeypatch):
    client, user, coll = owner
    begin, _ = seed(owner)
    source_ref = coll.document('early')
    source_ref.update({'v3_pending': True})
    recording = v3.recording_input(user.id, source_ref.get())
    token = leases.acquire(user.id, 'builder', firestore_client=client)
    rows = [
        {
            'id': f'derived-{index}',
            'status': 'completed',
            'started_at': begin,
            'finished_at': begin + timedelta(seconds=20),
            'v3_recording_ids': ['early'],
            'transcript_segments': recording['transcript_segments'],
        }
        for index in range(33)
    ]
    bucket = 'test-transcript-lake'
    monkeypatch.setenv('BUCKET_OBJECT_LAKE', bucket)
    monkeypatch.setenv('OBJECT_LAKE_READ_ENABLED', 'true')
    blob = json.dumps(recording['transcript_segments']).encode()
    digest = hashlib.sha256(blob).hexdigest()
    reads = []

    def encode(row, uid, *_args, **_kwargs):
        ref = object_lake.LakeObjectRef(
            bucket, f'v1/spaces/{uid}/transcript/{row["id"]}/{digest}', digest, len(blob) + 64, 'transcript', 1
        )
        return {**row, 'transcript_segments': ref.to_pointer_dict(), 'transcript_segments_compressed': True}

    def read(ref):
        assert not in_transaction_body()
        reads.append(ref.key)
        return blob

    monkeypatch.setattr(v3.conversations, '_prepare_conversation_for_write', encode)
    monkeypatch.setattr(object_lake, 'get_space_object', read)
    assert v3.commit_projection(user.id, token, {'early': recording}, {}, rows, [], firestore_client=client) == set()
    assert len(reads) == len(set(reads)) == 33
    stored = source_ref.get().to_dict()
    assert stored['v3_pending'] is False
    assert {claim['conversation_id'] for claim in stored['claims']} == {row['id'] for row in rows}
    assert all(isinstance(coll.document(row['id']).get().get('transcript_segments'), dict) for row in rows)


@pytest.fixture
def processing_store(owner, monkeypatch):

    client, user, coll = owner
    monkeypatch.setattr(db, 'db', client)
    monkeypatch.setattr(v3, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(leases, 'get_firestore_client', lambda: client)
    for name in (
        'stop_quiet_check_for_conversation',
        '_sync_conversation_search_index',
        '_delete_conversation_search_index',
    ):
        monkeypatch.setattr(db, name, lambda *a, **kw: None)
    return db, user, coll


@pytest.mark.parametrize('decline', ['lease', 'revision', 'deleted', 'missing', 'foreign_owner', 'capture_group'])
def test_v3_processing_persist_distinguishes_retryable_and_terminal_declines(processing_store, decline):

    db, user, coll = processing_store
    cid = 'capture'
    token = leases.acquire(user.id, 'summary-' + cid)
    stored = {'status': 'processing', 'sync_content_revision': 2}
    if decline == 'deleted':
        stored['deleted'] = True
    if decline == 'foreign_owner':
        stored.update({ENGINE_FIELD: 'go', EPOCH_FIELD: 1})
    if decline != 'missing':
        coll.document(cid).set(stored)
    before = coll.document(cid).get().to_dict()
    kwargs = {'expected_capture_group': ('missing-group', 1)} if decline == 'capture_group' else {}
    payload = {
        'id': cid,
        'status': 'completed',
        'data_protection_level': 'standard',
        'sync_content_revision': 1,
    }
    # Outside the v3 context, the stale revision or terminal refusal remains False.
    assert db.persist_processing_result_with_lifecycle(user.id, dict(payload), **kwargs) is False
    with fence.writer(user.id, cid, 'replaced-token' if decline == 'lease' else token):
        if decline in {'lease', 'revision'}:
            with pytest.raises(ProcessingPersistenceFenced, match='v3_processing_not_completed'):
                db.persist_processing_result_with_lifecycle(user.id, dict(payload), **kwargs)
        else:
            assert db.persist_processing_result_with_lifecycle(user.id, dict(payload), **kwargs) is False
            assert fence.persistence_declined()
    assert not fence.persistence_declined()
    assert coll.document(cid).get().to_dict() == before


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'outcome', ['stale_revision', 'deleted', 'capture_group', 'transient', 'nested_other', 'nested_same']
)
async def test_reconcile_route_uses_real_processing_persistence_outcome(processing_store, monkeypatch, outcome):
    db, user, coll = processing_store
    monkeypatch.setenv('CONVERSATIONS_V3_BOUNDED_PENDING', 'off')
    now = datetime.now(timezone.utc)
    row = {
        'id': 'capture',
        'created_at': now,
        'started_at': now,
        'finished_at': now,
        'status': 'processing',
        'sync_content_revision': 1,
        'v3_derived': True,
        'manual_end': True,
        'structured': {},
        'v3_process_pending': True,
    }
    stored = {
        **row,
        'sync_content_revision': 2 if outcome in {'stale_revision', 'deleted'} else 1,
        'deleted': False,
    }
    coll.document(row['id']).set(stored)
    before_row = coll.document(row['id']).get().to_dict()
    if outcome == 'nested_other':
        coll.document('deleted-primary').set({'deleted': True, 'sync_content_revision': 1})
    if outcome.startswith('nested_'):
        # This test exercises persistence and notes settlement without ledger fanout.
        monkeypatch.setattr(db.pipeline_ledger, 'record_summary', lambda *a, **kw: None)
        monkeypatch.setattr(db, 'invalidate_people_stats_cache', lambda *_: None)
    monkeypatch.setattr(v3, 'backoff_state', lambda *_: (None, None))
    monkeypatch.setattr(v3, 'load', lambda _uid, *, lease_token, settle_now=None: ({}, {}, []))
    monkeypatch.setattr(service.context, 'outline_sources', lambda *_: ({}, [], []))
    monkeypatch.setattr(service, '_commit', lambda *a, **kw: set())
    original_pending_processing = service.pending_processing
    monkeypatch.setattr(service, 'pending_processing', lambda *_: [row])
    if outcome == 'transient':
        monkeypatch.setattr(db, '_batch_identity_membership_current', lambda *_: False)
    monkeypatch.setattr(service, 'has_pending', lambda *_: False)
    original_begin_processing = service.writers.begin_processing
    monkeypatch.setattr(service.writers, 'begin_processing', lambda *_, **__: True)
    monkeypatch.setattr(created, 'deliver', AsyncMock())

    def persist(_uid, _language, conversation, *, persistence_observer, **_kwargs):
        if outcome == 'deleted':
            # Delete after the leased worker rereads the row, so persist owns the decline.
            coll.document(row['id']).update({'deleted': True})
        payload = {**row, 'status': 'completed', 'data_protection_level': 'standard'}
        kwargs = {'expected_capture_group': ('old-group', 1)} if outcome == 'capture_group' else {}
        persistence_observer(db.persist_processing_result_with_lifecycle(user.id, payload, **kwargs))
        if outcome.startswith('nested_'):
            # After the outer persist, report_persistence can dispatch a primary
            # refresh synchronously, including one for the same conversation.
            nested = {**payload, 'id': 'deleted-primary' if outcome == 'nested_other' else row['id']}
            assert not db.persist_processing_result_with_lifecycle(
                user.id, nested, expected_capture_group=('old-group', 1) if outcome == 'nested_same' else None
            )
        return conversation.model_copy(update={'status': 'completed'})

    monkeypatch.setattr(process_conversation, 'process_conversation', persist)
    app = FastAPI()
    app.include_router(route.router)
    app.dependency_overrides[route.verify_cloud_tasks_oidc] = lambda: 0
    counter = metrics.RACES.labels('v3_processing_not_completed')
    before = counter._value.get()
    skipped_reason = 'capture_group_changed' if outcome == 'capture_group' else 'deleted'
    skipped = metrics.RECONCILES.labels('processing_skipped_' + skipped_reason)
    skipped_before = skipped._value.get()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        response = await client.post('/v1/conversations-v3/reconcile', json={'uid': user.id})

    if outcome == 'stale_revision':
        assert response.status_code == 409 and response.json() == {'status': 'retry', 'reason': 'persistence_fenced'}
        assert coll.document(row['id']).get().to_dict() == before_row
    else:
        assert response.status_code == 200 and response.json() == {'outcome': 'committed'}
        after_row = coll.document(row['id']).get().to_dict()
        assert after_row['v3_process_pending'] is (outcome == 'transient')
        assert original_pending_processing(user.id) == []
        if outcome.startswith('nested_'):
            assert after_row['v3_notes_written'] is True
            assert after_row['v3_created_pending'] is True
            assert after_row['v3_process_failed'] is False
            created.deliver.assert_awaited_once_with(user.id)
        if outcome == 'transient':
            assert after_row['v3_process_retry_after'] > datetime.now(timezone.utc)
        enqueued = []
        monkeypatch.setattr(service, 'enqueue', lambda uid, *, source: enqueued.append((uid, source)))
        await service.sweep()
        assert all(uid != user.id for uid, _ in enqueued)
        if outcome == 'transient':
            token = leases.acquire(user.id, 'summary-capture')
            assert token is not None
            assert not original_begin_processing(user.id, row, token)
            leases.release(user.id, 'summary-capture', token)
            coll.document(row['id']).update({'v3_process_retry_after': now - timedelta(seconds=1)})
            await service.sweep()
            assert enqueued == [(user.id, 'sweep')]
    assert counter._value.get() == before + (outcome == 'stale_revision')
    assert skipped._value.get() == skipped_before + (outcome in {'deleted', 'capture_group'})
    assert not leases.held(user.id, 'summary-capture')


def test_decline_cannot_settle_replacement_obligation(processing_store):

    _, user, coll = processing_store
    ref = coll.document('capture')
    ref.set({'sync_content_revision': 1, 'v3_process_pending': True, 'tile_state': 'writing'})
    old = ref.get()
    token = leases.acquire(user.id, 'summary-capture')
    ref.update({'tile_state': 'queued'})
    writers.settle_processing(
        user.id,
        'capture',
        token,
        1,
        None,
        skipped=True,
        decline=PersistenceDecline('capture_group_changed', old.update_time),
    )
    assert ref.get().get('v3_process_pending') is True
    assert ref.get().get('tile_state') == 'queued'


@pytest.mark.parametrize('cooling_pages', [1, service.PROCESSING_SCAN_MAX_PAGES])
def test_pending_processing_pages_past_cooldown_within_read_budget(processing_store, monkeypatch, cooling_pages):
    db, user, coll = processing_store
    now = datetime.now(timezone.utc)
    for page in range(cooling_pages):
        batch = db.db.batch()
        for offset in range(v3.LIMIT):
            cid = f'a-{page:02d}-{offset:03d}'
            batch.set(
                coll.document(cid),
                {'v3_process_pending': True, 'v3_process_retry_after': now + timedelta(minutes=15)},
            )
        batch.commit()
    coll.document('z-due').set({'v3_process_pending': True})
    query_class = type(coll.limit(1))
    original_stream = query_class.stream
    reads = []

    def count_reads(query, *args, **kwargs):
        for snapshot in original_stream(query, *args, **kwargs):
            reads.append(snapshot.id)
            yield snapshot

    monkeypatch.setattr(query_class, 'stream', count_reads)
    monkeypatch.setattr(v3, 'decode_row', lambda _uid, doc, **_kw: doc.id)
    due = service.pending_processing(user.id)

    if cooling_pages == 1:
        assert due == ['z-due']
        assert len(reads) == v3.LIMIT + 1
    else:
        assert due == []
        assert len(reads) == service.PROCESSING_SCAN_MAX_PAGES * v3.LIMIT
    assert len(reads) == len(set(reads))


def test_created_pause_discovery_skips_a_full_page_and_finds_the_next_card(owner):
    client, user, coll = owner
    owed = {
        'v3_derived': True,
        'status': 'completed',
        'v3_notes_written': True,
        'v3_created_pending': True,
        'finished_at': datetime.now(timezone.utc),
    }
    pauses = [{'home_hidden': True}, {'hidden': True}, {'status': 'processing'}]
    for i in range(writers.CREATED_PAGE):
        coll.document(f'a{i:03}').set({**owed, **pauses[i % len(pauses)]})
    coll.document('z').set(owed)

    assert writers.pending_created(user.id, firestore_client=client) == (['z'], None)
    coll.document('z').update({'v3_created_pending': False})
    assert writers.pending_created(user.id, firestore_client=client) == ([], None)
    coll.document('a001').update({'hidden': False})
    assert writers.pending_created(user.id, firestore_client=client) == (['a001'], None)


@pytest.mark.asyncio
async def test_created_scan_continues_after_four_pages_then_stops(owner, monkeypatch):
    client, user, coll = owner
    now = datetime.now(timezone.utc)
    owed = dict(v3_derived=True, v3_notes_written=True, status='completed', v3_created_pending=True, finished_at=now)
    bound = 4 * writers.CREATED_PAGE
    batch = client.batch()
    for i in range(bound + 1):
        batch.set(coll.document(f'a{i:03}'), {**owed, 'home_hidden': True})
    batch.set(coll.document('z'), owed)
    batch.commit()
    reads, tasks = [], []
    query_type = type(coll.limit(1))
    stream = query_type.stream

    def track(query, *args, **kwargs):
        for snapshot in stream(query, *args, **kwargs):
            reads.append(snapshot.id)
            yield snapshot

    monkeypatch.setattr(query_type, 'stream', track)
    monkeypatch.setattr(v3, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(route.triggers, 'task_base', lambda: 'https://tasks.example')
    monkeypatch.setattr(
        route.triggers, 'enqueue_named_task', lambda q, url, name, body, **kw: tasks.append((name, body))
    )
    monkeypatch.setattr(created, 'stored_row', lambda uid, cid: coll.document(cid).get().to_dict())
    monkeypatch.setattr(created, 'visible_cards', lambda uid, cards, **kw: cards)
    monkeypatch.setattr(created, 'deserialize_conversation', lambda data: data['id'])
    send = AsyncMock()
    monkeypatch.setattr(created, 'trigger_external_integrations', send)

    assert await created.deliver(user.id) == 0
    assert len(reads) == bound and len(set(reads)) == bound
    [(name, body)] = tasks
    assert body['created_after'] == reads[-1] and reads[-1] not in name
    tasks.clear()

    async def reconcile(uid, **kw):
        assert await created.deliver(uid) == 1
        return 'committed'

    monkeypatch.setattr(service, 'reconcile', reconcile)
    await route._builder_task(route.ReconcileRequest(**body))
    assert reads[bound:] == [f'a{bound:03}', 'z']
    assert not tasks
    send.assert_awaited_once()
    assert send.await_args.args == (user.id, 'z')
    assert not coll.document('z').get().get('v3_created_pending')
    # An unrelated wake must start over, even in the same worker.
    coll.document('a000').update({'home_hidden': False})
    assert await created.deliver(user.id) == 1
    assert send.await_args.args == (user.id, 'a000')


@pytest.mark.asyncio
async def test_created_expired_pause_is_discovered_and_retired(owner, monkeypatch):
    client, user, coll = owner
    monkeypatch.setattr(v3, 'get_firestore_client', lambda: client)
    fetch = AsyncMock()
    send = AsyncMock()
    monkeypatch.setattr(created, 'stored_row', fetch)
    monkeypatch.setattr(created, 'trigger_external_integrations', send)
    ref = coll.document('expired')
    ref.set(
        dict(
            v3_derived=True,
            v3_notes_written=True,
            status='completed',
            v3_created_pending=True,
            home_hidden=True,
            finished_at=datetime.now(timezone.utc) - timedelta(days=8),
        )
    )
    assert await created.deliver(user.id) == 0
    assert not ref.get().get('v3_created_pending')
    ref.update({'home_hidden': False})
    assert await created.deliver(user.id) == 0
    fetch.assert_not_called()
    send.assert_not_called()
