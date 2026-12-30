"""A task kept without its conversation stands alone."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from database import action_item_refresh as refresh
from utils.action_item_visibility import task_sources, task_visible


@pytest.mark.parametrize('path', ['undo', 'carry'])
def test_a_detached_task_names_no_conversation(monkeypatch, path):
    row = {'conversation_id': 'c', 'provenance': [{'kind': 'conversation', 'id': 'c'}], 'description': 'Task'}
    snapshot = MagicMock(id='t', exists=True)
    snapshot.to_dict.return_value = row
    snapshot.reference.id = 't'
    snapshot.reference.get.return_value = snapshot
    writes = []

    class Store:
        def __init__(self, uid, firestore_client=None):
            pass

        def run(self, body, **kwargs):
            stage = lambda kind, key, patch=None: writes.append((kind, key, patch))
            return body(SimpleNamespace(transaction=MagicMock(), action_items=SimpleNamespace(stage_write=stage)))

    client = MagicMock()
    tasks = client.collection.return_value.document.return_value.collection.return_value.where.return_value
    tasks.stream.return_value = tasks.select.return_value.stream.return_value = [snapshot]
    client.collection.return_value.document.return_value.collection.return_value.document.return_value.get.return_value = MagicMock(
        exists=False, **{'to_dict.return_value': {}}
    )
    monkeypatch.setattr(refresh, 'FirestoreSpaceStore', Store)
    monkeypatch.setattr(refresh, '_nobody_touched', lambda *args: False)
    monkeypatch.setattr(refresh, '_survivor', lambda *args: (MagicMock(), {}))
    monkeypatch.setattr(refresh, 'bump_action_items_list_version', lambda uid: None)
    if path == 'undo':
        refresh.undo_merge('u', 'c', from_deleted=lambda task: False, firestore_client=client)
    else:
        refresh.carry_touched('u', 'c', 'd', firestore_client=client)
    assert [write[:2] for write in writes] == [('update', 't')]
    kept = {**row, **writes[0][2]}
    assert not list(task_sources(kept)) and task_visible(kept, {'c'}, set())
