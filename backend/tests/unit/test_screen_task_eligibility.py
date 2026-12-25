"""Desktop screen-task extraction only for owners who completed a task (OMI_DESKTOP_SCREEN_TASK_OPTIN_ONLY)."""

import json
from unittest.mock import MagicMock

import pytest

from utils.llm import screen_task_eligibility as eligibility


class FakeRedis:
    def __init__(self, store=None, *, get_error=None):
        self.store = dict(store or {})
        self.ttls = {}
        self.get_error = get_error

    def get(self, key):
        if self.get_error:
            raise self.get_error
        return self.store.get(key)

    def set(self, key, value, ex=None):
        self.store[key] = value.encode()
        self.ttls[key] = ex


@pytest.fixture
def redis(monkeypatch):
    monkeypatch.delenv(eligibility.SCREEN_TASK_OPTIN_ONLY_ENV, raising=False)
    fake = FakeRedis()
    monkeypatch.setattr(eligibility.redis_db, 'r', fake)
    monkeypatch.setattr(eligibility, 'record_fallback', lambda **_kwargs: None)
    return fake


@pytest.mark.parametrize('completed', [True, False])
def test_one_firestore_read_per_owner_per_12_hours(redis, monkeypatch, completed):
    read = MagicMock(return_value=completed)
    monkeypatch.setattr(eligibility.action_items_db, 'has_completed_action_item', read)

    assert [eligibility.eligible('u1') for _ in range(5)] == [completed] * 5

    read.assert_called_once_with('u1')
    assert redis.ttls['screen_task:eligible:u1'] == 12 * 60 * 60


def test_firestore_error_admits_and_retries_in_ten_minutes(redis, monkeypatch):
    monkeypatch.setattr(
        eligibility.action_items_db, 'has_completed_action_item', MagicMock(side_effect=RuntimeError('down'))
    )
    assert eligibility.eligible('u1') is True
    assert redis.ttls['screen_task:eligible:u1'] == 10 * 60


def test_redis_error_admits_without_a_firestore_read(redis, monkeypatch):
    redis.get_error = ConnectionError('down')
    read = MagicMock()
    monkeypatch.setattr(eligibility.action_items_db, 'has_completed_action_item', read)
    assert eligibility.eligible('u1') is True
    read.assert_not_called()


@pytest.mark.parametrize('uid,env', [('u1', 'false'), (eligibility.RELEASE_PROBE_UID, None)])
def test_switch_off_and_release_probe_never_read(redis, monkeypatch, uid, env):
    if env:
        monkeypatch.setenv(eligibility.SCREEN_TASK_OPTIN_ONLY_ENV, env)
    read = MagicMock()
    monkeypatch.setattr(eligibility.action_items_db, 'has_completed_action_item', read)
    redis.get_error = AssertionError('no cache read')
    assert eligibility.eligible(uid) is True
    read.assert_not_called()


def test_refusal_is_typed_and_non_retryable():
    error = eligibility.not_eligible_error()
    assert error.status_code == 409
    assert error.detail == {'error': 'screen_task_not_eligible'}
    assert error.headers == {'X-Omi-Retryable': 'false'}


def _tools(names, key='functionDeclarations'):
    return json.dumps({'contents': [], 'tools': [{key: [{'name': n} for n in names]}]}).encode()


TASK_TOOL_NAMES = ['search_similar', 'search_keywords', 'no_task_found', 'extract_task', 'reject_task']


@pytest.mark.parametrize(
    'action,body,expected',
    [
        ('generateContent', _tools(TASK_TOOL_NAMES), True),
        ('streamGenerateContent', _tools(TASK_TOOL_NAMES, 'function_declarations'), True),
        ('generateContent', _tools(TASK_TOOL_NAMES[:-1]), False),
        ('generateContent', b'{"contents": []}', False),
        ('generateContent', b'not json', False),
        ('embedContent', _tools(TASK_TOOL_NAMES), False),
    ],
)
def test_only_task_tool_requests_are_legacy_extraction(action, body, expected):
    assert eligibility.task_extraction_request(action, body) is expected
