"""Round-trip tests for Redis cache serialization helpers in database/redis_db.py."""

from __future__ import annotations

import base64
import inspect
import json
import logging
from typing import Any, Dict, List, Optional

import pytest

import database.redis_db as redis_db
from database import approved_apps_snapshot


class _FakeRedis:
    def __init__(self) -> None:
        self._store: Dict[str, Any] = {}
        self.set_calls: List[Dict[str, Any]] = []
        self.get_calls: List[str] = []
        self.expire_calls: List[tuple[str, int]] = []

    def set(self, key: str, value: Any, ex: Optional[int] = None) -> None:
        self._store[key] = value
        self.set_calls.append({'key': key, 'value': value, 'ex': ex})

    def get(self, key: str) -> Optional[Any]:
        self.get_calls.append(key)
        value = self._store.get(key)
        return value.encode() if isinstance(value, str) else value

    def getrange(self, key: str, start: int, end: int) -> bytes:
        return self._store.get(key, '').encode()[start : end + 1]

    def delete(self, key: str) -> None:
        self._store.pop(key, None)

    def expire(self, key: str, ttl: int) -> None:
        self.expire_calls.append((key, ttl))

    def mget(self, keys: List[str]) -> List[Optional[Any]]:
        return [self._store.get(key) for key in keys]


@pytest.fixture
def fake_redis(monkeypatch: pytest.MonkeyPatch) -> _FakeRedis:
    client = _FakeRedis()
    monkeypatch.setattr(redis_db, "r", client)
    return client


def test_usage_count_json_round_trip(fake_redis: _FakeRedis) -> None:
    redis_db.set_app_usage_count_cache("app-1", 42)
    assert redis_db.get_app_usage_count_cache("app-1") == 42


def test_usage_count_legacy_literal_round_trip(fake_redis: _FakeRedis) -> None:
    fake_redis._store["apps:app-legacy:usage_count"] = b"99"
    assert redis_db.get_app_usage_count_cache("app-legacy") == 99


def test_money_made_json_round_trip(fake_redis: _FakeRedis) -> None:
    redis_db.set_app_money_made_amount_cache("app-1", 12.5)
    assert redis_db.get_app_money_made_amount_cache("app-1") == 12.5


def test_reviews_json_round_trip(fake_redis: _FakeRedis) -> None:
    # set_app_review_cache is a Lua script (see test_app_review_cache_race_live.py
    # for its atomicity under concurrent writers) bound to the real Redis client at
    # import time, so it can't run against this monkeypatched fake -- seed the store
    # directly to exercise the read side instead.
    fake_redis._store["plugins:app-1:reviews"] = json.dumps({"uid-a": {"rating": 5, "text": "great"}})
    assert redis_db.get_specific_user_review("app-1", "uid-a") == {"rating": 5, "text": "great"}
    assert redis_db.get_app_reviews("app-1") == {"uid-a": {"rating": 5, "text": "great"}}


def test_reviews_legacy_literal_round_trip(fake_redis: _FakeRedis) -> None:
    fake_redis._store["plugins:app-legacy:reviews"] = b"{'uid-a': {'rating': 4}}"
    assert redis_db.get_specific_user_review("app-legacy", "uid-a") == {"rating": 4}


def test_geolocation_json_round_trip(fake_redis: _FakeRedis) -> None:
    geo = {"lat": 37.77, "lng": -122.42, "city": "San Francisco"}
    redis_db.cache_user_geolocation("uid-1", geo)
    assert redis_db.get_cached_user_geolocation("uid-1") == geo


def test_geolocation_omits_unset_optional_fields(fake_redis: _FakeRedis) -> None:
    """A cached geolocation must stay parseable by a reader still using ``eval()``.

    ``Geolocation.model_dump()`` carries ``None`` for google_place_id/address/
    location_type. Serialized as JSON ``null`` those crashed pusher's legacy
    reader with ``NameError: name 'null' is not defined``, and the failing
    conversation was then marked discarded.
    """
    redis_db.cache_user_geolocation(
        "uid-1",
        {
            "google_place_id": None,
            "latitude": 37.77,
            "longitude": -122.42,
            "address": None,
            "location_type": None,
        },
    )

    raw = fake_redis._store["users:uid-1:geolocation"]
    assert "null" not in raw
    assert eval(raw) == {"latitude": 37.77, "longitude": -122.42}  # noqa: S307 — legacy reader
    assert redis_db.get_cached_user_geolocation("uid-1") == {"latitude": 37.77, "longitude": -122.42}


def test_geolocation_legacy_literal_round_trip(fake_redis: _FakeRedis) -> None:
    fake_redis._store["users:uid-legacy:geolocation"] = b"{'lat': 1.0, 'lng': 2.0}"
    assert redis_db.get_cached_user_geolocation("uid-legacy") == {"lat": 1.0, "lng": 2.0}


def test_apps_reviews_batch_round_trip(fake_redis: _FakeRedis) -> None:
    fake_redis._store["plugins:app-a:reviews"] = json.dumps({"uid-1": {"rating": 3}})
    fake_redis._store["plugins:app-b:reviews"] = json.dumps({"uid-2": {"rating": 5}})
    reviews = redis_db.get_apps_reviews(["app-a", "app-b", "app-missing"])
    assert reviews == {
        "app-a": {"uid-1": {"rating": 3}},
        "app-b": {"uid-2": {"rating": 5}},
        "app-missing": {},
    }


class _MaxMemoryRedis(_FakeRedis):
    def set(self, key: str, value: Any, ex: Optional[int] = None) -> None:
        raise redis_db.redis.exceptions.OutOfMemoryError("command not allowed when used memory > 'maxmemory'.")


def test_cache_user_geolocation_fail_open_on_maxmemory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(redis_db, "r", _MaxMemoryRedis())
    redis_db.cache_user_geolocation("uid-1", {"latitude": 37.77, "longitude": -122.42})


def test_cache_user_name_fail_open_on_maxmemory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(redis_db, "r", _MaxMemoryRedis())
    redis_db.cache_user_name("uid-1", "Ada")


def test_set_generic_cache_uses_atomic_ex(fake_redis: _FakeRedis) -> None:
    redis_db.set_generic_cache("apps:marketplace", {"ok": True}, ttl=120)
    assert fake_redis.expire_calls == []
    assert len(fake_redis.set_calls) == 1
    assert fake_redis.set_calls[0]['ex'] == 120
    assert redis_db.get_generic_cache("apps:marketplace") == {"ok": True}


def test_approved_apps_probes_version_and_accepts_legacy_writers(fake_redis: _FakeRedis, monkeypatch) -> None:
    monkeypatch.setattr(approved_apps_snapshot, '_snapshot', None)
    path = redis_db.PUBLIC_APPROVED_APPS_CACHE_KEY
    key = 'cache:' + base64.b64encode(path.encode()).decode()
    original = [{'id': 'original'}]
    replacement = [{'id': 'replacement'}]

    redis_db.set_generic_cache(path, original, 600)
    assert fake_redis.set_calls[-1]['ex'] == 600
    assert json.loads(fake_redis._store[key]) == original  # Old readers still parse the value.
    loaded = redis_db.get_generic_cache(path)
    assert loaded == original
    loaded[0]['id'] = 'caller mutation'
    redis_db.set_generic_cache(path, original, 600)
    assert redis_db.get_generic_cache(path) == original
    assert fake_redis.get_calls == [key]

    redis_db.set_generic_cache(path, replacement, 600)
    assert redis_db.get_generic_cache(path) == replacement
    assert redis_db.get_generic_cache(path) == replacement
    assert fake_redis.get_calls == [key, key]

    redis_db.delete_generic_cache(path)
    assert redis_db.get_generic_cache(path) is None
    fake_redis.set(key, json.dumps(original), ex=600)
    assert redis_db.get_generic_cache(path) == original


def test_set_generic_cache_requires_ttl(fake_redis: _FakeRedis, caplog) -> None:
    # Hard contract: the immortal no-TTL branch was removed. The def must
    # declare ttl as a required parameter (no default), an omitted-ttl call
    # must not write, and the failure must be loud (the decorator logs the
    # TypeError it converts to None — never silent success). The runtime symbol
    # is the decorator wrapper, so the source contract is asserted on the file.
    module_file = inspect.getsourcefile(redis_db)
    assert module_file is not None
    module_src = open(module_file).read()
    assert 'def set_generic_cache(path: str, data: object, ttl: int) -> None:' in module_src
    assert "r.set(f'cache:{key}', payload)" not in module_src  # immortal branch gone
    with caplog.at_level(logging.ERROR):
        assert redis_db.set_generic_cache("apps:no-ttl", {"ok": True}) is None
    assert any('missing 1 required positional argument' in rec.getMessage() for rec in caplog.records)
    assert fake_redis.set_calls == []
    assert fake_redis.expire_calls == []


def test_cache_set_fail_open_uses_atomic_ex(fake_redis: _FakeRedis) -> None:
    redis_db.cache_user_name("uid-1", "Ada", ttl=3600)
    assert fake_redis.expire_calls == []
    assert fake_redis.set_calls == [{'key': 'users:uid-1:name', 'value': 'Ada', 'ex': 3600}]


def test_cache_signed_url_uses_atomic_ex(fake_redis: _FakeRedis) -> None:
    redis_db.cache_signed_url("path/a.wav", "https://example.test/a", ttl=60)
    assert fake_redis.expire_calls == []
    assert fake_redis.set_calls == [{'key': 'urls:path/a.wav', 'value': 'https://example.test/a', 'ex': 59}]
