"""Check the conversation's current visibility before returning linked items."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from database import conversation_markers as markers, workstreams


@pytest.fixture(autouse=True)
def checked(monkeypatch):
    monkeypatch.setattr(markers, 'deleted_ids', lambda uid, ids, **kwargs: set(ids) & {'c'})


@pytest.mark.parametrize('goal', [True, False])
def test_detail(monkeypatch, goal):
    client = MagicMock()
    doc = MagicMock(id='t')
    doc.to_dict.return_value = {'provenance': [{'kind': 'conversation', 'id': 'c'}]}
    client.collection.return_value.document.return_value.collection.return_value.where.return_value.stream.return_value = [
        doc
    ]
    monkeypatch.setattr(workstreams, 'parse_snapshots', lambda cls, rows, **kwargs: list(rows))
    monkeypatch.setattr(workstreams, 'get_workstream', lambda *args, **kwargs: MagicMock(latest_event_sequence=1))
    monkeypatch.setattr(workstreams, 'list_workstream_events', lambda *args, **kwargs: [])
    monkeypatch.setattr(workstreams, 'WorkstreamDetailProjection', SimpleNamespace)
    monkeypatch.setattr(workstreams, 'GoalDetailProjection', SimpleNamespace)
    monkeypatch.setattr(workstreams, 'goals_db', MagicMock())
    monkeypatch.setattr(workstreams, 'GoalResponse', MagicMock())
    monkeypatch.setattr(workstreams, 'list_workstreams_for_goal', MagicMock())
    get = workstreams.get_goal_detail if goal else workstreams.get_workstream_detail
    event = MagicMock()
    event.model_dump.return_value = {'evidence_refs': [{'kind': 'conversation', 'id': 'c'}]}
    workstreams.goals_db.list_goal_progress_events.return_value = [event]
    monkeypatch.setattr(workstreams, 'list_workstream_events', lambda *a, **kw: [event])
    check = MagicMock(side_effect=lambda uid, ids, **kwargs: set(ids) & {'c'})
    monkeypatch.setattr(markers, 'deleted_ids', check)
    detail = get('u', 'g', firestore_client=client)
    assert detail.tasks == []
    assert (detail.progress_events if goal else detail.recent_events) == []
    check.assert_called_once()
    check.side_effect = markers.MarkerReadUnavailable()
    partial = get('u', 'g', firestore_client=client)
    assert partial.incomplete and not partial.tasks
    assert not (partial.progress_events if goal else partial.recent_events)
