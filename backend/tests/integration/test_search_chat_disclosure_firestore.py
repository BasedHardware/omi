"""End-to-end owner reads on synthetic loopback recordings."""

from typing import Any
from unittest.mock import MagicMock

import pytest

from database import (
    chat_context,
    chat_context_reads,
    chat_edits,
    conversation_sources,
    conversation_tombstones,
    transcript_search,
)
from database._client import get_firestore_client
from database.messaging import MessagingStore
from utils.retrieval.tools import edit_tools
from tests.integration.test_manual_merge_speech_firestore import run_merge, seed
from tests.integration.test_merge_own_audio_firestore import world as world
from tests.integration.test_recording_intervals_emulator import DAY, LIVE_LINE, client_for, recording, span
from utils.agent_capabilities.reads import preview_record
from utils.conversations import media_disclosure, typesense_index
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import conversations as mcp_conversations, transcripts
from utils.other.list_budget import ListReadBudget
from utils.retrieval.tool_services.transcript_search import search_saved_transcripts_text


def save(world, **fields) -> dict[str, Any]:
    row = recording(
        'note',
        DAY,
        2,
        recording=False,
        v3_pending=False,
        discarded=False,
        structured={'title': 'Stale heading', 'overview': 'Stale notes'},
        **fields
    )
    world.documents.document('note').set(row)
    return row


@pytest.mark.parametrize('field', ['deleted_spans', 'send_blocked_spans'])
@pytest.mark.parametrize('owner', [False, True])
def test_literal_scan(world, field, owner):
    save(world, **{field: [span(0, 6)]})
    page = transcript_search.read_transcript_search_page(
        world.uid,
        'Synthetic',
        owner_view=owner,
        budget=ListReadBudget.for_request(None, route='test', max_documents=50),
    )
    [entry] = page.rows
    assert entry.cursor and 'line 1' in str(entry.conversation)
    assert 'line 0' not in str(entry.conversation) and 'Stale' not in str(entry.conversation)


@pytest.mark.parametrize(
    'change', ['deleted_spans', 'send_blocked_spans', 'deleted', 'v3_audio_erased', 'v3_audio_purge_pending']
)
def test_source_revocation(world, change):
    save(world, v3_derived=True, v3_recording_ids=['source'])
    source = recording('source', DAY, 2, claims=[span(8, 14, 'note')], v3_pending=False)
    source[change] = [span(0, 6)] if change.endswith('spans') else True
    world.documents.document('source').set(source)
    text = search_saved_transcripts_text(world.uid, 'Synthetic')
    assert 'line 0' not in text and 'Stale' not in text
    if change.endswith('spans'):
        assert 'line 1' in text


def test_copy_after_delete(world):
    world.documents.parent.collection('deleted_conversations').document('part').set({'erases_voice_samples': True})
    original: dict[str, Any] = recording('original', DAY, 1, deleted_spans=[span(0, 6)])
    original['transcript_segments'][0].update(text=LIVE_LINE, speaker_id_scope='socket:0')
    world.documents.document('original').set(original)
    row = save(world)
    row['transcript_segments'][0].update(text=LIVE_LINE, speaker_id_scope='sync:wal')
    world.documents.document('note').set(row)
    result = search_saved_transcripts_text(world.uid, LIVE_LINE, conversation_id='note')
    assert LIVE_LINE not in result and 'No matching' in result
    # Missing sync hints on a legacy preview cannot clear the stored title.
    preview = preview_record(world.uid, 'conversations/note')
    assert preview and 'line 1' in str(preview)
    assert LIVE_LINE not in str(preview) and 'Stale' not in str(preview)


def test_mcp_summary_checks_only_overlapping_legacy_speech(world, monkeypatch):
    from database import conversations

    world.documents.parent.collection('deleted_conversations').document('part').set({'erases_voice_samples': True})
    save(world, has_sync_speech=False, has_sync_speech_revision=None)
    copy: dict[str, Any] = recording(
        'copy', DAY, 2, recording=False, discarded=False, structured={'title': 'Withdrawn'}
    )
    copy['transcript_segments'][0].update(text=LIVE_LINE, speaker_id_scope='sync:wal')
    world.documents.document('copy').set(copy)
    read = MagicMock(wraps=conversations.get_mcp_conversations_by_id)
    monkeypatch.setattr(conversations, 'get_mcp_conversations_by_id', read)
    monkeypatch.setattr(mcp_conversations, 'pinecone_enabled', lambda: False)
    monkeypatch.setattr(mcp_conversations, 'keyword_search_conversation_ids', lambda *a, **kw: ['note', 'copy'])

    def search():
        read.reset_mock()
        rows = mcp_conversations.search_conversations_core(
            world.uid, 'Synthetic', limit=10, start_dt=None, end_dt=None, include_transcript=False
        )
        assert not any('transcript_segments' in row for row in rows)
        return [row['id'] for row in rows]

    assert search() == ['note', 'copy']
    assert read.call_count == 1 and not read.call_args.kwargs['include_transcript']
    original: dict[str, Any] = recording('original', DAY, 1, deleted_spans=[span(0, 6)])
    original['transcript_segments'][0].update(text=LIVE_LINE, speaker_id_scope='socket:0')
    world.documents.document('original').set(original)
    assert search() == ['note']
    first, reload = read.call_args_list
    assert not first.kwargs['include_transcript'] and reload.kwargs['include_transcript']
    assert reload.args[1] == ['copy'] and first.kwargs['budget'] is reload.kwargs['budget']

    copy.pop('transcript_segments')
    world.documents.document('copy').set(copy)
    with pytest.raises(ToolExecutionError) as failure:
        search()
    assert failure.value.http_status == 503


def test_mixed_origin(world):
    seed(world)
    cid = run_merge(world, ('plain', 'card'))

    def read():
        return search_saved_transcripts_text(world.uid, 'Synthetic', conversation_id=cid)

    assert 'line plain' in read()
    conversation_tombstones.record_deletion(world.uid, 'plain')
    text = read()
    assert 'line card' in text and 'line plain' not in text


def test_index_repair_and_chat_cache(world, monkeypatch):
    row = save(world)
    index = MagicMock()
    monkeypatch.setattr(typesense_index, '_typesense_client', lambda: index)
    monkeypatch.setattr(typesense_index, 'user_allows_conversation_index', lambda *a, **k: True)
    monkeypatch.setattr(typesense_index, 'conversation_index_writes_enabled', lambda: True)
    docs = index.collections['conversations'].documents
    typesense_index.repair_conversation_index(world.uid, 'note')
    docs.upsert.assert_called_once()
    world.documents.document('note').update({'send_blocked_spans': [span(0, 6)]})
    typesense_index.repair_conversation_index(world.uid, 'note')
    docs.upsert.assert_called_once()
    docs.delete.assert_called_once()
    messages = [
        dict(
            memories_id=['note'],
            memories=[row],
            evidence={'references': [{'conversation_id': 'note', 'preview': 'Stale'}]},
        )
    ]
    conversation_sources.filter_chat_sources(world.uid, messages, client=get_firestore_client())
    assert 'Stale' not in str(messages) and 'line 0' not in str(messages)

    save(world)
    world.documents.parent.collection('deleted_conversations').document('note').set({'id': 'note'})
    typesense_index.repair_conversation_index(world.uid, 'note')
    docs.upsert.assert_called_once()
    assert docs.delete.call_count == 2


@pytest.mark.asyncio
async def test_speaker_filter_ignores_removed_line(world, monkeypatch):
    save(world, deleted_spans=[span(0, 6)])
    async with client_for(world.uid, monkeypatch) as client:
        result = await client.post('/v1/conversations/search', json={'query': '', 'speaker_id': 'user'})
    assert result.status_code == 200 and result.json()['items'] == []


@pytest.mark.asyncio
async def test_unreadable_search_returns_retry(world, monkeypatch):
    save(world, deleted_spans=[span(0, 6)])
    monkeypatch.setattr(media_disclosure, 'read_card', MagicMock(side_effect=media_disclosure.CardUnreadable))
    async with client_for(world.uid, monkeypatch) as client:
        result = await client.post('/v1/conversations/search', json={'query': '', 'speaker_id': 'user'})
    assert result.status_code == 503 and 'Stale' not in result.text


def test_public_cached_answer_with_waiting_cut_is_withheld(world):
    save(world, send_blocked_spans=[span(0, 6)])
    with pytest.raises(conversation_sources.SourceRemoved):
        conversation_sources.filter_chat_sources(
            world.uid, [dict(memories_id=['note'], text='Stale')], client=get_firestore_client(), public=True
        )


def test_model_history_rechecks_linked_answers(world):
    save(world)
    messages = world.documents.parent.collection('messages')
    messages.document('linked').set(dict(id='linked', memories_id=['note'], text='Stale', sender='ai', created_at=DAY))
    messages.document('other').set(dict(id='other', text='unlinked', sender='human', created_at=DAY))

    def history():
        return [row['id'] for row in chat_context_reads.get_recent_activity(world.uid)]

    assert history() == ['linked', 'other']
    world.documents.document('note').update({'send_blocked_spans': [span(0, 6)]})
    assert history() == ['other']


def test_cut_refuses_edit(world):
    save(world, deleted_spans=[span(0, 6)])
    before = world.documents.document('note').get().to_dict()
    config = {'configurable': {'user_id': world.uid, 'chat_scope': {'conversation_id': 'note'}}}
    edit: Any = edit_tools.update_conversation
    assert 'conversation_unavailable' in edit.func(title='New', config=config)
    assert world.documents.document('note').get().to_dict() == before


@pytest.mark.parametrize('undo', [False, True])
def test_edit_rechecks_recording_revoked_after_snapshot(world, undo):
    save(world, v3_derived=True, v3_recording_ids=['source'])
    source = world.documents.document('source')
    source.set(recording('source', DAY, 2, claims=[span(8, 14, 'note')], v3_pending=False))
    args = (world.uid, 'conversation', 'note')
    before = chat_edits.snapshot(*args)
    source.update({'send_blocked_spans': [span(0, 6)]})
    with pytest.raises(PermissionError):
        if undo:
            chat_edits.restore(*args, before, {'user_title': 'Old'})
        else:
            chat_edits.apply_update(*args, before, {'user_title': 'New'})
    assert chat_edits.snapshot(*args) == before


def test_legacy_continuity_cannot_replay_unverified_quotes(world):
    user = world.documents.parent
    user.set({'chat_context_generation': 0}, merge=True)
    session = user.collection('chat_sessions').document('session')
    ciphertext = chat_context.encryption.encrypt('{"summary":"Stale"}', world.uid)
    session.set({'id': session.id, 'shaped_context': ciphertext})
    store = chat_context.ChatContextStore(messaging=MessagingStore(firestore_client=get_firestore_client()))
    assert 'summary' not in store.load(world.uid, session.id)


def test_exact_mcp_snippet_uses_only_surviving_speech(world):
    save(world, send_blocked_spans=[span(0, 6)])
    result = transcripts.search_transcripts(
        world.uid, {'conversation_id': 'note', 'query': 'Synthetic', 'timezone': 'UTC'}
    )
    assert 'line 1' in str(result) and 'line 0' not in str(result) and 'Stale' not in str(result)
