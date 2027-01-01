"""Exercise reader output and retry contracts with synthetic rows."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import conversation_sources
from database.conversation_markers import ConversationMarkersUnavailable
from routers import developer, folders
from utils.conversations import media_disclosure


def test_developer_retry(monkeypatch):
    app = FastAPI()
    app.include_router(developer.router)
    app.dependency_overrides[developer.get_auth_with_conversation_detail_read] = lambda: SimpleNamespace(uid='owner')
    monkeypatch.setattr(developer, '_audit_developer_read', Mock())
    monkeypatch.setattr(developer.conversations_db, 'get_conversation', Mock(return_value={'id': 'note'}))
    monkeypatch.setattr(media_disclosure, 'visible_cards', Mock(side_effect=media_disclosure.CardUnreadable))
    with TestClient(app, raise_server_exceptions=False) as client:
        result = client.get('/v1/dev/user/conversations/note')
    assert result.status_code == 503 and result.headers['Retry-After']


@pytest.mark.parametrize('mode', ['ordinary', 'erased', 'retry'])
def test_folder_response(monkeypatch, mode):
    app = FastAPI()
    app.include_router(folders.router)
    app.dependency_overrides[folders.auth.get_current_user_uid] = lambda: 'owner'
    row = dict(
        id='note',
        started_at=None,
        finished_at=None,
        created_at='2026-01-01T00:00:00Z',
        structured={'title': 'Example'},
        transcript_segments=[],
    )
    if mode == 'erased':
        row['is_deleted'] = True
    if mode == 'retry':
        row['v3_recording_ids'] = ['source']
    monkeypatch.setattr(folders.folders_db, 'get_folder', Mock(return_value=True))
    monkeypatch.setattr(folders.folders_db, 'get_conversations_in_folder', Mock(return_value=[row]))
    read = Mock(side_effect=media_disclosure.CardUnreadable)
    monkeypatch.setattr(media_disclosure, 'get_firestore_client', read)
    with TestClient(app, raise_server_exceptions=False) as client:
        result = client.get('/v1/folders/sample/conversations')
    if mode == 'retry':
        assert result.status_code == 503 and result.headers['Retry-After']
    else:
        read.assert_not_called()
        assert result.status_code == 200
        if mode == 'ordinary':
            assert result.json()[0]['structured']['title'] == 'Example'
        else:
            assert result.json() == []


def test_linked_batch_requires_an_answer_for_each_reference():

    client = Mock()
    client.get_all.return_value = [SimpleNamespace(id='first', exists=False)]
    with pytest.raises(ConversationMarkersUnavailable):
        conversation_sources.withheld_sources('owner', {'first', 'second'}, client=client)
    assert client.get_all.call_count == 1


def test_unlinked_records_make_no_source_reads():

    client = Mock()
    rows = [{'content': 'manual'}]
    assert conversation_sources.visible_records('owner', rows, client=client) is rows
    client.collection.assert_not_called()


@pytest.mark.parametrize('absent', ['missing', 'shredded'])
def test_verified_listing_omits_missing_transcript(monkeypatch, absent):
    from database import conversations, transcript_pointer

    row = {'id': 'note'}
    if absent == 'shredded':
        row['transcript_segments'] = {'storage': 'gcs'}
        monkeypatch.setattr(
            transcript_pointer, 'resolve_pointer', Mock(side_effect=transcript_pointer.TranscriptShredded)
        )
    assert conversations.prepare_listed_conversation(row, 'owner', verify_source=True) is None
    empty = {'id': 'silent', 'transcript_segments': []}
    assert conversations.prepare_listed_conversation(empty, 'owner', verify_source=True) is not None


def test_person_quotes_preserve_cap():
    from utils.mcp_data import clean_person

    samples = [str(i) for i in range(7)]
    assert (
        clean_person({'speech_sample_transcripts': samples}, allow_sample=True)['speech_sample_transcripts']
        == samples[:5]
    )


def test_person_source_check_retries_on_firestore_outage(monkeypatch):
    from database import _client
    from google.api_core.exceptions import ServiceUnavailable
    from utils.mcp_server.errors import ToolExecutionError
    from utils.mcp_server.handlers import other

    monkeypatch.setattr(other.users_db, 'get_people', lambda uid: [{'speech_sample_transcripts': ['a', 'b']}])
    monkeypatch.setattr(_client, 'get_firestore_client', Mock(side_effect=ServiceUnavailable('offline')))
    with pytest.raises(ToolExecutionError) as error:
        other.get_people('owner', {})
    assert error.value.http_status == 503
