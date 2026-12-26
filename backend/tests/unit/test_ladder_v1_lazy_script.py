"""database.ladder_v1 must import without a Redis client that has register_script.

Unit tests stub ``database.redis_db.r`` with minimal fakes before importing the
MCP transport, which imports this module; registering the Lua script at import
time crashed their setup.
"""

import importlib
import sys

import database.redis_db as redis_db


class _BareRedis:
    pass


def test_import_does_not_register_script(monkeypatch):
    monkeypatch.setattr(redis_db, 'r', _BareRedis())
    monkeypatch.delitem(sys.modules, 'database.ladder_v1', raising=False)
    module = importlib.import_module('database.ladder_v1')
    assert module._reserve_lua_script is None
    monkeypatch.delitem(sys.modules, 'database.ladder_v1', raising=False)


def test_script_registered_once_on_first_use(monkeypatch):
    import database.ladder_v1 as ladder

    calls = []

    class _Redis:
        def register_script(self, source):
            calls.append(source)
            return lambda keys, args, client=None: [1, 1]

    monkeypatch.setattr(ladder, 'r', _Redis())
    monkeypatch.setattr(ladder, '_reserve_lua_script', None)
    assert ladder.reserve_daily_request('u', 5)['allowed'] is True
    assert ladder.reserve_daily_request('u', 5)['allowed'] is True
    assert calls == [ladder._RESERVE_LUA_SOURCE]
