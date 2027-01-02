"""Stationary location updates renew the cache without changing the capture."""

import fakeredis
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from database import redis_db
from models.geolocation import GeolocationInput
from routers.users import set_user_geolocation


@pytest.mark.parametrize('renewal_fails', [False, True])
def test_stationary_update_preserves_capture(monkeypatch, renewal_fails):
    client = fakeredis.FakeRedis()
    monkeypatch.setattr(redis_db, 'r', client)
    monkeypatch.setattr(redis_db, 'request_deadline_redis_client', lambda: client)
    key = 'users:stationary:geolocation'
    original = b'{"latitude":1.0,"longitude":2.0,"captured_at":"2026-01-01T00:00:00Z"}'
    client.set(key, original, ex=60)
    if renewal_fails:

        def fail_expire(*args):
            raise RedisConnectionError()

        monkeypatch.setattr(client, 'expire', fail_expire)

    update = GeolocationInput(latitude=1.00001, longitude=2.0, captured_at='2026-01-01T00:29:00Z')
    assert set_user_geolocation(update, uid='stationary') == {
        'status': 'ok',
        'message': 'Location not changed significantly.',
    }
    assert client.get(key) == original
    if renewal_fails:
        assert 0 < client.ttl(key) <= 60
    else:
        assert 1798 <= client.ttl(key) <= 1800


@pytest.mark.parametrize('change', ['address', 'google_place_id', 'location_type', 'legacy', 'unchanged'])
def test_stationary_location_metadata(monkeypatch, change):
    from unittest.mock import Mock

    metadata = {'address': 'Main Street', 'google_place_id': 'place', 'location_type': 'home'}
    cached = {'latitude': 1.0, 'longitude': 2.0}
    if change != 'legacy':
        cached.update(metadata)
    if change in metadata:
        metadata[change] = 'updated'
    update = GeolocationInput(latitude=1.00001, longitude=2.00001, **metadata)
    write, refresh = Mock(), Mock()
    monkeypatch.setitem(set_user_geolocation.__globals__, 'get_cached_user_geolocation', lambda uid: cached)
    monkeypatch.setitem(set_user_geolocation.__globals__, 'cache_user_geolocation', write)
    monkeypatch.setitem(set_user_geolocation.__globals__, 'refresh_user_geolocation_ttl', refresh)

    result = set_user_geolocation(update, uid='stationary')
    if change == 'unchanged':
        assert result == {'status': 'ok', 'message': 'Location not changed significantly.'}
        refresh.assert_called_once_with('stationary')
        write.assert_not_called()
    else:
        assert result == {'status': 'ok'}
        write.assert_called_once_with('stationary', update.model_dump())
        refresh.assert_not_called()
