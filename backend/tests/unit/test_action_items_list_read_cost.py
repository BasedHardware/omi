"""GET /v1/action-items should avoid repeated task scans on a repeat poll.

`action_items_list` was 48.8% of every billable Firestore document read
(~$328/day) before #12258 restored its 12/min per-uid cap by exempting the
policy from RATE_LIMIT_BOOST. That removed ~90% of the volume by cutting the
*frequency* of the stale `omi-windows` hot loop. The residual is fan-out:
documents-per-operation rose 54.5 -> ~223 because the cheap requests are the
ones the cap removed, so each remaining allowed poll re-reads a whole unchanged
backlog.

These tests pin the two properties that make the residual go away:

* cache hits and 304s skip task queries, checking live markers only for linked sources, and
* a refused hot-loop poll is refused *before* any Firestore call.

A test that only asserted "returns the right body" would pass on a design that
reads Firestore and throws the result away, which is exactly the failure this
change exists to prevent.
"""

import json
import os
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from fastapi import HTTPException

from database import conversation_markers

import database.action_items_cache as ai_cache
import routers.action_items as action_items_router
import utils.action_items_list_guard as guard
from utils.other.list_budget import ListReadBudget


class _FakeRedis:
    """Minimal Redis stand-in: get/set/incr/expire plus a pipeline."""

    def __init__(self):
        self.store = {}

    def get(self, key):
        value = self.store.get(key)
        return value.encode() if isinstance(value, str) else value

    def set(self, key, value, ex=None):
        self.store[key] = value

    def incr(self, key):
        self.store[key] = str(int(self.store.get(key, 0)) + 1)
        return int(self.store[key])

    def expire(self, key, ttl):
        return True

    def pipeline(self):
        outer = self

        class _Pipe:
            def __init__(self):
                self.ops = []

            def incr(self, key):
                self.ops.append(('incr', key))
                return self

            def expire(self, key, ttl):
                self.ops.append(('expire', key, ttl))
                return self

            def execute(self):
                for op in self.ops:
                    if op[0] == 'incr':
                        outer.incr(op[1])
                self.ops = []

        return _Pipe()


class _Headers(dict):
    def get(self, key, default=None):
        return super().get(key.lower(), default)


def _request(headers=None):
    return SimpleNamespace(headers=_Headers({k.lower(): v for k, v in (headers or {}).items()}))


class _Response:
    def __init__(self):
        self.headers = {}


def _item(item_id: str) -> dict:
    return {'id': item_id, 'description': 'Do a thing', 'completed': False, 'is_locked': False}


def _call(*, request=None, response=None, uid='user-1', limit=50, offset=0, completed=None, **kwargs):
    return action_items_router.get_action_items(
        request=request,
        response=response,
        limit=limit,
        offset=offset,
        completed=completed,
        conversation_id=kwargs.get('conversation_id'),
        start_date=kwargs.get('start_date'),
        end_date=kwargs.get('end_date'),
        due_start_date=kwargs.get('due_start_date'),
        due_end_date=kwargs.get('due_end_date'),
        uid=uid,
    )


@pytest.fixture
def fake_redis(monkeypatch):
    fake = _FakeRedis()
    monkeypatch.setattr(ai_cache, '_redis', lambda: fake)
    monkeypatch.setenv('ACTION_ITEMS_LIST_CACHE_TTL_SECONDS', '30')
    return fake


class _Budget(ListReadBudget):
    def __init__(self):
        super().__init__(deadline_monotonic=1e20)


@pytest.fixture(autouse=True)
def _stub_budget(monkeypatch):
    monkeypatch.setattr(action_items_router, 'list_read_budget_for_request', lambda *a, **k: _Budget())


@pytest.fixture(autouse=True)
def _stale_client_refuse_off(monkeypatch):
    monkeypatch.delenv(guard.STALE_CLIENT_REFUSE_ENV, raising=False)


def test_repeat_poll_reads_zero_firestore_documents(fake_redis):
    with patch.object(action_items_router.action_items_db, 'get_action_items', return_value=[_item('one')]) as db_call:
        first = _call(request=_request(), response=_Response())
        assert db_call.call_count == 1

        second = _call(request=_request(), response=_Response())
        # The whole point: the second identical poll never reaches Firestore.
        assert db_call.call_count == 1

    assert [i['id'] for i in json.loads(second.body)['action_items']] == ['one']
    assert [i.id for i in first['action_items']] == ['one']


def test_if_none_match_returns_304_without_reading_firestore(fake_redis):
    resp = _Response()
    with patch.object(action_items_router.action_items_db, 'get_action_items', return_value=[_item('one')]) as db_call:
        _call(request=_request(), response=resp)
        etag = resp.headers['ETag']
        not_modified = _call(request=_request({'If-None-Match': etag}), response=_Response())
        assert db_call.call_count == 1

    assert not_modified.status_code == 304
    assert not_modified.headers['etag'] == etag


@pytest.mark.parametrize('page_cohort', [False, True])
def test_a_page_with_sources_has_its_own_cache_key(monkeypatch, page_cohort):
    monkeypatch.setattr(action_items_router, 'lever_enabled', lambda *_: page_cohort)
    unset = dict.fromkeys(('conversation_id', 'start_date', 'end_date', 'due_start_date', 'due_end_date'))
    page = {'limit': 500, 'offset': 0, 'completed': None}
    now = action_items_router._action_items_list_cache_params(uid='u1', **page, **unset)
    before = {**page, **unset} if page_cohort else page
    assert ai_cache.list_cache_key('u1', 1, now) != ai_cache.list_cache_key('u1', 1, before)


def test_a_write_invalidates_the_cached_page(fake_redis):
    with patch.object(action_items_router.action_items_db, 'get_action_items', return_value=[_item('one')]) as db_call:
        _call(request=_request(), response=_Response())
        ai_cache.bump_action_items_list_version('user-1')
        _call(request=_request(), response=_Response())

    assert db_call.call_count == 2


def test_date_filtered_reads_are_not_cached(fake_redis):
    from datetime import datetime, timezone

    start = datetime(2026, 9, 1, tzinfo=timezone.utc)
    with patch.object(action_items_router.action_items_db, 'get_action_items', return_value=[_item('one')]) as db_call:
        _call(request=_request(), response=_Response(), start_date=start)
        _call(request=_request(), response=_Response(), start_date=start)

    assert db_call.call_count == 2


def test_truncated_pages_are_never_cached(fake_redis):
    class _Truncated(_Budget):
        truncated = True

    with patch.object(action_items_router, 'list_read_budget_for_request', lambda *a, **k: _Truncated()):
        with patch.object(
            action_items_router.action_items_db, 'get_action_items', return_value=[_item('one')]
        ) as db_call:
            _call(request=_request(), response=_Response())
            _call(request=_request(), response=_Response())

    assert db_call.call_count == 2


def test_redis_outage_falls_open_to_a_real_read(monkeypatch):
    import redis as redis_pkg

    class _Broken:
        def get(self, *_a, **_k):
            raise redis_pkg.exceptions.ConnectionError('down')

        def set(self, *_a, **_k):
            raise redis_pkg.exceptions.ConnectionError('down')

    monkeypatch.setattr(ai_cache, '_redis', lambda: _Broken())
    monkeypatch.setenv('ACTION_ITEMS_LIST_CACHE_TTL_SECONDS', '30')
    with patch.object(action_items_router.action_items_db, 'get_action_items', return_value=[_item('one')]) as db_call:
        result = _call(request=_request(), response=_Response())
    assert db_call.call_count == 1
    assert [i.id for i in result['action_items']] == ['one']


def test_ttl_zero_disables_the_cache(monkeypatch, fake_redis):
    monkeypatch.setenv('ACTION_ITEMS_LIST_CACHE_TTL_SECONDS', '0')
    with patch.object(action_items_router.action_items_db, 'get_action_items', return_value=[_item('one')]) as db_call:
        _call(request=_request(), response=_Response())
        _call(request=_request(), response=_Response())
    assert db_call.call_count == 2


def test_ttl_is_clamped_and_typo_tolerant(monkeypatch):
    monkeypatch.setenv('ACTION_ITEMS_LIST_CACHE_TTL_SECONDS', '99999')
    assert ai_cache.list_cache_ttl_seconds() == 300
    monkeypatch.setenv('ACTION_ITEMS_LIST_CACHE_TTL_SECONDS', 'thirty')
    assert ai_cache.list_cache_ttl_seconds() == 30


@pytest.mark.parametrize(
    ('user_agent', 'expected'),
    [
        (
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 omi-windows/1.0.0 '
            'Chrome/142.0.7444.265 Electron/39.8.10 Safari/537.36',
            'stale_windows',
        ),
        ('Mozilla/5.0 omi-windows/1.0.36 Electron/39.8.10', 'windows'),
        ('Omi/12264 CFNetwork/3826.500.111.2.2 Darwin/24.6.0', 'other'),
        ('Dart/3.11 (dart:io)', 'other'),
        (None, 'other'),
        # A UA that merely mentions windows is not the hot-loop build.
        ('Mozilla/5.0 (Windows NT 10.0) Chrome/142', 'other'),
    ],
)
def test_client_classification(user_agent, expected):
    assert guard.classify_list_client(user_agent) == expected


def test_hot_client_ceiling_refuses_before_any_firestore_call(fake_redis, monkeypatch):
    from fastapi import HTTPException

    monkeypatch.setattr(guard, 'ACTION_ITEMS_LIST_HOT_CLIENT_MAX', 2)
    monkeypatch.setattr(guard, 'get_effective_limit', lambda _p: (2, 60))
    calls = {'n': 0}

    def _check(key, policy, max_requests, window):
        calls['n'] += 1
        return (calls['n'] <= max_requests, 0, 17)

    monkeypatch.setattr(guard, 'check_rate_limit', _check)
    hot = _request({'User-Agent': 'omi-windows/1.0.0 Electron/39.8.10'})

    with patch.object(action_items_router.action_items_db, 'get_action_items', return_value=[_item('one')]) as db_call:
        _call(request=hot, response=_Response())
        _call(request=hot, response=_Response(), uid='user-2')
        with pytest.raises(HTTPException) as excinfo:
            _call(request=hot, response=_Response(), uid='user-3')
        refused_at = db_call.call_count

    assert excinfo.value.status_code == 429
    assert excinfo.value.headers['Retry-After'] == '17'
    # The refusal happened before the database call for that request.
    assert refused_at == 2


def test_hot_client_ceiling_ignores_other_clients(fake_redis, monkeypatch):
    monkeypatch.setattr(guard, 'ACTION_ITEMS_LIST_HOT_CLIENT_MAX', 1)

    def _never_allowed(*_a, **_k):
        raise AssertionError('non-hot clients must not touch the second bucket')

    monkeypatch.setattr(guard, 'check_rate_limit', _never_allowed)
    mac = _request({'User-Agent': 'Omi/12264 CFNetwork/3826.500.111.2.2 Darwin/24.6.0'})

    with patch.object(action_items_router.action_items_db, 'get_action_items', return_value=[_item('one')]):
        _call(request=mac, response=_Response())


def test_hot_client_ceiling_is_disabled_at_zero(fake_redis, monkeypatch):
    monkeypatch.setattr(guard, 'ACTION_ITEMS_LIST_HOT_CLIENT_MAX', 0)

    def _never_allowed(*_a, **_k):
        raise AssertionError('the ceiling must be inert when the env knob is 0')

    monkeypatch.setattr(guard, 'check_rate_limit', _never_allowed)
    hot = _request({'User-Agent': 'omi-windows/1.0.0'})
    with patch.object(action_items_router.action_items_db, 'get_action_items', return_value=[_item('one')]):
        _call(request=hot, response=_Response())


def test_hot_client_ceiling_fails_open_when_redis_is_down(fake_redis, monkeypatch):
    import redis as redis_pkg

    monkeypatch.setattr(guard, 'ACTION_ITEMS_LIST_HOT_CLIENT_MAX', 1)

    def _down(*_a, **_k):
        raise redis_pkg.exceptions.ConnectionError('down')

    monkeypatch.setattr(guard, 'check_rate_limit', _down)
    hot = _request({'User-Agent': 'omi-windows/1.0.0'})
    with patch.object(action_items_router.action_items_db, 'get_action_items', return_value=[_item('one')]) as db_call:
        _call(request=hot, response=_Response())
    assert db_call.call_count == 1


@pytest.mark.parametrize(
    ('header', 'etag', 'expected'),
    [
        ('W/"abc"', 'W/"abc"', True),
        ('"abc"', 'W/"abc"', True),
        ('*', 'W/"abc"', True),
        ('W/"abc", W/"def"', 'W/"def"', True),
        ('W/"zzz"', 'W/"abc"', False),
        (None, 'W/"abc"', False),
        ('', 'W/"abc"', False),
    ],
)
def test_if_none_match_matching(header, etag, expected):
    assert ai_cache.if_none_match_matches(header, etag) is expected


def _refused_count(*, client='stale_windows', decision='refuse') -> float:
    from utils.metrics import OMI_ACTION_ITEMS_LIST_REFUSED_TOTAL

    return OMI_ACTION_ITEMS_LIST_REFUSED_TOTAL.labels(client=client, decision=decision)._value.get()


def _refuse_flag(monkeypatch, value):
    monkeypatch.setattr(guard, 'ACTION_ITEMS_LIST_HOT_CLIENT_MAX', 0)
    if value is None:
        monkeypatch.delenv(guard.STALE_CLIENT_REFUSE_ENV, raising=False)
    else:
        monkeypatch.setenv(guard.STALE_CLIENT_REFUSE_ENV, value)


def test_stale_client_refusal_fires_for_exact_build_when_flag_is_on(fake_redis, monkeypatch):
    from fastapi import HTTPException

    _refuse_flag(monkeypatch, '1')
    hot = _request({'User-Agent': 'omi-windows/1.0.0 Electron/39.8.10'})
    before = _refused_count(decision='refuse')

    with patch.object(action_items_router.action_items_db, 'get_action_items', return_value=[_item('one')]) as db_call:
        with pytest.raises(HTTPException) as excinfo:
            _call(request=hot, response=_Response())
        assert db_call.call_count == 0

    assert excinfo.value.status_code == 426
    assert excinfo.value.detail == {
        'error': 'upgrade_required',
        'minimum_supported_build': 'omi-windows/1.0.35',
        'message': guard.STALE_CLIENT_REFUSE_MESSAGE,
    }
    assert _refused_count(decision='refuse') == before + 1


@pytest.mark.parametrize('on_value', ['1', 'on', 'true', 'YES'])
def test_stale_client_refusal_accepts_the_documented_on_values(fake_redis, monkeypatch, on_value):
    from fastapi import HTTPException

    _refuse_flag(monkeypatch, on_value)
    hot = _request({'User-Agent': 'omi-windows/1.0.0'})
    with patch.object(action_items_router.action_items_db, 'get_action_items', return_value=[_item('one')]) as db_call:
        with pytest.raises(HTTPException) as excinfo:
            _call(request=hot, response=_Response())
        assert db_call.call_count == 0
    assert excinfo.value.status_code == 426


@pytest.mark.parametrize(
    'user_agent',
    [
        None,
        '',
        'Omi/12264 CFNetwork/3826.500.111.2.2 Darwin/24.6.0',
        'Dart/3.11 (dart:io)',
        'Mozilla/5.0 omi-windows/1.0.36 Electron/39.8.10',
        'Mozilla/5.0 omi-windows/1.0.35 Electron/39.8.10',
        'Mozilla/5.0 (Windows NT 10.0) Chrome/142',
        'unknown-client/9.9.9',
    ],
)
def test_stale_client_refusal_does_not_touch_unknown_absent_or_other_builds(fake_redis, monkeypatch, user_agent):
    """The important one: a misclassification takes a working client's task list away."""
    _refuse_flag(monkeypatch, 'on')
    headers = {} if user_agent is None else {'User-Agent': user_agent}
    refuse_before = _refused_count(decision='refuse')
    allow_before = _refused_count(decision='allow')

    with patch.object(action_items_router.action_items_db, 'get_action_items', return_value=[_item('one')]) as db_call:
        result = _call(request=_request(headers), response=_Response())

    assert db_call.call_count == 1
    assert [i.id for i in result['action_items']] == ['one']
    assert _refused_count(decision='refuse') == refuse_before
    assert _refused_count(decision='allow') == allow_before


@pytest.mark.parametrize('rollback', [None, '', '0', 'off', 'false', 'no'])
def test_stale_client_refusal_env_rollback_restores_current_behaviour(fake_redis, monkeypatch, rollback):
    _refuse_flag(monkeypatch, rollback)
    hot = _request({'User-Agent': 'omi-windows/1.0.0'})
    allow_before = _refused_count(decision='allow')
    refuse_before = _refused_count(decision='refuse')

    with patch.object(action_items_router.action_items_db, 'get_action_items', return_value=[_item('one')]) as db_call:
        result = _call(request=hot, response=_Response())

    assert db_call.call_count == 1
    assert [i.id for i in result['action_items']] == ['one']
    assert _refused_count(decision='refuse') == refuse_before
    assert _refused_count(decision='allow') == allow_before + 1


def test_stale_client_refusal_counter_never_labels_a_raw_user_agent(fake_redis, monkeypatch):
    from fastapi import HTTPException
    from utils.metrics import OMI_ACTION_ITEMS_LIST_REFUSED_TOTAL

    _refuse_flag(monkeypatch, 'true')
    unique_ua = 'omi-windows/1.0.0 attacker-chosen-' + ('x' * 40)
    hot = _request({'User-Agent': unique_ua})

    with patch.object(action_items_router.action_items_db, 'get_action_items', return_value=[_item('one')]):
        with pytest.raises(HTTPException):
            _call(request=hot, response=_Response())

    labeled_clients = {labels[0] for labels in OMI_ACTION_ITEMS_LIST_REFUSED_TOTAL._metrics}
    labeled_decisions = {labels[1] for labels in OMI_ACTION_ITEMS_LIST_REFUSED_TOTAL._metrics}
    assert unique_ua not in labeled_clients
    assert labeled_clients <= {'stale_windows', 'other'}
    assert labeled_decisions <= {'allow', 'refuse', 'other'}


def test_stale_client_refusal_typo_does_not_enable_the_flag(fake_redis, monkeypatch):
    _refuse_flag(monkeypatch, 'enbale')
    hot = _request({'User-Agent': 'omi-windows/1.0.0'})
    with patch.object(action_items_router.action_items_db, 'get_action_items', return_value=[_item('one')]) as db_call:
        _call(request=hot, response=_Response())
    assert db_call.call_count == 1


def test_stale_client_refusal_runs_before_the_hot_ceiling(fake_redis, monkeypatch):
    from fastapi import HTTPException

    monkeypatch.setenv(guard.STALE_CLIENT_REFUSE_ENV, '1')
    monkeypatch.setattr(guard, 'ACTION_ITEMS_LIST_HOT_CLIENT_MAX', 4)

    def _never(*_a, **_k):
        raise AssertionError('the extra ceiling must not run after a stale-build refusal')

    monkeypatch.setattr(guard, 'check_rate_limit', _never)
    hot = _request({'User-Agent': 'omi-windows/1.0.0'})
    with patch.object(action_items_router.action_items_db, 'get_action_items', return_value=[_item('one')]) as db_call:
        with pytest.raises(HTTPException) as excinfo:
            _call(request=hot, response=_Response())
    assert excinfo.value.status_code == 426
    assert db_call.call_count == 0


def test_refused_counter_collapses_unknown_labels_to_a_closed_set():
    from utils.metrics import OMI_ACTION_ITEMS_LIST_REFUSED_TOTAL, record_action_items_list_refused

    poison = 'omi-windows/1.0.0 raw-ua-' + ('z' * 40)
    record_action_items_list_refused(client=poison, decision=poison)
    keys = set(OMI_ACTION_ITEMS_LIST_REFUSED_TOTAL._metrics)
    assert (poison, poison) not in keys
    assert ('other', 'other') in keys


def test_list_rechecks_sources_before_etag_and_filters_on_cache_miss(fake_redis, intact_conversation_sources):
    rows = [dict(_item('linked'), conversation_id='removed'), _item('own')]
    response = _Response()
    with (
        patch.object(action_items_router.action_items_db, 'get_action_items', return_value=rows) as query,
        patch.object(conversation_markers, 'deleted_ids', return_value=set()) as markers,
    ):
        assert len(_call(request=_request(), response=response)['action_items']) == 2
        old = response.headers['ETag']
        markers.return_value = {'removed'}
        changed = _call(request=_request({'If-None-Match': old}))
        assert changed.status_code == 200
        assert [item['id'] for item in json.loads(changed.body)['action_items']] == ['own']
        new = changed.headers['ETag']
        assert new != old
        assert _call(request=_request({'If-None-Match': new})).status_code == 304
        assert _call(request=_request({'If-None-Match': old})).status_code == 200
        query.assert_called_once()
        markers.side_effect = conversation_markers.ConversationMarkersUnavailable()
        with pytest.raises(HTTPException) as error:
            _call(request=_request({'If-None-Match': new}))
        assert error.value.status_code == 503
        markers.side_effect = None
        ai_cache.bump_action_items_list_version('user-1')
        fresh = _Response()
        assert [item.id for item in _call(request=_request(), response=fresh)['action_items']] == ['own']
        assert fresh.headers['ETag'] == new
        assert query.call_count == 2
        assert len(markers.call_args_list) == 6
        for call in markers.call_args_list:
            assert call.args == ('user-1', ['removed'])
            assert isinstance(call.kwargs['budget'], _Budget)


def test_cached_page_rechecks_every_source(fake_redis, intact_conversation_sources):
    task = dict(_item('accepted'), provenance=[{'kind': 'conversation', 'scope': 'canonical', 'id': 'source'}])
    with (
        patch.object(action_items_router.action_items_db, 'get_action_items', return_value=[task]) as query,
        patch.object(conversation_markers, 'deleted_ids', return_value=set()) as markers,
    ):
        response = _Response()
        first = _call(request=_request(), response=response)
        assert [(item.id, item.provenance) for item in first['action_items']] == [('accepted', [])]
        repeat = _call(request=_request())
        assert repeat.headers['ETag'] == response.headers['ETag']
        assert [(row['id'], row['provenance']) for row in json.loads(repeat.body)['action_items']] == [('accepted', [])]
        markers.return_value = {'source'}
        assert json.loads(_call(request=_request()).body)['action_items'] == []
        query.assert_called_once()


def test_deleted_task_precedes_source_outage(monkeypatch):
    monkeypatch.setattr(action_items_router.action_items_db, 'get_action_item', Mock(return_value={'deleted': True}))
    read = Mock(side_effect=HTTPException(503))
    monkeypatch.setattr(action_items_router, 'visible_action_items', read)
    with pytest.raises(HTTPException) as error:
        action_items_router._get_valid_action_item('owner', 'task')
    assert error.value.status_code == 404
    read.assert_not_called()


def test_cached_task_newly_locked_changes_etag_and_description(monkeypatch):
    from database import conversation_sources

    row = {'id': 'task', 'conversation_id': 'source', 'description': 'x' * 70 + 'hidden', 'is_locked': False}
    body = {'action_items': [row], 'has_more': False, 'truncated': False}
    etag = action_items_router.compute_etag(body)
    monkeypatch.setattr(action_items_router, 'read_cached_list', lambda key: {'body': body, 'etag': etag})
    monkeypatch.setattr(action_items_router, 'list_cache_ttl_seconds', lambda *args: 60)
    monkeypatch.setattr(action_items_router, 'get_action_items_list_version', lambda uid: 1)
    monkeypatch.setattr(conversation_markers, 'deleted_ids', lambda *a, **k: set())

    def check(uid, ids, *, locked, **kwargs):
        locked.add('source')
        return set()

    monkeypatch.setattr(conversation_sources, 'withheld_sources', check)
    response = action_items_router._serve_action_items_list_from_cache(
        'owner',
        request=SimpleNamespace(headers={'if-none-match': etag}),
        limit=10,
        offset=0,
        completed=None,
        conversation_id=None,
        start_date=None,
        end_date=None,
        due_start_date=None,
        due_end_date=None,
    )
    assert response.status_code == 200
    data = json.loads(response.body)
    assert data['action_items'][0]['description'] == 'x' * 70 + '...'
    assert data['action_items'][0]['is_locked']
    assert response.headers['etag'] == action_items_router.compute_etag(data) != etag
