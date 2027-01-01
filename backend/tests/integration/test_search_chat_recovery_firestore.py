"""Owner search recovery and message visibility against loopback Firestore."""

import json
from datetime import timedelta
from typing import Any
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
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
async def test_paid_heal_restores_search_but_detail_still_honors_recording_lock(world, index, monkeypatch):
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
    assert result.status_code == 200 and 'line 0' in result.text
    assert [item['id'] for item in result.json()['items']] == ['note']
    assert detail.status_code == 404 and 'line 0' not in detail.text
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
    seed_incomplete_copy(world)
    monkeypatch.setattr(service, 'get_user_name', lambda *a, **k: 'User')
    text = service.get_conversations_text(world.uid)
    assert 'Stale heading' in text and 'Unsafe' not in text and 'incomplete' in text
    for key in ('note', 'synced'):
        index.upsert(dict(id=key, created_at=1, started_at=1, finished_at=2))
    async with client_for(world.uid, monkeypatch) as http:
        reply = await http.post('/v1/conversations/search', json={'query': 'Stale'})
    assert reply.status_code == 200 and [r['id'] for r in reply.json()['items']] == ['note']
    assert reply.headers['X-Omi-List-Truncated'] == 'true'
    page = transcript_search.read_transcript_search_page(
        world.uid,
        'Synthetic',
        budget=ListReadBudget.for_request(None, route='chat_transcript_search', max_documents=50),
    )
    assert page.unreadable and [r.conversation['id'] for r in page.rows if r.conversation] == ['note']


def seed_incomplete_copy(world):
    synced: dict[str, Any] = recording(
        'synced', DAY, 2, recording=False, v3_pending=False, discarded=False, structured={'title': 'Unsafe'}
    )
    synced['transcript_segments'][0].update(speaker_id_scope='sync:wal')
    world.documents.document('synced').set(synced)
    world.documents.document('bad').set(
        recording('bad', DAY - timedelta(days=300), 1, deleted_spans=[{'start': 'x', 'conversation_id': 'q'}])
    )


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


@pytest.mark.parametrize(
    'text',
    [
        'id | description | conversationId | completed',
        'SELECT description, conversationId FROM action_items',
        'WHERE conversationId IS NULL',
        '{"conversation_id": null}',
        '{"source_id": "user"}',
        '{"source_id": "3f0c1a52-8d1e-4c57-9a63-0b6a2f7e9d11"}',
    ],
)
def test_tool_columns_and_graph_edges_keep_the_answer(world, text):
    block = {'type': 'toolCall', 'inputDetails': text}
    messages = message(world, metadata=json.dumps({'content_blocks': [block]}))
    messages.document('hu').set(
        dict(id='hu', text='Next', sender='human', plugin_id=None, created_at=DAY + timedelta(seconds=1))
    )
    assert [row['id'] for row in chat_context_reads.get_recent_activity(world.uid)] == ['ai', 'hu']


@pytest.mark.parametrize('state', ['locked', 'cut', 'deleted', 'cycle'])
@pytest.mark.asyncio
async def test_paid_card_follows_recording_donor(world, index, monkeypatch, state):
    save(world, v3_derived=True, v3_recording_ids=['donor'])
    world.documents.document('donor').set(
        recording('donor', DAY, 2, claims=[], v3_pending=False, deleted=True, sync_merged_into='target', is_locked=True)
    )
    target = recording(
        'target', DAY, 2, v3_pending=False, claims=[span(0, 14, 'note')], sync_merged_from=['donor'], is_locked=True
    )
    if state == 'cut':
        target['deleted_spans'] = [span(0, 6)]
    elif state == 'deleted':
        target['deleted'] = True
    elif state == 'cycle':
        target.update(deleted=True, sync_merged_into='donor')
    world.documents.document('target').set(target)
    typesense_index.repair_conversation_index(world.uid, 'note')
    async with client_for(world.uid, monkeypatch) as http:
        detail = await http.get('/v1/conversations/note')
    args = (world.uid, 'conversation', 'note')
    before = chat_edits.snapshot(*args)
    if state == 'locked':
        index.upsert.assert_called_once()
        assert detail.status_code == 404 and 'line 0' not in detail.text
        chat_edits.apply_update(*args, before, {'user_title': 'New'})
        after = chat_edits.snapshot(*args)
        assert isinstance(after, dict) and after['user_title'] == 'New'
    else:
        index.delete.assert_called_once()
        assert 'line 0' not in detail.text
        with pytest.raises(PermissionError):
            chat_edits.apply_update(*args, before, {'user_title': 'New'})
    with pytest.raises(conversation_sources.SourceRemoved):
        conversation_sources.filter_chat_sources(
            world.uid, [dict(memories_id=['note'])], client=get_firestore_client(), public=True
        )


def test_incomplete_copy_drops_only_dependent_history(world):
    seed_incomplete_copy(world)
    messages = message(world, memories_id=['synced'], content_blocks=[{'type': 'text', 'text': 'x'}])
    messages.document('hu').set(
        dict(id='hu', text='Next', sender='human', plugin_id=None, created_at=DAY + timedelta(seconds=1))
    )
    for attach in (False, True):
        human, answer = chat.get_messages(world.uid, include_conversations=attach)
        assert human['id'] == 'hu' and answer['id'] == 'ai'
        assert answer['memories_id'] == [] and not answer.get('memories')
        assert [m['id'] for m in chat.get_messages(world.uid, for_model=True, include_conversations=attach)] == ['hu']
    assert [m['id'] for m in chat_context_reads.get_recent_activity(world.uid)] == ['hu']
    with pytest.raises(conversation_sources.SourceRemoved):
        conversation_sources.filter_chat_sources(
            world.uid, [dict(memories_id=['synced'])], client=get_firestore_client(), public=True
        )


@pytest.mark.parametrize('linked', [False, True])
def test_owner_citation_hides_locked_preview(world, linked):
    save(world, is_locked=True)
    citation = dict(
        type='citation', kind='conversation', sourceId='note', title='Stale', preview='Stale', quote='Stale'
    )
    message(
        world,
        memories_id=['note'] if linked else [],
        content_blocks=[citation],
        metadata=json.dumps({'content_blocks': [citation]}),
    )
    [owner] = chat.get_messages(world.uid)
    assert 'Stale' not in str(owner)
    assert owner['memories_id'] == (['note'] if linked else [])


@pytest.mark.parametrize('recheck', [False, True])
def test_developer_ask_refuses_incomplete_results(world, index, monkeypatch, recheck):
    from routers import developer

    save(world)
    seed_incomplete_copy(world)
    items = [dict(id=key, created_at=1, started_at=1, finished_at=2) for key in ('note', 'synced')]
    for item in items:
        index.upsert(item)
    if recheck:
        monkeypatch.setattr(developer, 'search_conversations', lambda *a, **kw: {'items': items})
    answer = MagicMock()
    monkeypatch.setattr(developer, 'qa_rag', answer)
    with pytest.raises(HTTPException) as failure:
        developer.ask_conversations(developer.DeveloperAskRequest(question='Stale'), uid=world.uid)
    assert failure.value.status_code == 503
    answer.assert_not_called()


@pytest.mark.parametrize('count,max_pages,max_reads', [(2, 4, 106), (4, 6, 172)])
def test_literal_scan_reserves_sibling_markers(world, count, max_pages, max_reads):
    expected = set()
    for i in range(24):
        start, rid = DAY + timedelta(hours=i), f'r{i:02}'
        claims = []
        for j in range(count):
            when, key = start + timedelta(minutes=5 * j), f'n{i:02}-{j}'
            row = recording(
                key,
                when,
                2,
                recording=False,
                v3_pending=False,
                discarded=False,
                v3_derived=True,
                v3_recording_ids=[rid],
            )
            claims.append(dict(conversation_id=key, start=when, end=row['finished_at']))
            world.documents.document(key).set(row)
            expected.add(key)
        world.documents.document(rid).set(recording(rid, start, 2, claims=claims, v3_pending=False))
    cursor, reads, seen = None, 0, []
    exhausted = False
    for _ in range(max_pages):
        budget = ListReadBudget.for_request(None, route='chat_transcript_search', seconds=4, max_documents=50)
        page = transcript_search.read_transcript_search_page(world.uid, 'Synthetic', cursor=cursor, budget=budget)
        assert budget.docs_scanned <= 50 and not page.unreadable
        reads += budget.docs_scanned
        seen.extend(r.conversation['id'] for r in page.rows if r.conversation)
        if page.exhausted:
            exhausted = True
            break
        cursor = page.rows[-1].cursor
    assert exhausted and reads <= max_reads
    assert set(seen) == expected and len(seen) == len(expected)


@pytest.mark.parametrize(
    'form',
    [
        '(conversation_id: {})',
        'conversation_id: {}.',
        'conversation_id: {}; next',
        "conversation_id: '{}'",
        'conversation_id: `{}`',
        'conversation_id: {}|x',
        '(source_id: {})',
    ],
)
@pytest.mark.parametrize('state', ['deleted', 'marker', 'cut', 'locked', 'public_marker'])
def test_punctuated_tool_reference_cannot_restore_an_answer(world, form, state):
    key = str(uuid4())
    if state in ('marker', 'public_marker'):
        world.documents.parent.collection('deleted_conversations').document(key).set({'id': key})
    else:
        row = recording(
            key, DAY, 2, recording=False, v3_pending=False, is_locked=state == 'locked', deleted=state == 'deleted'
        )
        if state == 'cut':
            row['deleted_spans'] = [span(0, 6)]
        world.documents.document(key).set(row)

    metadata = json.dumps({'content_blocks': [{'type': 'toolCall', 'output': form.format(key)}]})
    if state == 'public_marker':
        with pytest.raises(conversation_sources.SourceRemoved):
            conversation_sources.filter_chat_sources(
                world.uid, [{'metadata': metadata}], client=get_firestore_client(), public=True
            )
        return

    messages = message(world, metadata=metadata)
    messages.document('hu').set(dict(id='hu', text='Next', sender='human', created_at=DAY + timedelta(seconds=1)))
    assert [row['id'] for row in chat_context_reads.get_recent_activity(world.uid)] == ['hu']


@pytest.mark.parametrize('state', ['live', 'is_locked', 'cut', 'deleted', 'marker'])
@pytest.mark.parametrize('encoded', [False, True])
def test_owner_checks_mac_links_and_metadata(world, state, encoded):
    save(world)
    if state == 'cut':
        world.documents.document('note').update({'deleted_spans': [span(0, 6)]})
    elif state == 'marker':
        world.documents.parent.collection('deleted_conversations').document('note').set({'id': 'note'})
    elif state != 'live':
        world.documents.document('note').update({state: True})
    preview = dict(title='Cached title', preview='Cached preview', summary='Cached summary', quote='Cached quote')
    blocks = [dict(type=kind, conversationId='note', **preview) for kind in ('conversationLink', 'captureLink')]
    unrelated = dict(referenceKind='memory', sourceID='other', title='Keep')
    metadata = dict(
        content_blocks=blocks,
        resources=[unrelated, dict(referenceKind='conversation', sourceID='note', **preview)],
        evidence={'references': [unrelated, dict(conversationId='note', **preview)]},
    )
    message(world, content_blocks=blocks, metadata=json.dumps(metadata) if encoded else metadata)
    [owner] = chat.get_messages(world.uid)
    assert owner['text'] == 'Previous answer'
    assert isinstance(owner['metadata'], str) == encoded
    result = json.loads(owner['metadata']) if encoded else owner['metadata']
    assert owner['content_blocks'] == (blocks if state == 'live' else [])
    assert result == (
        metadata
        if state == 'live'
        else dict(content_blocks=[], resources=[unrelated], evidence={'references': [unrelated]})
    )


def test_search_lock_projection_matches_for_single_and_mixed_pages(world):
    row = save(world, is_locked=True)
    [fast] = search_disclosure.cards(world.uid, [row])
    [slow] = search_disclosure.cards(world.uid, [{**row, 'v3_recording_ids': ['source']}])
    listed = {key: value for key, value in row.items() if key != 'transcript_segments'}
    [summary] = search_disclosure.cards(world.uid, [listed], checked=False)
    assert search_disclosure.single(world.uid, row) == fast == slow == summary
    assert fast['is_locked'] and fast['id'] == 'note'
    assert fast['structured'] == {'title': '', 'overview': ''} and fast['transcript_segments'] == []
    assert 'Stale' not in str(fast) and 'line 0' not in str(fast)
    assert search_disclosure.whole(world.uid, 'note', row, allow_locked=True)


@pytest.mark.parametrize('paid,cut', [(False, False), (True, False), (True, True)])
@pytest.mark.asyncio
async def test_speaker_browse_recovers_only_surviving_matches(world, monkeypatch, paid, cut):
    save(world, is_locked=True, v3_derived=True, v3_recording_ids=['source'])
    source = recording('source', DAY, 2, claims=[span(0, 14, 'note')], v3_pending=False, is_locked=True)
    if cut:
        source['deleted_spans'] = [span(0, 6)]
    world.documents.document('source').set(source)
    monkeypatch.setattr(paid_lock_recovery, 'eligible', lambda uid: paid)
    async with client_for(world.uid, monkeypatch) as http:
        result = await http.post('/v1/conversations/search', json={'query': '', 'speaker_id': 'user'})
    assert result.status_code == 200
    recovered = paid and not cut
    assert [item['id'] for item in result.json()['items']] == (['note'] if recovered else [])
    assert ('Stale heading' in result.text) == recovered
    assert world.documents.document('note').get().to_dict()['is_locked'] is not recovered


def test_speaker_browse_reserves_source_reads(world):
    from database import conversation_scan

    for i in range(12):
        key, rid = f'n{i}', f'r{i}'
        world.documents.document(key).set(
            recording(
                key, DAY, 2, recording=False, discarded=False, v3_pending=False, v3_derived=True, v3_recording_ids=[rid]
            )
        )
        world.documents.document(rid).set(recording(rid, DAY, 2, claims=[span(0, 14, key)], v3_pending=False))
    budget = ListReadBudget.for_request(None, route='speaker-browse', seconds=4, max_documents=16)
    rows = list(
        conversation_scan.speaker_browse_scan(world.uid, budget=budget, firestore_client=get_firestore_client())
    )
    assert len(rows) >= 3
    assert budget.truncated and budget.docs_scanned <= 16


def test_vector_source_requires_readable_stored_speech(world):
    row = save(world)
    row['discarded'] = True
    doc = world.documents.document('note')
    doc.set(conversations.encode_conversation_for_write(world.uid, row, allow_offload=False))
    current = search_disclosure.vector_source(world.uid, 'note')
    assert current and current['discarded'] and 'line 0' in str(current['transcript_segments'])
    doc.update({'transcript_segments': b'corrupt', 'transcript_segments_compressed': True})
    assert search_disclosure.vector_source(world.uid, 'note') is None
    doc.set(row)
    world.documents.parent.collection('deleted_conversations').document('note').set({'id': 'note'})
    assert search_disclosure.vector_source(world.uid, 'note') is None


def test_authoritative_lock_does_not_hide_later_search_hits(world, index):
    hits = []
    for i in range(11):
        key = f'n{i}'
        world.documents.document(key).set(
            recording(key, DAY, 2, recording=False, discarded=False, v3_pending=False, is_locked=i == 0)
        )
        hits.append({'document': dict(id=key, created_at=1, started_at=1, finished_at=2)})
    index.search.side_effect = [{'hits': hits[:10], 'found': 11}, {'hits': hits[10:], 'found': 11}]
    first = search.search_conversations(world.uid, 'Synthetic', per_page=10)
    assert [item['id'] for item in first['items']] == [f'n{i}' for i in range(1, 10)]
    assert first['total_pages'] == 2
    second = search.search_conversations(world.uid, 'Synthetic', page=2, per_page=10)
    assert [item['id'] for item in second['items']] == ['n10']
