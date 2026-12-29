"""A repeated delete that covers more also reaches the sources that the first one has erased. Loopback only."""

import pytest

from database import conversation_tombstones as tombstones
from tests.integration.test_card_delete_atomic_firestore import _mark, _rows  # noqa: F401
from tests.integration.test_owed_source_scope_firestore import (  # noqa: F401
    APP,
    DEVELOPER,
    SOURCES,
    _covers,
    _debts,
    _delete,
    _hold,
    _left,
    _list_elsewhere,
    _run_erasures,
    _run_owed_sources,
    bucket,
    cards,
    merged,
    owner,
    plane,
    route,
)

pytestmark = pytest.mark.integration
REPEATS = pytest.mark.parametrize(
    ('first', 'path', 'scope'),
    [
        (APP, APP, 'everything'),
        (DEVELOPER, APP, 'everything'),
        (APP, DEVELOPER, 'with_memories'),
        (DEVELOPER, DEVELOPER, 'with_memories'),
    ],
)


def _erased(monkeypatch, plane, route, path):  # noqa: F811
    """The first delete, with all its work done: only the conversations went."""
    _delete(route, path, False)
    _run_erasures(monkeypatch, route)
    _covers(plane, 'conversation')
    assert not _debts(plane)


def _nothing_is_left_to_do(monkeypatch, plane, route, path):  # noqa: F811
    marks = {cid: _mark(plane, cid).update_time for cid in ('merged', *SOURCES)}
    _delete(route, path, True, status=404 if path == DEVELOPER else None)
    assert {cid: _mark(plane, cid).update_time for cid in marks} == marks
    assert _run_erasures(monkeypatch, route) == []


@REPEATS
def test_after_the_first_delete_is_done(merged, monkeypatch, route, first, path, scope):  # noqa: F811
    _erased(monkeypatch, merged, route, first)
    _delete(route, path, True)
    assert set(_run_erasures(monkeypatch, route)) == {'erased'}
    _covers(merged, scope)
    _nothing_is_left_to_do(monkeypatch, merged, route, path)


@REPEATS
def test_under_a_hold_the_repeat_waits_for_its_end(merged, monkeypatch, route, first, path, scope):  # noqa: F811
    _erased(monkeypatch, merged, route, first)
    _hold(merged)
    _delete(route, path, True)
    assert set(_run_erasures(monkeypatch, route, passes=1)) == {'held'}
    assert _left(merged, 'action_items') == _left(merged, 'memories') == {*SOURCES, 'neighbour'}
    _hold(merged, active=False)
    assert set(_run_erasures(monkeypatch, route)) == {'erased'}
    _covers(merged, scope)
    _nothing_is_left_to_do(monkeypatch, merged, route, path)


@REPEATS
def test_a_source_that_still_waits_follows_the_repeat(merged, monkeypatch, route, first, path, scope):  # noqa: F811
    other = _list_elsewhere(merged)
    _delete(route, first, False)
    _run_erasures(monkeypatch, route)
    _delete(route, path, True)
    _run_erasures(monkeypatch, route)
    assert _left(merged, 'action_items') == _left(merged, 'memories') == {*SOURCES, 'neighbour'}
    other.delete()
    assert _run_owed_sources(merged, monkeypatch) == len(SOURCES)
    _covers(merged, scope)
    assert not _debts(merged)


def test_all_after_the_memories(merged, monkeypatch, route):  # noqa: F811
    _delete(route, DEVELOPER, True)
    _run_erasures(monkeypatch, route)
    _covers(merged, 'with_memories')
    _delete(route, APP, True)
    assert set(_run_erasures(monkeypatch, route)) == {'erased'}
    _covers(merged, 'everything')


@pytest.mark.parametrize('path, scope', [(APP, 'everything'), (DEVELOPER, 'with_memories')])
def test_a_source_that_another_conversation_took_stays(merged, monkeypatch, route, path, scope):  # noqa: F811
    """A listing that lives on kept it at the first delete, so the repeat must not reach it."""
    _list_elsewhere(merged)
    _delete(route, APP, False)
    _delete(route, path, True)
    _run_erasures(monkeypatch, route)
    assert _left(merged, 'action_items') == _left(merged, 'memories') == {*SOURCES, 'neighbour'}
    assert _left(merged, 'conversations') >= {*SOURCES, 'neighbour'}


@REPEATS
@pytest.mark.parametrize('used', SOURCES)
def test_a_source_in_use_does_not_stop_the_others(merged, monkeypatch, route, first, path, scope, used):  # noqa: F811
    """A living conversation claims one of the recordings: it is left out, and the answer says to ask again."""
    _erased(monkeypatch, merged, route, first)
    rows = _rows(merged)
    rows.document('other').set({'id': 'other', 'status': 'completed'})
    claim = {'conversation_id': 'other', 'start_offset': 0, 'end_offset': 1}
    rows.document(used).set({'id': used, 'recording': True, 'deleted': True, 'claims': [claim]})
    _mark(merged, used).reference.update({tombstones.UNUSED_RECORDING: True})
    for _ in range(2):
        _delete(route, path, True, status=503)
    said = {cid: _mark(merged, cid).to_dict()[tombstones.DELETE_SCOPE] for cid in ('merged', *SOURCES)}
    assert said == {**dict.fromkeys(said, scope), used: 'conversation'}

    for cid in ('other', used):
        rows.document(cid).delete()
    _delete(route, path, True)
    assert set(_run_erasures(monkeypatch, route)) == {'erased'}
    _covers(merged, scope)
    _nothing_is_left_to_do(monkeypatch, merged, route, path)
