"""Activity markers behind the on-demand gates: fail open, honor the 14-day cold start."""

from unittest.mock import MagicMock

import pytest

from config.on_demand_gates import ACTIVITY_WINDOW_SECONDS
from utils import feature_activity

NOW = 2_000_000_000.0


def _read(monkeypatch, since, marked):
    monkeypatch.setattr(feature_activity.activity_db, 'read', MagicMock(return_value=(since, marked)))


def test_marked_owner_is_active(monkeypatch):
    _read(monkeypatch, int(NOW - 10 * ACTIVITY_WINDOW_SECONDS), True)
    assert feature_activity.recently_active('u', ('mcp',), now=NOW) is True


def test_unmarked_owner_is_inactive_once_markers_cover_the_window(monkeypatch):
    _read(monkeypatch, int(NOW - ACTIVITY_WINDOW_SECONDS), False)
    assert feature_activity.recently_active('u', ('mcp', 'chat'), now=NOW) is False


@pytest.mark.parametrize('since', [None, int(NOW - ACTIVITY_WINDOW_SECONDS + 60)])
def test_cold_start_admits_every_owner(monkeypatch, since):
    _read(monkeypatch, since, False)
    assert feature_activity.recently_active('u', ('daily_summary',), now=NOW) is True


def test_redis_failure_admits(monkeypatch):
    monkeypatch.setattr(feature_activity.activity_db, 'read', MagicMock(side_effect=ConnectionError('down')))
    assert feature_activity.recently_active('u', ('mcp',), now=NOW) is True


@pytest.mark.parametrize('reply', [MagicMock(), [b'1'], None])
def test_malformed_mget_reply_admits(monkeypatch, reply):
    client = MagicMock()
    client.mget.return_value = reply
    monkeypatch.setattr(feature_activity.activity_db.redis_db, 'r', client)
    assert feature_activity.recently_active('u', ('mcp',), now=NOW) is True


def test_note_writes_once_per_owner_feature_and_day(monkeypatch):
    submitted = []
    monkeypatch.setattr('utils.executors.submit_with_context', lambda _pool, fn, *args: submitted.append(args))
    monkeypatch.setattr(feature_activity, '_seen', type(feature_activity._seen)())
    feature_activity.note('u1', 'mcp')
    feature_activity.note('u1', 'mcp')
    feature_activity.note('u1', 'chat')
    feature_activity.note('u1', 'not-a-feature')
    feature_activity.note(None, 'mcp')
    assert submitted == [('u1', 'mcp'), ('u1', 'chat')]


def test_note_never_raises(monkeypatch):
    monkeypatch.setattr(feature_activity, '_seen', type(feature_activity._seen)())
    monkeypatch.setattr('utils.executors.submit_with_context', MagicMock(side_effect=RuntimeError('saturated')))
    feature_activity.note('u2', 'mcp')


def test_write_swallows_redis_errors(monkeypatch):
    monkeypatch.setattr(feature_activity.activity_db, 'mark', MagicMock(side_effect=ConnectionError('down')))
    feature_activity._write('u3', 'chat')


def test_mark_and_read_round_trip():
    store = {}

    class Pipe:
        def __init__(self):
            self.ops = []

        def set(self, key, value, ex=None, nx=False):
            self.ops.append((key, value, ex, nx))

        def execute(self):
            for key, value, _ex, nx in self.ops:
                if nx and key in store:
                    continue
                store[key] = value.encode()

    class Client:
        def pipeline(self, transaction=False):
            return Pipe()

        def mget(self, keys):
            return [store.get(key) for key in keys]

    client = Client()
    assert feature_activity.activity_db.read('u', ('mcp',), client=client) == (None, False)
    feature_activity.activity_db.mark('u', 'mcp', ACTIVITY_WINDOW_SECONDS, client=client)
    first_since = store[feature_activity.activity_db.MARKERS_SINCE_KEY]
    feature_activity.activity_db.mark('u', 'chat', ACTIVITY_WINDOW_SECONDS, client=client)
    since, marked = feature_activity.activity_db.read('u', ('chat', 'daily_summary'), client=client)
    assert marked is True and str(since).encode() == first_since
    assert feature_activity.activity_db.read('other', ('mcp',), client=client)[1] is False
