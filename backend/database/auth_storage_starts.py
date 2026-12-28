"""All-time count of main window loads that used the default auth storage.

One Redis hash of two numbers. We store nothing about the sender.
"""

from functools import lru_cache
from typing import Any

from prometheus_client import Gauge

from database.redis_connection import create_bounded_redis_client

KEY = 'auth_storage_starts'

# The gauge carries the shared total, so an instance that stops before a scrape loses nothing.
STARTS = Gauge(
    'omi_auth_storage_starts',
    'Main window loads that used the default auth storage, all time. Read the maximum over instances.',
    ['platform'],
)


@lru_cache(maxsize=1)
def _redis() -> Any:
    return create_bounded_redis_client(1.0)


def count_start(platform: str) -> None:
    STARTS.labels(platform).set(int(_redis().hincrby(KEY, platform, 1)))
