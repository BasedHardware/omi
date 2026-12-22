"""Exercise the authenticated folder list's conversation read projection."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import FailedPrecondition

from database import conversations
from routers import folders
from utils import encryption


def test_folder_list_hydrates_its_owners_conversation():
    owner = 'test-folder-owner'
    segment = {'text': 'An example transcript', 'start': 0, 'end': 1, 'is_user': True}
    row = {
        'id': 'conversation',
        'created_at': '2026-12-10T00:00:00Z',
        'started_at': None,
        'finished_at': None,
        'structured': {'title': 'Example conversation'},
        'data_protection_level': 'enhanced',
        'transcript_segments': encryption.encrypt(json.dumps([segment]), owner),
    }
    app = FastAPI()
    app.include_router(folders.router)
    app.dependency_overrides[folders.auth.get_current_user_uid] = lambda: owner

    with (
        patch.object(folders.folders_db, 'get_folder', return_value={'id': 'work'}),
        patch.object(folders.folders_db, 'get_conversations_in_folder', return_value=[row]) as read,
        TestClient(app) as client,
    ):
        response = client.get('/v1/folders/work/conversations')

    assert response.status_code == 200
    [conversation] = response.json()
    assert conversation['id'] == row['id']
    assert conversation['transcript_segments'][0]['text'] == segment['text']
    read.assert_called_once_with(owner, 'work', limit=100, offset=0, include_discarded=False)


@pytest.mark.parametrize('chosen_folder', ['personal', None])
def test_automatic_assignment_preserves_explicit_folder_choices(monkeypatch, chosen_folder):
    client = MagicMock()
    ref = client.collection.return_value.document.return_value.collection.return_value.document.return_value
    ref.get.return_value.to_dict.return_value = {'folder_id': chosen_folder, 'folder_user_set': True}
    monkeypatch.setattr(conversations, 'db', client)

    result = conversations.update_conversation(
        'owner', 'conversation', {'folder_id': 'work'}, only_if_folder_unassigned=True
    )

    assert result is False
    ref.update.assert_not_called()


def test_automatic_assignment_rechecks_folder_after_document_changes(monkeypatch):
    client = MagicMock()
    ref = client.collection.return_value.document.return_value.collection.return_value.document.return_value
    ref.get.side_effect = [
        SimpleNamespace(exists=True, update_time=1, to_dict=lambda: {'folder_id': None}),
        SimpleNamespace(exists=True, update_time=2, to_dict=lambda: {'folder_id': 'personal', 'folder_user_set': True}),
    ]
    ref.update.side_effect = FailedPrecondition('document changed')
    monkeypatch.setattr(conversations, 'db', client)
    monkeypatch.setattr(conversations, 'get_firestore_client', lambda: client)

    result = conversations.update_conversation(
        'owner', 'conversation', {'folder_id': 'work'}, only_if_folder_unassigned=True
    )

    assert result is False
    assert ref.get.call_count == 2
    client.write_option.assert_called_once_with(last_update_time=1)
    ref.update.assert_called_once_with({'folder_id': 'work'}, option=client.write_option.return_value)
