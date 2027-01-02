"""Rendered responses over real loopback documents. No outbound delivery."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from database import conversation_sources, conversation_tombstones
from database._client import get_firestore_client
from models.conversation import Conversation
from routers import developer, folders, screen_frames, speaker_tag_prompts
from tests.integration.test_manual_merge_speech_firestore import run_merge, seed
from tests.integration.test_merge_own_audio_firestore import world as world
from tests.integration.test_recording_intervals_emulator import DAY, LIVE_LINE, exported, recording, span
from tests.integration.test_search_chat_disclosure_firestore import save
from utils import app_integrations, webhooks
from utils.conversations import outgoing
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import action_items, conversations, other


@pytest.fixture
def api(world, monkeypatch):
    app = FastAPI()
    app.include_router(folders.router)
    app.include_router(developer.router)
    app.dependency_overrides[folders.auth.get_current_user_uid] = lambda: world.uid
    app.dependency_overrides[developer.get_auth_with_conversation_detail_read] = lambda: SimpleNamespace(uid=world.uid)
    monkeypatch.setattr(developer, '_audit_developer_read', Mock())
    monkeypatch.setattr(folders.folders_db, 'get_folder', lambda *_: True)
    with TestClient(app) as client:
        yield client


def page(api):
    response = api.get('/v1/folders/sample/conversations')
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize('field', ['deleted_spans', 'send_blocked_spans'])
def test_folder_and_move_never_return_original(world, api, monkeypatch, field):
    save(world, folder_id='sample')
    assert 'Stale heading' in str(page(api))
    world.documents.document('note').update({field: [span(0, 6)]})
    result = page(api)
    assert 'line 1' in str(result) and 'line 0' not in str(result) and 'Stale' not in str(result)
    monkeypatch.setattr(folders.folders_db, 'move_conversation_to_folder', lambda *_: True)
    moved = api.patch('/v1/conversations/note/folder', json={'folder_id': 'sample'})
    assert moved.status_code == 200
    assert 'line 1' in moved.text and 'Stale' not in moved.text and 'line 0' not in moved.text


@pytest.mark.parametrize(
    'field',
    [
        'is_deleted',
        'v3_owner_deleted',
        'v3_recording_text_erased',
        'v3_text_erased',
        'v3_audio_erased',
        'pre_pairing_quarantined',
        'marker',
    ],
)
@pytest.mark.parametrize('surface', ['developer', 'mcp', 'folder', 'webhook', 'app', 'export'])
def test_revoked_speech(world, api, monkeypatch, field, surface):
    held = Conversation.model_validate(save(world, folder_id='sample'))
    if field == 'marker':
        conversation_tombstones.record_deletion(world.uid, 'note')
    else:
        world.documents.document('note').update({field: True})
    if surface == 'developer':
        assert api.get('/v1/dev/user/conversations/note').status_code == 404
    elif surface == 'mcp':
        with pytest.raises(ToolExecutionError) as missing:
            conversations.get_conversation_by_id(world.uid, {'conversation_id': 'note', 'summary_only': True})
        assert missing.value.code == -32001
    elif surface == 'folder':
        assert page(api) == []
    elif surface == 'webhook':
        monkeypatch.setattr(webhooks, 'populate_speaker_names', Mock())
        monkeypatch.setattr(webhooks, 'populate_folder_names', Mock())
        with pytest.raises(webhooks._SourceRemoved):
            webhooks._build_conversation_webhook_payload_sync(world.uid, held)
    elif surface == 'app':
        sent = outgoing.as_sent(world.uid, held)
        assert not sent or 'Stale' not in str(app_integrations._delivery_payload(sent))
    else:
        assert 'note' not in exported(world.uid, monkeypatch)


def test_folder_mixed_merge(world, api):
    seed(world)
    cid = run_merge(world, ('plain', 'card'))
    world.documents.document(cid).update({'folder_id': 'sample'})
    assert 'line plain' in str(page(api))
    conversation_tombstones.record_deletion(world.uid, 'plain')
    result = str(page(api))
    assert 'line card' in result and 'line plain' not in result


def test_folder_second_copy(world, api):
    world.documents.parent.collection('deleted_conversations').document('part').set({'erases_voice_samples': True})
    original = recording('original', DAY, 1, deleted_spans=[span(0, 6)])
    original['transcript_segments'][0].update(text=LIVE_LINE, speaker_id_scope='socket:0')
    world.documents.document('original').set(original)
    row = save(world, folder_id='sample')
    row['transcript_segments'][0].update(text=LIVE_LINE, speaker_id_scope='sync:wal')
    world.documents.document('note').set(row)
    result = str(page(api))
    assert LIVE_LINE not in result and 'Stale' not in result and 'line 1' in result


@pytest.mark.parametrize('field', ['deleted_spans', 'send_blocked_spans', 'is_locked', 'v3_owner_deleted'])
def test_mcp_task_search(world, monkeypatch, field):
    save(world)
    task = {'conversation_id': 'note', 'description': 'Stale task'}
    monkeypatch.setattr(action_items.mcp_action_items, 'search_action_items', lambda *a, **kw: [task])
    monkeypatch.setattr(action_items, 'pinecone_enabled', lambda: False)

    def read():
        return action_items.search_action_items(world.uid, {'query': 'task'})['action_items']

    assert read() == [task]
    world.documents.document('note').update({field: [span(0, 6)] if field.endswith('spans') else True})
    assert read() == []


@pytest.mark.parametrize('kind', ['memory', 'summary'])
def test_derived_records(world, kind):
    save(world)
    row = (
        {'conversation_refs': [{'id': 'note'}], 'overview': 'Stale'}
        if kind == 'summary'
        else {'conversation_id': 'note', 'content': 'Stale'}
    )

    def read():
        return conversation_sources.visible_records(
            world.uid, [row], client=get_firestore_client(), summaries=kind == 'summary'
        )

    assert read() == [row]
    world.documents.document('note').update({'send_blocked_spans': [span(0, 6)]})
    assert read() == []


@pytest.mark.parametrize('surface', ['screenshots', 'clip', 'people', 'developer', 'mcp'])
def test_cached_material(world, api, monkeypatch, surface):
    save(world)
    if surface == 'people':
        person = {'speech_sample_source': {'conversation_id': 'note'}, 'speech_sample_transcripts': ['Stale quote']}
        monkeypatch.setattr(other.users_db, 'get_people', lambda _: [person])
        assert 'Stale quote' in str(other.get_people(world.uid, {}))
    world.documents.document('note').update({'send_blocked_spans': [span(0, 6)]})
    if surface == 'screenshots':
        monkeypatch.setattr(screen_frames, 'submit_with_context', Mock())
        monkeypatch.setattr(screen_frames.users_db, 'get_meeting_note_screenshots_enabled', lambda _: True)
        build = Mock(return_value=screen_frames.EMPTY_FRAME_SET.model_copy(update={'revision': 1}))
        monkeypatch.setattr(screen_frames.enforcement, 'build_frame_set_response', build)
        assert screen_frames.get_conversation_screenshots('note', world.uid).revision == 0
        build.assert_not_called()
    elif surface == 'clip':

        monkeypatch.setattr(speaker_tag_prompts, 'prompt_window_covered', lambda *_: True)
        clip = Mock(return_value=b'')
        monkeypatch.setattr(speaker_tag_prompts, 'conversation_clip_pcm', clip)
        with pytest.raises(HTTPException) as hidden:
            speaker_tag_prompts.get_speaker_tag_prompt_clip('note', 0, 1, None, None, world.uid)
        assert hidden.value.status_code == 404
        clip.assert_not_called()
    elif surface == 'people':
        assert 'Stale quote' not in str(other.get_people(world.uid, {}))
    elif surface == 'developer':
        result = api.get('/v1/dev/user/conversations/note')
        assert result.status_code == 200 and 'Stale' not in result.text
    else:
        result = conversations.get_conversation_by_id(world.uid, {'conversation_id': 'note', 'summary_only': True})
        assert 'Stale' not in str(result)
