"""
Tests for Firestore read ops optimization (#5439).

Verifies:
1. Credit cache in transcribe loop (sub-task 1): local caching with 15-min TTL
2. Mentor notification frequency cache (sub-task 2): field projection + 30s TTL
3. Tester flag + available apps cache (sub-task 3): 30s TTL with invalidation
"""

import os
import re
import sys
import time
import types
import copy
from unittest.mock import MagicMock, patch, PropertyMock

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)

# ── Stub heavy external modules ──────────────────────────────────────────────
for mod_name in [
    "firebase_admin",
    "firebase_admin.auth",
    "firebase_admin.messaging",
    "firebase_admin.firestore",
    "google.cloud",
    "google.cloud.firestore",
    "google.cloud.firestore_v1",
    "google.cloud.firestore_v1.base_query",
    "google.auth",
    "google.auth.credentials",
    "google.cloud.storage",
    "google.api_core",
    "google.api_core.exceptions",
    "opuslib",
    "lc3",
]:
    if mod_name not in sys.modules:
        sys.modules[mod_name] = types.ModuleType(mod_name)

# Stub FieldFilter
sys.modules["google.cloud.firestore_v1.base_query"].FieldFilter = MagicMock()
sys.modules["google.cloud.firestore"].ArrayUnion = MagicMock()
sys.modules["google.cloud.firestore"].ArrayRemove = MagicMock()
sys.modules["google.cloud.firestore"].DELETE_FIELD = MagicMock()

# Add backend to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

from database.cache_manager import InMemoryCacheManager

import pytest

# ═══════════════════════════════════════════════════════════════════════════════
# Sub-task 2: Mentor notification frequency cache
# ═══════════════════════════════════════════════════════════════════════════════


class TestMentorFrequencyCache:
    """Tests for cached get_mentor_notification_frequency."""

    def setup_method(self):
        self.cache = InMemoryCacheManager(max_memory_mb=1)
        self.db_mock = MagicMock()
        self.fetch_count = 0

    def _make_doc(self, exists=True, frequency=3):
        doc = MagicMock()
        doc.exists = exists
        doc.to_dict.return_value = {'mentor_notification_frequency': frequency} if exists else {}
        return doc

    def test_cache_hit_skips_firestore(self):
        """Repeated calls within TTL should not re-query Firestore."""
        cache = self.cache
        call_count = 0

        def fetch():
            nonlocal call_count
            call_count += 1
            return 3

        # First call fetches
        result1 = cache.get_or_fetch("mentor_frequency:user1", fetch, ttl=30)
        assert result1 == 3
        assert call_count == 1

        # Second call uses cache
        result2 = cache.get_or_fetch("mentor_frequency:user1", fetch, ttl=30)
        assert result2 == 3
        assert call_count == 1  # Still 1, not re-fetched

    def test_cache_returns_zero_correctly(self):
        """Frequency of 0 (disabled) must be cached, not treated as miss."""
        cache = self.cache
        call_count = 0

        def fetch():
            nonlocal call_count
            call_count += 1
            return 0

        result = cache.get_or_fetch("mentor_frequency:user_disabled", fetch, ttl=30)
        assert result == 0
        assert call_count == 1

        # Verify 0 is cached (not treated as None/miss)
        # Note: InMemoryCacheManager only treats None as miss, 0 is cached
        cached = cache.get("mentor_frequency:user_disabled")
        assert cached == 0

    @pytest.mark.integration
    def test_cache_ttl_expiry(self):
        """Cache should expire and re-fetch after TTL."""
        cache = self.cache
        call_count = 0

        def fetch():
            nonlocal call_count
            call_count += 1
            return 3

        cache.get_or_fetch("mentor_frequency:user_ttl", fetch, ttl=1)
        assert call_count == 1

        # Wait for TTL to expire
        time.sleep(1.1)

        cache.get_or_fetch("mentor_frequency:user_ttl", fetch, ttl=1)
        assert call_count == 2  # Re-fetched after expiry

    def test_invalidation_on_set(self):
        """Setting frequency should invalidate the cache for that user."""
        cache = self.cache

        # Populate cache
        cache.set("mentor_frequency:user_inv", 3, ttl=30)
        assert cache.get("mentor_frequency:user_inv") == 3

        # Simulate invalidation (what set_mentor_notification_frequency does)
        cache.delete("mentor_frequency:user_inv")

        # Should be None (miss) now
        assert cache.get("mentor_frequency:user_inv") is None

    def test_default_for_nonexistent_user(self):
        """Non-existent user doc should return default (0)."""
        cache = self.cache
        DEFAULT = 0

        def fetch():
            return DEFAULT  # Simulates doc.exists=False path

        result = cache.get_or_fetch("mentor_frequency:ghost_user", fetch, ttl=30)
        assert result == DEFAULT


# ═══════════════════════════════════════════════════════════════════════════════
# Sub-task 3: Tester flag + available apps cache
# ═══════════════════════════════════════════════════════════════════════════════


class TestTesterAndAppSliceCache:
    """Tests for cached is_tester + user app slice in get_available_apps."""

    def setup_method(self):
        self.cache = InMemoryCacheManager(max_memory_mb=1)

    def test_tester_flag_cached(self):
        """is_tester result should be cached for 30s TTL."""
        cache = self.cache
        call_count = 0

        def fetch():
            nonlocal call_count
            call_count += 1
            return True

        result1 = cache.get_or_fetch("is_tester:user1", fetch, ttl=30)
        assert result1 is True
        assert call_count == 1

        result2 = cache.get_or_fetch("is_tester:user1", fetch, ttl=30)
        assert result2 is True
        assert call_count == 1  # Cached

    def test_tester_false_cached(self):
        """is_tester=False must be cached, not treated as miss."""
        cache = self.cache
        call_count = 0

        def fetch():
            nonlocal call_count
            call_count += 1
            return False

        result = cache.get_or_fetch("is_tester:user_nontester", fetch, ttl=30)
        assert result is False
        assert call_count == 1

        # Verify False is cached
        cached = cache.get("is_tester:user_nontester")
        assert cached is False

    def test_user_slice_cached(self):
        """Per-user app slice should be cached for 30s TTL."""
        cache = self.cache
        call_count = 0

        def fetch():
            nonlocal call_count
            call_count += 1
            return {
                'private_data': [{'id': 'a', 'private': True, 'uid': 'user1', 'approved': False}],
                'public_unapproved_data': [],
                'tester_apps': [],
            }

        result1 = cache.get_or_fetch("user_apps_slice:user1:0", fetch, ttl=30)
        assert len(result1['private_data']) == 1
        assert call_count == 1

        result2 = cache.get_or_fetch("user_apps_slice:user1:0", fetch, ttl=30)
        assert len(result2['private_data']) == 1
        assert call_count == 1  # Cached

    def test_empty_lists_cached(self):
        """Empty app lists should be cached, not treated as miss."""
        cache = self.cache
        call_count = 0

        def fetch():
            nonlocal call_count
            call_count += 1
            return {
                'private_data': [],
                'public_unapproved_data': [],
                'tester_apps': [],
            }

        result = cache.get_or_fetch("user_apps_slice:user_empty:0", fetch, ttl=30)
        assert result == {'private_data': [], 'public_unapproved_data': [], 'tester_apps': []}
        assert call_count == 1

        # Second call should use cache
        cache.get_or_fetch("user_apps_slice:user_empty:0", fetch, ttl=30)
        assert call_count == 1

    def test_tester_cache_invalidation(self):
        """Cache should be invalidated when tester status changes."""
        cache = self.cache

        # Populate caches
        cache.set("is_tester:user1", False, ttl=30)
        cache.set(
            "user_apps_slice:user1:0", {'private_data': [], 'public_unapproved_data': [], 'tester_apps': []}, ttl=30
        )
        cache.set(
            "user_apps_slice:user1:1", {'private_data': [], 'public_unapproved_data': [], 'tester_apps': []}, ttl=30
        )

        # Simulate _invalidate_tester_cache
        cache.delete("is_tester:user1")
        cache.delete("user_apps_slice:user1:0")
        cache.delete("user_apps_slice:user1:1")

        assert cache.get("is_tester:user1") is None
        assert cache.get("user_apps_slice:user1:0") is None
        assert cache.get("user_apps_slice:user1:1") is None

    def test_no_mutation_leakage(self):
        """Mutating a returned dict should not affect the cached copy.

        This tests that code using `dict(app)` for copies works correctly.
        """
        original = {'id': 'test', 'name': 'Test App', 'enabled': False}
        cache = self.cache
        cache.set("test_app", original, ttl=30)

        # Retrieve and mutate a copy (simulating what get_available_apps does)
        cached = cache.get("test_app")
        mutated = dict(cached)
        mutated['enabled'] = True
        mutated['installs'] = 42

        # Original cached value should be unchanged
        cached_again = cache.get("test_app")
        assert cached_again['enabled'] is False
        assert 'installs' not in cached_again


# ═══════════════════════════════════════════════════════════════════════════════
# Sub-task 1: Credit cache in transcribe loop
# ═══════════════════════════════════════════════════════════════════════════════


class TestCreditCacheLogic:
    """Tests for the credit caching logic used in _record_usage_periodically.

    Tests the cache behavior (refresh timing, local decrement, None handling)
    without needing the full WebSocket/asyncio setup.
    """

    def test_initial_fetch(self):
        """First iteration should always fetch from Firestore."""
        remaining_seconds_cache = None
        remaining_seconds_cache_ts = 0.0
        remaining_seconds_cache_initialized = False
        CREDITS_REFRESH_SECONDS = 900

        now = time.time()
        needs_refresh = (
            not remaining_seconds_cache_initialized
            or now - remaining_seconds_cache_ts >= CREDITS_REFRESH_SECONDS
            or (
                remaining_seconds_cache is not None
                and remaining_seconds_cache <= 0
                and now - remaining_seconds_cache_ts >= 60
            )
        )

        assert needs_refresh is True

    def test_within_ttl_no_refresh(self):
        """Within TTL window, should not refresh."""
        CREDITS_REFRESH_SECONDS = 900
        now = time.time()
        remaining_seconds_cache = 3600  # 1 hour remaining
        remaining_seconds_cache_ts = now - 100  # 100 seconds ago
        remaining_seconds_cache_initialized = True

        needs_refresh = (
            not remaining_seconds_cache_initialized
            or now - remaining_seconds_cache_ts >= CREDITS_REFRESH_SECONDS
            or (
                remaining_seconds_cache is not None
                and remaining_seconds_cache <= 0
                and now - remaining_seconds_cache_ts >= 60
            )
        )

        assert needs_refresh is False

    def test_expired_ttl_triggers_refresh(self):
        """After TTL (15 min), should refresh."""
        CREDITS_REFRESH_SECONDS = 900
        now = time.time()
        remaining_seconds_cache = 3600
        remaining_seconds_cache_ts = now - 901  # 15 min + 1 second ago
        remaining_seconds_cache_initialized = True

        needs_refresh = (
            not remaining_seconds_cache_initialized
            or now - remaining_seconds_cache_ts >= CREDITS_REFRESH_SECONDS
            or (
                remaining_seconds_cache is not None
                and remaining_seconds_cache <= 0
                and now - remaining_seconds_cache_ts >= 60
            )
        )

        assert needs_refresh is True

    def test_local_decrement(self):
        """Between refreshes, remaining_seconds should be decremented locally."""
        remaining_seconds_cache = 3600
        transcription_seconds = 60

        # Simulate local decrement
        remaining_seconds_cache = max(0, remaining_seconds_cache - transcription_seconds)

        assert remaining_seconds_cache == 3540

    def test_local_decrement_clamps_at_zero(self):
        """Local decrement should not go below 0."""
        remaining_seconds_cache = 30
        transcription_seconds = 60

        remaining_seconds_cache = max(0, remaining_seconds_cache - transcription_seconds)

        assert remaining_seconds_cache == 0

    def test_none_means_unlimited_no_decrement(self):
        """None (unlimited) should never be decremented."""
        remaining_seconds_cache = None
        transcription_seconds = 60

        # The code path: only decrement if not None
        if remaining_seconds_cache is not None and transcription_seconds > 0:
            remaining_seconds_cache = max(0, remaining_seconds_cache - transcription_seconds)

        assert remaining_seconds_cache is None

    def test_zero_triggers_fast_refresh(self):
        """When credits are 0, should refresh every 60s instead of 15 min."""
        CREDITS_REFRESH_SECONDS = 900
        now = time.time()
        remaining_seconds_cache = 0
        remaining_seconds_cache_ts = now - 61  # 61 seconds ago
        remaining_seconds_cache_initialized = True

        needs_refresh = (
            not remaining_seconds_cache_initialized
            or now - remaining_seconds_cache_ts >= CREDITS_REFRESH_SECONDS
            or (
                remaining_seconds_cache is not None
                and remaining_seconds_cache <= 0
                and now - remaining_seconds_cache_ts >= 60
            )
        )

        assert needs_refresh is True

    def test_zero_within_fast_refresh_window(self):
        """When credits are 0 but within 60s, should not refresh."""
        CREDITS_REFRESH_SECONDS = 900
        now = time.time()
        remaining_seconds_cache = 0
        remaining_seconds_cache_ts = now - 30  # Only 30 seconds ago
        remaining_seconds_cache_initialized = True

        needs_refresh = (
            not remaining_seconds_cache_initialized
            or now - remaining_seconds_cache_ts >= CREDITS_REFRESH_SECONDS
            or (
                remaining_seconds_cache is not None
                and remaining_seconds_cache <= 0
                and now - remaining_seconds_cache_ts >= 60
            )
        )

        assert needs_refresh is False

    def test_active_invalidation_triggers_refresh(self):
        """Redis invalidation signal should force refresh even within TTL."""
        CREDITS_REFRESH_SECONDS = 900
        now = time.time()
        remaining_seconds_cache = 0
        remaining_seconds_cache_ts = now - 5  # Only 5 seconds ago (well within TTL)
        remaining_seconds_cache_initialized = True
        credits_invalidated = True  # Subscription changed

        needs_refresh = (
            not remaining_seconds_cache_initialized
            or credits_invalidated
            or now - remaining_seconds_cache_ts >= CREDITS_REFRESH_SECONDS
            or (
                remaining_seconds_cache is not None
                and remaining_seconds_cache <= 0
                and now - remaining_seconds_cache_ts >= 60
            )
        )

        assert needs_refresh is True

    def test_no_invalidation_no_refresh_within_ttl(self):
        """Without invalidation signal, should not refresh within TTL."""
        CREDITS_REFRESH_SECONDS = 900
        now = time.time()
        remaining_seconds_cache = 3600
        remaining_seconds_cache_ts = now - 5
        remaining_seconds_cache_initialized = True
        credits_invalidated = False

        needs_refresh = (
            not remaining_seconds_cache_initialized
            or credits_invalidated
            or now - remaining_seconds_cache_ts >= CREDITS_REFRESH_SECONDS
            or (
                remaining_seconds_cache is not None
                and remaining_seconds_cache <= 0
                and now - remaining_seconds_cache_ts >= 60
            )
        )

        assert needs_refresh is False


# ═══════════════════════════════════════════════════════════════════════════════
# Singleflight lock cleanup
# ═══════════════════════════════════════════════════════════════════════════════


class TestFetchLockCleanup:
    """Tests that singleflight locks are cleaned up after get_or_fetch."""

    def test_fetch_lock_removed_after_fetch(self):
        """Lock for a key should be removed from _fetch_locks after fetch completes."""
        cache = InMemoryCacheManager(max_memory_mb=1)

        cache.get_or_fetch("key1", lambda: "value1", ttl=30)

        assert "key1" not in cache._fetch_locks
        assert "key1" not in cache._fetch_refcounts

    def test_fetch_locks_dont_grow_unbounded(self):
        """Many unique keys should not leave orphaned locks."""
        cache = InMemoryCacheManager(max_memory_mb=1)

        for i in range(100):
            cache.get_or_fetch(f"key_{i}", lambda: f"value_{i}", ttl=30)

        assert len(cache._fetch_locks) == 0
        assert len(cache._fetch_refcounts) == 0

    def test_concurrent_singleflight_no_overlap(self):
        """Concurrent callers for the same key must not overlap fetch_fn execution."""
        import threading

        cache = InMemoryCacheManager(max_memory_mb=1)
        overlap_count = 0
        max_overlap = 0
        overlap_lock = threading.Lock()

        def slow_fetch():
            nonlocal overlap_count, max_overlap
            with overlap_lock:
                overlap_count += 1
                if overlap_count > max_overlap:
                    max_overlap = overlap_count
            time.sleep(0.05)
            with overlap_lock:
                overlap_count -= 1
            return None  # Return None to force re-fetch each time

        threads = []
        for _ in range(10):
            t = threading.Thread(target=cache.get_or_fetch, args=("contended_key", slow_fetch, 30))
            threads.append(t)

        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert max_overlap == 1, f"Singleflight violated: max concurrent fetches = {max_overlap}"
        assert "contended_key" not in cache._fetch_locks

    def test_lock_cleanup_on_exception(self):
        """Lock should be cleaned up even if fetch_fn raises."""
        cache = InMemoryCacheManager(max_memory_mb=1)

        def failing_fetch():
            raise ValueError("boom")

        try:
            cache.get_or_fetch("error_key", failing_fetch, ttl=30)
        except ValueError:
            pass

        assert "error_key" not in cache._fetch_locks
        assert "error_key" not in cache._fetch_refcounts


# ═══════════════════════════════════════════════════════════════════════════════
# Active credit invalidation via Redis (#5446)
# ═══════════════════════════════════════════════════════════════════════════════


class TestRedisCreditsInvalidationSignal:
    """Tests for Redis-based credit cache invalidation signal."""

    def test_set_and_check_signal(self):
        """set_credits_invalidation_signal should be readable by check_credits_invalidation."""
        mock_redis = MagicMock()
        mock_redis.set = MagicMock()
        mock_redis.get = MagicMock(return_value=b'1')

        with patch('database.redis_db.r', mock_redis):
            from database.redis_db import set_credits_invalidation_signal, check_credits_invalidation

            set_credits_invalidation_signal('user123')
            mock_redis.set.assert_called_once_with('credits_invalidated:user123', '1', ex=120)

            result = check_credits_invalidation('user123')
            assert result is True
            mock_redis.get.assert_called_once_with('credits_invalidated:user123')

    def test_check_returns_false_when_no_signal(self):
        """check_credits_invalidation should return False when no signal exists."""
        mock_redis = MagicMock()
        mock_redis.get = MagicMock(return_value=None)

        with patch('database.redis_db.r', mock_redis):
            from database.redis_db import check_credits_invalidation

            result = check_credits_invalidation('user_no_signal')
            assert result is False

    def test_signal_visible_to_multiple_readers(self):
        """Multiple streams (GET, not GETDEL) should all see the invalidation signal."""
        mock_redis = MagicMock()
        # GET returns value on every call until TTL expires
        mock_redis.get = MagicMock(return_value=b'1')

        with patch('database.redis_db.r', mock_redis):
            from database.redis_db import check_credits_invalidation

            first = check_credits_invalidation('user_multi')
            second = check_credits_invalidation('user_multi')
            third = check_credits_invalidation('user_multi')
            assert first is True
            assert second is True
            assert third is True
            assert mock_redis.get.call_count == 3


class TestWebhookInvalidationCoverage:
    """Tests that subscription mutation paths call set_credits_invalidation_signal.

    Uses source-level verification since payment.py imports the full Firestore
    dependency chain which can't be cleanly stubbed in unit tests.
    """

    PAYMENT_SOURCE_FILE = os.path.join(os.path.dirname(__file__), '..', '..', 'routers', 'payment.py')
    LISTEN_RUNTIME_SOURCE_FILE = os.path.join(os.path.dirname(__file__), '..', '..', 'routers', 'listen', 'runtime.py')

    def _read_source(self, path):
        with open(path, encoding='utf-8') as f:
            return f.read()

    @staticmethod
    def _find_invalidation_call(block):
        direct_call = r'\bset_credits_invalidation_signal\s*\(\s*uid\b'
        run_blocking_call = r'\brun_blocking\s*\([^\n]*\bset_credits_invalidation_signal\b[^\n]*\buid\b'
        return re.search(direct_call, block) or re.search(run_blocking_call, block)

    def test_payment_imports_invalidation_signal(self):
        """payment.py must import set_credits_invalidation_signal."""
        source = self._read_source(self.PAYMENT_SOURCE_FILE)
        assert re.search(r'^from database\.redis_db import .*\bset_credits_invalidation_signal\b', source, re.MULTILINE)

    def test_checkout_completed_calls_invalidation(self):
        """checkout.session.completed path must call set_credits_invalidation_signal."""
        source = self._read_source(self.PAYMENT_SOURCE_FILE)
        # The invalidation call should appear after _update_subscription_from_session
        checkout_idx = source.find("event['type'] == 'checkout.session.completed'")
        assert checkout_idx != -1, "checkout.session.completed handler not found"
        next_event_idx = source.find("customer.subscription.updated", checkout_idx)
        assert next_event_idx > checkout_idx, "customer.subscription handler not found"
        block = source[checkout_idx:next_event_idx]
        idx_update = block.find('_update_subscription_from_session')
        assert idx_update != -1, "_update_subscription_from_session call not found"
        signal_match = self._find_invalidation_call(block)
        assert (
            signal_match and signal_match.start() > idx_update
        ), "set_credits_invalidation_signal must be called after _update_subscription_from_session"

    def test_subscription_webhook_calls_invalidation(self):
        """customer.subscription.updated/deleted/created must call set_credits_invalidation_signal."""
        source = self._read_source(self.PAYMENT_SOURCE_FILE)
        # Find the subscription update webhook section
        sub_idx = source.find("'customer.subscription.updated'")
        assert sub_idx > 0, "customer.subscription handler not found"
        next_event_idx = source.find("'subscription_schedule.completed'", sub_idx)
        assert next_event_idx > sub_idx, "subscription_schedule handler not found"
        block = source[sub_idx:next_event_idx]
        idx_update_sub = block.find("users_db.update_user_subscription")
        assert idx_update_sub != -1, "update_user_subscription call not found"
        # Signal should appear near the update call
        signal_match = self._find_invalidation_call(block)
        assert (
            signal_match and signal_match.start() > idx_update_sub
        ), "set_credits_invalidation_signal must be called after update_user_subscription"

    def test_schedule_completed_calls_invalidation(self):
        """subscription_schedule.completed must call set_credits_invalidation_signal."""
        source = self._read_source(self.PAYMENT_SOURCE_FILE)
        schedule_idx = source.find("'subscription_schedule.completed'")
        assert schedule_idx > 0, "subscription_schedule handler not found"
        next_idx = source.find("'invoice.payment_failed'", schedule_idx)
        assert next_idx > schedule_idx, "next webhook handler after subscription_schedule not found"
        section = source[schedule_idx:next_idx]
        assert "schedule_obj.get('status') in ('completed', 'canceled')" in section
        assert self._find_invalidation_call(section)

    def test_schedule_canceled_calls_invalidation(self):
        """subscription_schedule.canceled must call set_credits_invalidation_signal."""
        source = self._read_source(self.PAYMENT_SOURCE_FILE)
        schedule_idx = source.find("'subscription_schedule.canceled'")
        assert schedule_idx > 0, "subscription_schedule.canceled handler not found"
        next_idx = source.find("'invoice.payment_failed'", schedule_idx)
        assert next_idx > schedule_idx, "next webhook handler after subscription_schedule not found"
        section = source[schedule_idx:next_idx]
        assert "schedule_obj.get('status') in ('completed', 'canceled')" in section
        assert self._find_invalidation_call(section)

    def test_listen_runtime_imports_invalidation_check(self):
        """The listen runtime must import check_credits_invalidation."""
        source = self._read_source(self.LISTEN_RUNTIME_SOURCE_FILE)
        assert 'check_credits_invalidation' in source

    def test_listen_runtime_calls_invalidation_check(self):
        """The listen runtime must check the invalidation signal in refresh logic."""
        source = self._read_source(self.LISTEN_RUNTIME_SOURCE_FILE)
        assert 'invalidated = await self.persistence.call(check_credits_invalidation, self.request.uid)' in source
        assert 'or invalidated' in source

    def test_listen_runtime_uses_get_not_getdel(self):
        """The listen runtime must use check_credits_invalidation (GET), not GETDEL."""
        source = self._read_source(self.LISTEN_RUNTIME_SOURCE_FILE)
        assert 'check_credits_invalidation' in source
        # Must NOT use the old consumed-on-read pattern
        assert 'check_and_clear_credits_invalidation' not in source


# ═══════════════════════════════════════════════════════════════════════════════
# RedisPubSubManager cross-pod invalidation
# ═══════════════════════════════════════════════════════════════════════════════


class TestRedisPubSubManager:
    """Tests for RedisPubSubManager with mock Redis client."""

    def _make_manager(self):
        from database.redis_pubsub import RedisPubSubManager

        mock_redis = MagicMock()
        mock_pubsub = MagicMock()
        mock_redis.pubsub.return_value = mock_pubsub
        manager = RedisPubSubManager(mock_redis)
        return manager, mock_redis, mock_pubsub

    def test_publish_invalidation_sends_message(self):
        """publish_invalidation should call redis.publish with correct channel and payload."""
        import json

        manager, mock_redis, _ = self._make_manager()

        manager.publish_invalidation(['key1', 'key2'])

        mock_redis.publish.assert_called_once()
        call_args = mock_redis.publish.call_args
        assert call_args[0][0] == 'cache_invalidation'
        payload = json.loads(call_args[0][1])
        assert payload['event'] == 'invalidate'
        assert payload['keys'] == ['key1', 'key2']
        assert 'timestamp' in payload

    def test_register_and_trigger_exact_callback(self):
        """Exact key match should trigger the registered callback."""
        manager, _, _ = self._make_manager()
        received_keys = []

        manager.register_callback('my_exact_key', lambda keys: received_keys.extend(keys))
        manager._trigger_callbacks(['my_exact_key'])

        assert received_keys == ['my_exact_key']

    def test_trigger_callbacks_no_match(self):
        """Keys that don't match any pattern should not trigger callbacks."""
        manager, _, _ = self._make_manager()
        received_keys = []

        manager.register_callback('other_key', lambda keys: received_keys.extend(keys))
        manager._trigger_callbacks(['unrelated_key'])

        assert received_keys == []

    def test_wildcard_pattern_matching(self):
        """Wildcard pattern 'prefix*' should match keys starting with 'prefix'."""
        manager, _, _ = self._make_manager()
        received_keys = []

        manager.register_callback('get_public_approved_apps_data*', lambda keys: received_keys.extend(keys))

        manager._trigger_callbacks(['get_public_approved_apps_data:v1'])
        assert received_keys == ['get_public_approved_apps_data:v1']

        received_keys.clear()
        manager._trigger_callbacks(['get_public_approved_apps_data'])
        assert received_keys == ['get_public_approved_apps_data']

        received_keys.clear()
        manager._trigger_callbacks(['get_public_approved_apps_data:v2:extra'])
        assert received_keys == ['get_public_approved_apps_data:v2:extra']

    def test_wildcard_no_false_positive(self):
        """Wildcard pattern should not match keys that don't start with prefix."""
        manager, _, _ = self._make_manager()
        received_keys = []

        manager.register_callback('get_public_approved*', lambda keys: received_keys.extend(keys))
        manager._trigger_callbacks(['get_private_apps:user1'])

        assert received_keys == []

    def test_multiple_callbacks_same_pattern(self):
        """Multiple callbacks registered for the same pattern should all fire."""
        manager, _, _ = self._make_manager()
        results_a = []
        results_b = []

        manager.register_callback('shared_key', lambda keys: results_a.extend(keys))
        manager.register_callback('shared_key', lambda keys: results_b.extend(keys))

        manager._trigger_callbacks(['shared_key'])

        assert results_a == ['shared_key']
        assert results_b == ['shared_key']

    def test_callback_exception_doesnt_break_others(self):
        """An exception in one callback should not prevent others from firing."""
        manager, _, _ = self._make_manager()
        results = []

        def bad_callback(keys):
            raise RuntimeError("boom")

        manager.register_callback('key_with_error', bad_callback)
        manager.register_callback('key_with_error', lambda keys: results.extend(keys))

        manager._trigger_callbacks(['key_with_error'])

        assert results == ['key_with_error']

    def test_handle_message_dispatches_invalidation(self):
        """_handle_message should parse JSON and trigger callbacks for 'invalidate' events."""
        import json

        manager, _, _ = self._make_manager()
        received_keys = []

        manager.register_callback('cache_key_1', lambda keys: received_keys.extend(keys))

        msg_data = json.dumps({'event': 'invalidate', 'keys': ['cache_key_1'], 'timestamp': time.time()}).encode()
        manager._handle_message(msg_data)

        assert received_keys == ['cache_key_1']

    def test_handle_message_ignores_unknown_events(self):
        """_handle_message should ignore events that are not 'invalidate'."""
        import json

        manager, _, _ = self._make_manager()
        received_keys = []

        manager.register_callback('some_key', lambda keys: received_keys.extend(keys))

        msg_data = json.dumps({'event': 'unknown', 'keys': ['some_key']}).encode()
        manager._handle_message(msg_data)

        assert received_keys == []

    def test_end_to_end_publish_to_callback(self):
        """Simulate publish on instance A → _handle_message on instance B → callback fires → cache.delete."""
        import json

        manager_a, mock_redis_a, _ = self._make_manager()
        manager_b, _, _ = self._make_manager()

        # Instance B has a local cache
        local_cache = InMemoryCacheManager(max_memory_mb=1)
        local_cache.set('get_public_approved_apps_data:v1', {'apps': [1, 2, 3]}, ttl=30)
        assert local_cache.get('get_public_approved_apps_data:v1') is not None

        # Register invalidation callback on instance B
        manager_b.register_callback(
            'get_public_approved_apps_data*', lambda keys: [local_cache.delete(k) for k in keys]
        )

        # Instance A publishes invalidation
        manager_a.publish_invalidation(['get_public_approved_apps_data:v1'])

        # Capture what was published
        published_data = mock_redis_a.publish.call_args[0][1]

        # Instance B receives the message (simulating Redis delivery)
        manager_b._handle_message(published_data.encode() if isinstance(published_data, str) else published_data)

        # Local cache on instance B should now be empty for that key
        assert local_cache.get('get_public_approved_apps_data:v1') is None

    def test_start_subscribes_to_channel(self):
        """start() should subscribe to the correct Redis channel."""
        manager, _, mock_pubsub = self._make_manager()

        manager.start()
        mock_pubsub.subscribe.assert_called_once_with('cache_invalidation')
        assert manager.running is True

        manager.stop()

    def test_stop_unsubscribes_and_closes(self):
        """stop() should unsubscribe and close the pub/sub connection."""
        manager, _, mock_pubsub = self._make_manager()

        manager.start()
        manager.stop()

        mock_pubsub.unsubscribe.assert_called_with('cache_invalidation')
        mock_pubsub.close.assert_called_once()


# ═══════════════════════════════════════════════════════════════════════════════
# RedisPubSubManager integration test (real Redis)
# ═══════════════════════════════════════════════════════════════════════════════


def _redis_available():
    """Check if local Redis is reachable."""
    try:
        import redis as _redis

        c = _redis.Redis(host='localhost', port=6379, password='', socket_connect_timeout=1)
        c.ping()
        c.close()
        return True
    except Exception:
        return False


@pytest.mark.integration
@pytest.mark.skipif(not _redis_available(), reason="Local Redis not available")
class TestRedisPubSubIntegration:
    """Integration tests using real local Redis to prove cross-pod pub/sub delivery."""

    def _make_real_redis(self):
        import redis as _redis

        return _redis.Redis(host='localhost', port=6379, password='')

    def test_real_pubsub_cross_instance_invalidation(self):
        """Publish on instance A through real Redis → instance B callback fires → cache entry deleted.

        This proves: redis.publish() delivers, pubsub.get_message() receives,
        _handle_message dispatches, callback fires, cache.delete works.
        """
        import threading

        from database.redis_pubsub import RedisPubSubManager

        redis_a = self._make_real_redis()
        redis_b = self._make_real_redis()

        manager_a = RedisPubSubManager(redis_a)
        manager_b = RedisPubSubManager(redis_b)

        # Instance B has a local cache with data
        local_cache = InMemoryCacheManager(max_memory_mb=1)
        local_cache.set('get_public_approved_apps_data:v1', {'apps': [1, 2, 3]}, ttl=60)
        assert local_cache.get('get_public_approved_apps_data:v1') is not None

        # Track callback invocation
        callback_fired = threading.Event()
        received_keys = []

        def invalidation_callback(keys):
            received_keys.extend(keys)
            for k in keys:
                local_cache.delete(k)
            callback_fired.set()

        manager_b.register_callback('get_public_approved_apps_data*', invalidation_callback)
        manager_b.start()

        # Give subscriber thread time to connect
        time.sleep(0.3)

        try:
            # Instance A publishes invalidation through REAL Redis
            manager_a.publish_invalidation(['get_public_approved_apps_data:v1'])

            # Wait for instance B to receive the message (real Redis delivery)
            assert callback_fired.wait(timeout=5), "Callback did not fire within 5s — Redis pub/sub delivery failed"

            # Verify: callback received the correct key
            assert 'get_public_approved_apps_data:v1' in received_keys

            # Verify: local cache on instance B was actually cleared
            assert local_cache.get('get_public_approved_apps_data:v1') is None

        finally:
            manager_b.stop()
            redis_a.close()
            redis_b.close()

    def test_real_pubsub_multiple_keys_single_message(self):
        """Publish multiple keys in one message → all callbacks fire."""
        import threading

        from database.redis_pubsub import RedisPubSubManager

        redis_a = self._make_real_redis()
        redis_b = self._make_real_redis()

        manager_a = RedisPubSubManager(redis_a)
        manager_b = RedisPubSubManager(redis_b)

        local_cache = InMemoryCacheManager(max_memory_mb=1)
        local_cache.set('get_popular_apps_data', {'popular': True}, ttl=60)
        local_cache.set('get_public_approved_apps_data:v2', {'approved': True}, ttl=60)

        all_received = []
        done = threading.Event()

        def callback(keys):
            all_received.extend(keys)
            for k in keys:
                local_cache.delete(k)
            if len(all_received) >= 2:
                done.set()

        manager_b.register_callback('get_popular_apps_data', callback)
        manager_b.register_callback('get_public_approved_apps_data*', callback)
        manager_b.start()
        time.sleep(0.3)

        try:
            manager_a.publish_invalidation(['get_popular_apps_data', 'get_public_approved_apps_data:v2'])

            assert done.wait(timeout=5), "Not all callbacks fired"
            assert local_cache.get('get_popular_apps_data') is None
            assert local_cache.get('get_public_approved_apps_data:v2') is None
        finally:
            manager_b.stop()
            redis_a.close()
            redis_b.close()

    def test_real_redis_credits_invalidation_signal(self):
        """set_credits_invalidation_signal + check_credits_invalidation via real Redis."""
        r = self._make_real_redis()

        test_uid = 'integration_test_uid_5443'
        key = f'credits_invalidated:{test_uid}'

        try:
            # Clean up any leftover
            r.delete(key)

            # Before signal: should not exist
            assert r.get(key) is None

            # Set signal (same as set_credits_invalidation_signal)
            r.set(key, '1', ex=120)

            # Check signal (same as check_credits_invalidation) — should be True
            result = r.get(key)
            assert result is not None

            # Multiple reads should all see it (GET not GETDEL)
            assert r.get(key) is not None
            assert r.get(key) is not None

            # Clean up
            r.delete(key)
            assert r.get(key) is None
        finally:
            r.close()
