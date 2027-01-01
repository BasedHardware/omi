"""Owner search recovery and message visibility against loopback Firestore."""

from datetime import timedelta
from typing import Any
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from google.cloud.firestore_v1 import client, query

from database import chat, chat_context_reads, chat_edits, conversation_sources, conversations, transcript_search
from database._client import get_firestore_client
from tests.integration.test_merge_own_audio_firestore import world as world
from tests.integration.test_recording_intervals_emulator import DAY, client_for, recording, span
from tests.integration.test_search_chat_disclosure_firestore import save
from models.chat import MessageConversation
from utils.conversations import paid_lock_recovery, search, search_disclosure, typesense_index
from utils.other.list_budget import ListReadBudget
from utils.retrieval.tool_services import conversations as service


@pytest.fixture
def index(monkeypatch):
    provider = MagicMock()
    docs = provider.collections['conversations'].documents
    hits = []
    docs.upsert.side_effect = lambda doc: hits.append({'document': doc})
    docs.search.side_effect = lambda *a, **k: {'hits': hits, 'found': len(hits)}
    monkeypatch.setattr(search, 'client', provider)
    monkeypatch.setattr(search, '_get_typesense_search_client', lambda *a, **k: provider)
    monkeypatch.setattr(typesense_index, '_typesense_client', lambda: provider)
    monkeypatch.setattr(typesense_index, 'typesense_configured', lambda: True)
    monkeypatch.setattr(typesense_index, 'user_allows_conversation_index', lambda *a, **k: True)
    monkeypatch.setattr(typesense_index, 'conversation_index_writes_enabled', lambda: True)
    return docs


@pytest.mark.asyncio
@pytest.mark.parametrize('bulk', [False, True])
async def test_locked_candidate_survives_until_payment(world, index, monkeypatch, bulk):
    save(world, is_locked=True)
    typesense_index.repair_conversation_index(world.uid, 'note')
    index.upsert.assert_called_once()
    assert search_disclosure.vector_source(world.uid, 'note')
    assert not search.search_conversations(world.uid, 'Stale')['items']
    monkeypatch.setattr(paid_lock_recovery, 'eligible', lambda uid: False)
    async with client_for(world.uid, monkeypatch) as http:
        route = '/v1/conversations/search'
        denied = await http.post(route, json={'query': 'Stale'})
        assert denied.status_code == 200 and 'Stale heading' not in denied.text and 'line 0' not in denied.text
        if bulk:
            assert conversations.unlock_all_conversations(world.uid) == 1
        monkeypatch.setattr(paid_lock_recovery, 'eligible', lambda uid: True)
        paid = await http.post(route, json={'query': 'Stale'})
    assert paid.status_code == 200 and [row['id'] for row in paid.json()['items']] == ['note']
    assert not world.documents.document('note').get().to_dict()['is_locked']


@pytest.mark.asyncio
async def test_paid_heal_restores_owner_detail_and_search_without_unlocking_recording(world, index, monkeypatch):
    save(world, is_locked=True, v3_derived=True, v3_recording_ids=['source'])
    source = world.documents.document('source')
    source.set(recording('source', DAY, 2, claims=[span(0, 14, 'note')], v3_pending=False, is_locked=True))
    typesense_index.repair_conversation_index(world.uid, 'note')
    index.upsert.assert_called_once()
    monkeypatch.setattr(paid_lock_recovery, 'eligible', lambda uid: True)
    paid_lock_recovery.heal_conversations(world.uid, conversations.get_conversations_by_id(world.uid, ['note']))
    async with client_for(world.uid, monkeypatch) as http:
        result = await http.post('/v1/conversations/search', json={'query': 'Stale'})
        detail = await http.get('/v1/conversations/note')
    assert [item['id'] for item in result.json()['items']] == ['note']
    assert detail.status_code == 200 and 'line 0' in detail.text
    assert source.get().to_dict()['is_locked']


@pytest.mark.parametrize('state', ['plan', 'missing', 'marker', 'cut', 'waiting', 'erased', 'invalid'])
def test_owner_write_and_search_agree_on_source(world, index, state):
    save(world, v3_derived=True, v3_recording_ids=['source'])
    if state == 'marker':
        world.documents.parent.collection('deleted_conversations').document('source').set({'id': 'source'})
    elif state != 'missing':
        source = recording('source', DAY, 2, claims=[span(0, 14, 'note')], v3_pending=False, is_locked=True)
        if state == 'cut':
            source['deleted_spans'] = [span(0, 6)]
        if state == 'waiting':
            source['claims'] = [span(8, 14, 'note')]
            source['send_blocked_spans'] = [span(0, 6)]
        if state == 'invalid':
            source['deleted_spans'] = [{'start': 'bad'}]
        if state == 'erased':
            source['v3_audio_erased'] = True
        world.documents.document('source').set(source)
    typesense_index.repair_conversation_index(world.uid, 'note')
    args = (world.uid, 'conversation', 'note')
    before = chat_edits.snapshot(*args)
    views = search_disclosure.cards(world.uid, conversations.get_conversations_by_id(world.uid, ['note']))
    if state in ('plan', 'missing'):
        index.upsert.assert_called_once()
        assert 'Stale heading' in str(views) and search_disclosure.vector_source(world.uid, 'note')
        chat_edits.apply_update(*args, before, {'user_title': 'New'})
        after = chat_edits.snapshot(*args)
        assert isinstance(after, dict) and after['user_title'] == 'New'
        if state == 'plan':
            with pytest.raises(conversation_sources.SourceRemoved):
                conversation_sources.filter_chat_sources(
                    world.uid, [dict(memories_id=['note'])], client=get_firestore_client(), public=True
                )
    else:
        index.delete.assert_called_once()
        assert 'Stale heading' not in str(views) and not search_disclosure.vector_source(world.uid, 'note')
        with pytest.raises(PermissionError):
            chat_edits.apply_update(*args, before, {'user_title': 'New'})


def message(world, **fields):
    messages = world.documents.parent.collection('messages')
    messages.document('ai').set(
        dict(id='ai', text='Previous answer', sender='ai', created_at=DAY, type='text', plugin_id=None, **fields)
    )
    return messages


@pytest.mark.parametrize('state', ['task', 'memory', 'explicit', 'deleted', 'marker', 'cut', 'locked'])
def test_tool_references_require_a_real_conversation(world, state):
    key = str(uuid4())
    tool = f'created {state} {key}'
    if state == 'explicit':
        tool = f'conversation_id: {key}'
    elif state == 'marker':
        world.documents.parent.collection('deleted_conversations').document(key).set({'id': key})
    elif state in ('deleted', 'cut', 'locked'):
        row = recording(
            key, DAY, 2, recording=False, v3_pending=False, is_locked=state == 'locked', deleted=state == 'deleted'
        )
        if state == 'cut':
            row['deleted_spans'] = [span(0, 6)]
        world.documents.document(key).set(row)
    messages = message(world, metadata={'content_blocks': [{'type': 'toolCall', 'output': tool}]})
    messages.document('hu').set(
        dict(id='hu', text='Move it to Friday', sender='human', created_at=DAY + timedelta(seconds=1))
    )
    ids = [row['id'] for row in chat_context_reads.get_recent_activity(world.uid)]
    assert ids == (['ai', 'hu'] if state in ('task', 'memory') else ['hu'])


@pytest.mark.parametrize('field', ['is_locked', 'recording'])
def test_owner_link_keeps_only_a_placeholder(world, field):
    save(world)
    world.documents.document('note').update({field: True})
    message(world, memories_id=['note'])
    [owner] = chat.get_messages(world.uid, include_conversations=True)
    assert owner['memories_id'] == ['note']
    [card] = owner['memories']
    assert MessageConversation.model_validate(card).id == 'note'
    assert card['id'] == 'note' and card[field] and 'Stale' not in str(card) and 'line 0' not in str(card)
    assert not chat.get_messages(world.uid, for_model=True, include_conversations=True)
    assert not chat.get_messages(world.uid, for_model=True)
    with pytest.raises(conversation_sources.SourceRemoved):
        conversation_sources.filter_chat_sources(world.uid, [owner], client=get_firestore_client(), public=True)


@pytest.mark.asyncio
async def test_malformed_copy_source_only_withholds_dependent_rows(world, index, monkeypatch):
    save(world)
    synced: dict[str, Any] = recording(
        'synced', DAY, 2, recording=False, v3_pending=False, discarded=False, structured={'title': 'Unsafe'}
    )
    synced['transcript_segments'][0].update(speaker_id_scope='sync:wal')
    world.documents.document('synced').set(synced)
    world.documents.document('bad').set(
        recording('bad', DAY - timedelta(days=300), 1, deleted_spans=[{'start': 'x', 'conversation_id': 'q'}])
    )
    monkeypatch.setattr(service, 'get_user_name', lambda *a, **k: 'User')
    text = service.get_conversations_text(world.uid)
    assert 'Stale heading' in text and 'Unsafe' not in text and 'incomplete' in text
    for key in ('note', 'synced'):
        index.upsert(dict(id=key, created_at=1, started_at=1, finished_at=2))
    async with client_for(world.uid, monkeypatch) as http:
        reply = await http.post('/v1/conversations/search', json={'query': 'Stale'})
    assert reply.status_code == 200 and [r['id'] for r in reply.json()['items']] == ['note']
    page = transcript_search.read_transcript_search_page(
        world.uid,
        'Synthetic',
        budget=ListReadBudget.for_request(None, route='chat_transcript_search', max_documents=50),
    )
    assert page.unreadable and [r.conversation['id'] for r in page.rows if r.conversation] == ['note']


@pytest.mark.parametrize('derived', [False, True])
def test_literal_page_batches_markers_and_reuses_recordings(world, monkeypatch, derived):
    for i in range(30):
        start, key = DAY + timedelta(hours=i), f'n{i:02}'
        row = recording(key, start, 2, recording=False, v3_pending=False, discarded=False)
        if derived:
            row.update(v3_derived=True, v3_recording_ids=['r' + key])
            world.documents.document('r' + key).set(
                recording(
                    'r' + key,
                    start,
                    2,
                    v3_pending=False,
                    claims=[{'conversation_id': key, 'start': start, 'end': row['finished_at']}],
                )
            )
        world.documents.document(key).set(row)
    calls = []
    for cls, attr in [(query.Query, 'stream'), (client.Client, 'get_all')]:
        original = getattr(cls, attr)

        def counted(*args, _fn=original, **kwargs):
            calls.append(1)
            return _fn(*args, **kwargs)

        monkeypatch.setattr(cls, attr, counted)
    budget = ListReadBudget.for_request(None, route='chat_transcript_search', seconds=4, max_documents=50)
    page = transcript_search.read_transcript_search_page(world.uid, 'Synthetic', budget=budget)
    assert len(page.rows) == 25 and not page.unreadable and budget.docs_scanned <= 50
    assert sum(bool(r.conversation) for r in page.rows) == (12 if derived else 25)
    assert len(calls) <= 4
