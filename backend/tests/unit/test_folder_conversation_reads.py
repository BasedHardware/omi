"""Automatic folder assignment respects user choices."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import FailedPrecondition

from database import conversations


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
