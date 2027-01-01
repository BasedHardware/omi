"""Check the conversation's current visibility before returning linked items."""

from unittest.mock import MagicMock
import pytest

from database import conversation_markers as markers
from routers import pending_work as pending


@pytest.mark.parametrize('failure', [True, False])
@pytest.mark.parametrize('attention', [True, False])
def test_processing(monkeypatch, failure, attention):
    check = MagicMock(side_effect=markers.MarkerReadUnavailable()) if failure else MagicMock(return_value={'c'})
    monkeypatch.setattr(markers, 'deleted_ids', check)
    monkeypatch.setattr(pending.store, 'list_items', lambda *args, **kwargs: [{'conversation_id': 'c', 'seen': False}])
    monkeypatch.setattr(pending.store, 'pending_conversations', lambda uid: [{'conversation_ids': ['c']}])
    monkeypatch.setattr(pending, 'ownership_enabled', lambda uid: False)
    monkeypatch.setattr(pending.sync_jobs, 'pending_sync_jobs', lambda uid: [{'conversation_ids': []}])
    page = pending.attention_items('u') if attention else pending.pending_work('u')
    assert page['items'] == ([] if attention else [{'conversation_ids': []}])
    assert ('incomplete' in page) is failure
    check.assert_called_once()


@pytest.mark.parametrize('failure', [False, True])
def test_progress(monkeypatch, failure):
    check = (
        MagicMock(side_effect=markers.PartialMarkerCheck({'a'}, set())) if failure else MagicMock(return_value={'b'})
    )
    monkeypatch.setattr(markers, 'deleted_ids', check)
    monkeypatch.setattr(pending.store, 'list_items', lambda *args, **kwargs: [])
    monkeypatch.setattr(pending.store, 'pending_conversations', lambda uid: [])
    monkeypatch.setattr(pending, 'ownership_enabled', lambda uid: False)
    job = {'kind': 'sync_job', 'conversation_ids': ['a', 'b']}
    monkeypatch.setattr(pending.sync_jobs, 'pending_sync_jobs', lambda uid: [job])
    response = pending.Response()
    result = pending.pending_work('u', response=response)
    assert response.headers.get('Cache-Control') == ('no-store' if failure else None)
    assert result['items'] == ([] if failure else [{'kind': 'sync_job', 'conversation_ids': ['a']}])
    assert ('incomplete' in result) is failure


def test_check_deadline(monkeypatch):

    calls = []

    def check(uid, ids, **kwargs):
        calls.append(kwargs['budget'].remaining_seconds)
        raise markers.MarkerReadUnavailable()

    monkeypatch.setattr(markers, 'deleted_ids', check)
    monkeypatch.setattr(
        pending.store, 'list_items', lambda uid: [{'conversation_id': str(i), 'seen': False} for i in range(91)]
    )
    response = pending.Response()
    assert pending.attention_items('u', response)['incomplete']
    assert response.headers['Cache-Control'] == 'no-store'
    assert len(calls) == 1 and 0 < calls[0] <= 4
