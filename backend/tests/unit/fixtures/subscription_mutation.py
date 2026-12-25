"""Per-key stand-in for redis-py's subscription locks."""

from collections import defaultdict
from threading import Lock
from unittest.mock import Mock

import pytest

from utils import subscription_mutation


class _Held:
    """redis-py's acquire and release: ``blocking_timeout`` is chosen when the lock is made."""

    def __init__(self, lock, wait):
        self.lock, self.wait = lock, wait
        self.release = lock.release

    def acquire(self, blocking):
        return self.lock.acquire(timeout=self.wait) if blocking else self.lock.acquire(blocking=False)


def use_process_locks(monkeypatch):
    locks = defaultdict(Lock)
    client = Mock()
    client.lock.side_effect = lambda key, timeout, thread_local, blocking_timeout: _Held(locks[key], blocking_timeout)
    redis = Mock()
    redis.request_deadline_redis_client.return_value = client
    monkeypatch.setattr(subscription_mutation, 'redis_db', redis)
    return client


@pytest.fixture
def subscription_locks(monkeypatch):
    return use_process_locks(monkeypatch)
