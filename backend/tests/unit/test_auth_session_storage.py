"""Verify that auth-session storage hands each value to one consumer."""

from unittest.mock import patch

from fakeredis import FakeRedis

from database import redis_db


def test_auth_storage_returns_each_value_once():
    session = {'redirect_uri': 'omi://auth/callback'}
    with patch.object(redis_db, 'r', FakeRedis()):
        redis_db.set_auth_session('session', session)
        redis_db.set_auth_code('code', 'fixture grant')

        assert redis_db.consume_auth_session('session') == session
        assert redis_db.consume_auth_code('code') == 'fixture grant'
        assert redis_db.consume_auth_session('session') is None
        assert redis_db.consume_auth_code('code') is None
