"""Check the conversation's current visibility before returning linked items."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from database import conversation_markers as markers, task_intelligence_control
from models.action_item import EvidenceRef
from utils import review
from utils.task_intelligence import chat_first_eligibility
from tests.unit.test_staged_tasks_review_controls import _candidate


@pytest.fixture
def suggestion(monkeypatch, intact_conversation_sources):
    """One pending suggestion, and nothing else to review."""
    candidate = _candidate('t')
    monkeypatch.setattr(review.speakers, 'get_prompts', lambda uid: SimpleNamespace(prompts=[]))
    monkeypatch.setattr(review, 'dream_visible', lambda uid: False)
    monkeypatch.setattr(review.store, 'list_proposals', lambda uid: [])
    monkeypatch.setattr(task_intelligence_control, 'get_task_workflow_control', MagicMock())
    monkeypatch.setattr(chat_first_eligibility, 'resolve_task_intelligence_for_user', MagicMock())
    monkeypatch.setattr(review.candidates, 'list_candidates', lambda *args, **kwargs: [candidate])
    monkeypatch.setattr(review.candidates, 'candidate_has_lapsed', lambda *args, **kwargs: False)
    return candidate


@pytest.mark.parametrize(
    'marked, merged, quoted',
    [((), (), ['c', 'd']), ('c', (), ['d']), ('cd', 'd', []), ('cd', (), None)],
)
def test_a_remaining_source_keeps_the_suggestion(monkeypatch, suggestion, marked, merged, quoted):
    suggestion.evidence_refs = [EvidenceRef(kind='conversation', id=key, scope='canonical') for key in 'cd']
    monkeypatch.setattr(review, '_task_item', lambda uid, item, status: [ref.id for ref in item.evidence_refs])
    found = merged

    def visibility(uid, keys, *, merged):
        assert set(keys) == {'c', 'd'}
        merged.update(found)
        return set(marked), set()

    monkeypatch.setattr(markers, 'list_visibility', visibility)
    assert [item for item, _, _ in review._sources('u')] == ([] if quoted is None else [quoted])


@pytest.mark.parametrize('failure', [True, False])
def test_task_review(monkeypatch, suggestion, failure):
    suggestion.evidence_refs = [EvidenceRef(kind='conversation', id='c', scope='canonical')]
    monkeypatch.setattr(review.store, 'remaining_today', lambda uid: 3)
    monkeypatch.setattr(review, '_task_item', lambda *args: pytest.fail('unexpected projection'))
    check = MagicMock(side_effect=markers.MarkerReadUnavailable()) if failure else MagicMock(return_value={'c'})
    monkeypatch.setattr(markers, 'deleted_ids', check)
    result = review.get_items('u').model_dump()
    assert result == {'items': [], 'remaining_today': 3, **({'incomplete': True} if failure else {})}
    check.assert_called_once()


@pytest.mark.parametrize('version', [1, 2])
def test_review_headers(monkeypatch, version):
    from routers import review as routes

    model = review.ReviewItemsResponse if version == 1 else review.ReviewItemsResponseV2
    endpoint = routes.get_review_items if version == 1 else routes.get_review_items_v2
    page = model(items=[], remaining_today=3, incomplete=True)
    monkeypatch.setattr(review, 'get_items', lambda *args, **kwargs: page)
    response = routes.Response()
    assert endpoint(response=response, uid='u').model_dump()['incomplete'] is True
    assert response.headers['Cache-Control'] == 'no-store'


@pytest.mark.parametrize('withheld', ['first', 'second'])
def test_review_primary_evidence(monkeypatch, suggestion, withheld):
    suggestion.evidence_refs = [
        EvidenceRef(kind='conversation', id=key, scope='canonical') for key in ('first', 'second')
    ]
    monkeypatch.setattr(markers, 'list_visibility', lambda *args, **kw: (set(), set()))
    monkeypatch.setattr(review.conversation_sources, 'withheld_sources', lambda *args, **kw: {withheld})
    monkeypatch.setattr(review, '_task_item', lambda uid, item, status: [ref.id for ref in item.evidence_refs])
    assert [item for item, _, _ in review._sources('u')] == ([] if withheld == 'first' else [['first']])
