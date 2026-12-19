"""Router pagination uses one database call with a one-row lookahead."""

from unittest.mock import ANY, patch

import pytest

import routers.action_items as action_items_router
from utils.observability.firestore_request_reads import (
    ReadComponent,
    RequestReadTrace,
    bind_request_read_trace,
    read_component,
    reset_request_read_trace,
    trace_request_reads,
)


@pytest.fixture(autouse=True)
def _disable_list_cache(monkeypatch):
    """Keep the one-row-lookahead contract on its uncached database path.

    The response-cache contract is covered by test_action_items_list_read_cost;
    this module must exercise the database query for every parametrized page.
    """
    monkeypatch.setattr(action_items_router, 'list_cache_ttl_seconds', lambda: 0)


def _item(item_id: str, *, locked: bool = False, description: str = 'Do a thing') -> dict:
    return {
        'id': item_id,
        'description': description,
        'completed': False,
        'is_locked': locked,
    }


def _call(*, limit: int = 2, offset: int = 0, conversation_id=None, completed=None):
    return action_items_router.get_action_items(
        limit=limit,
        offset=offset,
        completed=completed,
        conversation_id=conversation_id,
        start_date=None,
        end_date=None,
        due_start_date=None,
        due_end_date=None,
        uid='user-1',
    )


@pytest.mark.parametrize(
    ('rows', 'expected_ids', 'expected_has_more'),
    [
        ([_item('one'), _item('two'), _item('three')], ['one', 'two'], True),
        ([_item('one'), _item('two')], ['one', 'two'], False),
        ([_item('one')], ['one'], False),
    ],
)
def test_page_uses_one_row_lookahead(rows, expected_ids, expected_has_more):
    with patch.object(action_items_router.action_items_db, 'get_action_items', return_value=rows) as get_items:
        response = _call(limit=2, offset=7)

    get_items.assert_called_once_with(
        uid='user-1',
        conversation_id=None,
        completed=None,
        start_date=None,
        end_date=None,
        due_start_date=None,
        due_end_date=None,
        limit=3,
        offset=7,
        budget=ANY,
        probe_filtered_legacy=False,
    )
    assert [item.id for item in response['action_items']] == expected_ids
    assert response['has_more'] is expected_has_more


def test_lookahead_row_is_trimmed_before_locked_item_redaction():
    extra_description = 'x' * 80
    rows = [_item('one'), _item('two'), _item('lookahead', locked=True, description=extra_description)]

    with patch.object(action_items_router.action_items_db, 'get_action_items', return_value=rows):
        response = _call(limit=2)

    assert [item.id for item in response['action_items']] == ['one', 'two']
    assert response['has_more'] is True
    assert rows[2]['description'] == extra_description


@pytest.mark.parametrize(
    ('percent', 'conversation_id', 'completed', 'expected'),
    [(0, 'c', None, False), (100, 'c', None, True), (100, None, None, False), (100, 'c', False, False)],
)
def test_filtered_probe_is_app_list_opt_in(monkeypatch, percent, conversation_id, completed, expected):
    monkeypatch.setenv('FIRESTORE_READ_LEVERS', '{"action_items_filtered_legacy_probe":%d}' % percent)
    with patch.object(action_items_router.action_items_db, 'get_action_items', return_value=[]) as get_items:
        _call(conversation_id=conversation_id, completed=completed)
    assert get_items.call_args.kwargs['probe_filtered_legacy'] is expected


def test_list_logs_component_counts_and_restores_trace(caplog):
    def read(**kwargs):
        with read_component(ReadComponent.LEGACY):
            trace_request_reads(9)
        with read_component(ReadComponent.COUNT):
            trace_request_reads(2)
        return []

    outer = RequestReadTrace()
    token = bind_request_read_trace(outer)
    try:
        with patch.object(action_items_router.action_items_db, 'get_action_items', side_effect=read):
            with caplog.at_level('INFO', logger=action_items_router.logger.name):
                _call()
        trace_request_reads(1)
    finally:
        reset_request_read_trace(token)
    assert outer.reads == 1
    assert 'incomplete=0 completed=0 legacy=9 counts=2' in caplog.text
