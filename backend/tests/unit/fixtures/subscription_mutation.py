"""Per-key stand-in for redis-py's nonblocking subscription locks."""

from collections import defaultdict
from threading import Lock
from unittest.mock import Mock

import pytest

from utils import subscription_mutation


@pytest.fixture
def subscription_locks(monkeypatch):
    locks = defaultdict(Lock)
    client = Mock()
    client.lock.side_effect = lambda key, timeout, thread_local: locks[key]
    redis = Mock()
    redis.request_deadline_redis_client.return_value = client
    monkeypatch.setattr(subscription_mutation, 'redis_db', redis)
    return client
