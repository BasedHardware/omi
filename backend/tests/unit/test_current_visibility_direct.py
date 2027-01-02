"""Check the conversation's current visibility before returning linked items."""

from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from database import conversation_markers as markers, conversation_mutations, folders
from routers import users
from services import conversation_frame_evidence as frames
from tests.unit import test_conversation_sync_mutations as sync
from tests.unit.test_historical_summary_open import _row
from utils.conversations import historical_summary


@pytest.fixture
def checked(monkeypatch):
    def check(uid, ids, **kwargs):
        return set(ids) & {'c'}

    monkeypatch.setattr(markers, 'deleted_ids', check)


def test_photo(checked, monkeypatch):
    monkeypatch.setattr(frames.conversations_db, 'get_conversation', lambda *args: {'id': 'c'})
    monkeypatch.setattr(
        frames.conversations_db,
        'get_conversation_photos',
        lambda *args, include_pixels=True: [{'id': 'p', 'storage_id': 's'}],
    )
    monkeypatch.setattr(frames, 'download_frame_request_pixels', lambda *args: b'photo')
    with pytest.raises(KeyError):
        frames.read_conversation_frame('u', 'c', 'p')


@pytest.mark.parametrize('failure', [False, True])
def test_followup(checked, monkeypatch, failure):
    monkeypatch.setattr(users, 'get_conversation', lambda *args: {'id': 'c'})
    monkeypatch.setattr(users, 'deserialize_conversation', lambda row: pytest.fail('unexpected model input'))
    if failure:
        monkeypatch.setattr(markers, 'deleted_ids', MagicMock(side_effect=markers.MarkerReadUnavailable()))
    with pytest.raises(HTTPException) as result:
        users.delete_followup_question_endpoint('c', 'u')
    assert result.value.status_code == (503 if failure else 404)


def test_historical(checked, monkeypatch):
    monkeypatch.setattr(
        historical_summary.conversations_db,
        'get_conversation',
        lambda *args, **kwargs: _row(id='c', structured={'overview': 'ok'}),
    )
    monkeypatch.setattr(historical_summary.history_gate, 'hides', lambda *args: False)
    with pytest.raises(HTTPException) as result:
        historical_summary.open_summary('u', 'c')
    assert result.value.status_code == 404


def test_folder(monkeypatch):
    tx = MagicMock()
    client = MagicMock()
    doc = (
        client.collection.return_value.document.return_value.collection.return_value.document.return_value.get.return_value
    )
    doc.id = 'c'
    doc.to_dict.return_value = {'id': 'c', 'discarded': True}
    client.get_all.side_effect = [[doc], [MagicMock(id='c', exists=True)]]
    repo = folders.FirestoreFolders('u', firestore_client=client, transaction=tx)
    assert not repo.move_conversation('c', None)
    tx.update.assert_not_called()


def test_mutation_replay(monkeypatch, checked):
    monkeypatch.setattr(conversation_mutations.firestore, 'transactional', lambda fn: fn)
    db = sync._Firestore(sync._conversation())
    monkeypatch.setattr(markers, 'deleted_in', lambda *args: False)
    sync._apply(db)
    monkeypatch.setattr(markers, 'deleted_in', lambda *args: True)
    with pytest.raises(conversation_mutations.ConversationMutationNotFoundError):
        sync._apply(db)
    assert not db.transactions[-1].write_paths
