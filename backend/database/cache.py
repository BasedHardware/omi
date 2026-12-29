"""
Global cache instances for in-memory caching.

Uses lazy initialization - caches are created on first access.
Cleanup is handled automatically via atexit.
"""

import atexit
from typing import List, Optional
from database.apps_catalog_cache import delete_public_approved_apps_cache
from database.cache_manager import InMemoryCacheManager
from database.redis_pubsub import RedisPubSubManager
from database.redis_db import POPULAR_APPS_CACHE_KEY, PUBLIC_APPROVED_APPS_CACHE_KEY, r

# Global cache instances (lazily initialized)
_memory_cache: Optional[InMemoryCacheManager] = None
_pubsub_manager: Optional[RedisPubSubManager] = None
_initialized: bool = False


def _invalidate_keys(keys: List[str]) -> None:
    """Delete each key from the memory cache (pub/sub callback)."""
    if _memory_cache is not None:
        for k in keys:
            _memory_cache.delete(k)


def invalidate_owner(uid: str) -> None:
    keys = [f'user_apps_slice:{uid}:{flag}' for flag in (0, 1)]
    _invalidate_keys(keys)
    if _pubsub_manager is not None:
        _pubsub_manager.publish_invalidation(keys)


def _invalidate_catalog_keys(keys: List[str]) -> None:
    """Catalog invalidation: drop the process copies and the compressed Redis copy.

    Revisions that predate the compressed copy delete only the legacy JSON key before publishing,
    so a receiving instance also deletes the compressed key or it would reload a stale catalog
    (an app just made private, say) until the Redis TTL. Redis goes first: dropping the process copy
    first would let a concurrent request refill it from the stale Redis copy for another TTL.
    """
    try:
        if PUBLIC_APPROVED_APPS_CACHE_KEY in keys:
            delete_public_approved_apps_cache()
    finally:
        _invalidate_keys(keys)


def _ensure_initialized() -> None:
    """Initialize caches on first access."""
    global _memory_cache, _pubsub_manager, _initialized

    if _initialized:
        return

    _memory_cache = InMemoryCacheManager(max_memory_mb=100)
    _pubsub_manager = RedisPubSubManager(r)

    # Register callbacks: when invalidation message received, clear memory cache
    _pubsub_manager.register_callback(f'{PUBLIC_APPROVED_APPS_CACHE_KEY}*', _invalidate_catalog_keys)
    _pubsub_manager.register_callback('user_apps_slice:*', _invalidate_keys)
    _pubsub_manager.register_callback(POPULAR_APPS_CACHE_KEY, _invalidate_keys)

    # Start pub/sub subscription
    _pubsub_manager.start()
    _initialized = True


def get_memory_cache() -> InMemoryCacheManager:
    """Get the global memory cache instance (lazy init)."""
    _ensure_initialized()
    assert _memory_cache is not None  # _ensure_initialized guarantees assignment
    return _memory_cache


def get_pubsub_manager() -> RedisPubSubManager:
    """Get the global pub/sub manager instance (lazy init)."""
    _ensure_initialized()
    assert _pubsub_manager is not None  # _ensure_initialized guarantees assignment
    return _pubsub_manager


def _shutdown() -> None:
    """Cleanup on process exit."""
    global _pubsub_manager
    if _pubsub_manager:
        _pubsub_manager.stop()


# Register cleanup handler
atexit.register(_shutdown)
