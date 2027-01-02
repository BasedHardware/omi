"""Check the conversation's current visibility before returning linked items."""

from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import ServiceUnavailable

from database import conversation_markers
from tests.unit.test_episode_composer_default_context import store, UID, MEMBERS, budget, populate, sources, context
from tests.unit.test_historical_summary_open import Gates, _row, _refusal
from utils.conversations import layer


class Markers:
    def __init__(self, *ids, down=False):
        self.ids, self.down, self.asked = set(ids), down, []

    def collection(self, *_):
        return self

    def document(self, key):
        return NS(id=key, collection=self.collection)

    def get_all(self, refs, **_):
        self.asked.append([ref.id for ref in refs])
        if self.down:
            raise ServiceUnavailable('down')
        return [NS(id=ref.id, exists=ref.id in self.ids) for ref in refs]

    def select(self, fields):
        return self

    def limit(self, n):
        return self

    def where(self, *, filter):
        self.asked.append([ref.id for ref in filter.value])
        return self

    def stream(self, **kwargs):
        return [NS(id=key) for key in self.ids]


@pytest.mark.parametrize(
    'stored,marker,asked',
    [
        ('c1', None, ['c1']),
        ('c1', 'c1', ['c1']),
        ('former', 'c1', ['c1', 'former']),
        ('former', 'former', ['c1', 'former']),
        (None, 'c1', ['c1']),
        ('a/b', None, ['c1']),
        (7, None, ['c1']),
    ],
)
def test_current_visibility_for_both_ids(stored, marker, asked):
    markers = Markers(*filter(None, [marker]))
    row = {'id': stored, 'title': 'Camping'}
    found = layer.read_live_product(lambda uid, cid, **_: row, 'owner', 'c1', firestore_client=markers)
    assert found == (None if marker else row)
    assert markers.asked == [asked]


def test_an_unanswered_check_is_an_error_and_not_an_answer():
    markers = Markers(down=True)
    with pytest.raises(conversation_markers.ConversationMarkersUnavailable):
        layer.read_live_product(lambda *args, **kwargs: {'id': 'c'}, 'u', 'c', firestore_client=markers)
    assert markers.asked == [['c'], ['c']]


def test_a_projection_also_asks_for_the_stored_id():
    reader = MagicMock(return_value={'id': 'other'})
    assert layer.read_live_product(reader, 'u', 'c', field_paths=['title'], firestore_client=Markers('other')) is None
    assert {'id', 'deleted', 'title'} <= set(reader.call_args.kwargs['field_paths'])


def test_historical_retry(monkeypatch):
    gates = Gates(monkeypatch, _row())
    monkeypatch.setattr(
        conversation_markers, 'deleted_ids', MagicMock(side_effect=conversation_markers.MarkerReadUnavailable())
    )
    error = _refusal()
    assert error.status_code == 503 and error.detail['code'] == 'historical_summary_retry'
    assert not gates.reserved


def test_prior_retry_scope(store, monkeypatch):
    client, rows, _ = store
    populate(rows)
    down = MagicMock(side_effect=conversation_markers.MarkerReadUnavailable())

    def check(uid, ids, **kwargs):
        if 'merged' in kwargs:
            return set()
        return down(uid, ids, **kwargs)

    monkeypatch.setattr(conversation_markers, 'deleted_ids', check)
    monkeypatch.setattr(sources, 'get_firestore_client', lambda: client)
    sections = context.collect(UID, MEMBERS, budget(), sources=sources)
    assert down.call_count == 1
    assert set(context.HEADINGS) - set(sections) == {context.HEADINGS[2]}


def test_open_actions(store, monkeypatch):
    client, rows, _ = store
    populate(rows)
    check = MagicMock(side_effect=lambda uid, ids, **kwargs: set(ids) & {'previous'})
    monkeypatch.setattr(conversation_markers, 'deleted_ids', check)
    assert (
        sources.actions(
            UID, ['p1'], [{'name': 'Avery'}], [{'conversation_id': 'previous'}], budget(), firestore_client=client
        )
        == []
    )
    check.assert_called_once()
    assert callable(check.call_args.kwargs['reserve'])


def test_prior(store, monkeypatch):
    client, rows, _ = store
    populate(rows)
    monkeypatch.setattr(conversation_markers, 'deleted_ids', lambda uid, ids, **kwargs: set(ids) & {'previous'})
    assert sources.prior(UID, MEMBERS, ['p1'], budget(), firestore_client=client) == []
