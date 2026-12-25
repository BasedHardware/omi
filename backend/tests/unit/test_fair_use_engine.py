"""Tests for the fair-use engine (utils/fair_use.py).

``utils.fair_use`` imports cleanly (its dependencies defer client construction),
so we patch the module-level ``redis_client`` and ``fair_use_db`` attributes via
an autouse ``monkeypatch`` fixture instead of mutating ``sys.modules`` at module
scope. See ``backend/docs/test_isolation.md`` (Tier-2 sanctioned seams).
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

import utils.fair_use as fair_use_mod
from models.fair_use import SoftCapTrigger
from models.users import PlanType

# Module-level fakes patched onto the module under test by the autouse fixture
# below. Tests mutate these directly (e.g. ``_mock_redis.zrangebyscore...``);
# because the fixture points the production attributes at these very objects,
# those mutations are visible to the code under test for the duration of each
# test and reverted automatically on teardown.
_mock_redis = MagicMock(name='redis_client')
_fair_use_db = MagicMock(name='fair_use_db')
_fair_use_db.get_fair_use_state = MagicMock(return_value={})
_fair_use_db.update_fair_use_state = MagicMock()
_fair_use_db.create_fair_use_event = MagicMock(return_value='evt-123')
_fair_use_db.get_fair_use_events = MagicMock(return_value=[{'case_ref': 'FU-TEST01'}])
_fair_use_db.get_violation_counts = MagicMock(return_value={'violation_count_7d': 0, 'violation_count_30d': 0})


@pytest.fixture(autouse=True)
def _patch_fair_use_deps(monkeypatch):
    _mock_redis.eval.side_effect = None
    monkeypatch.setattr(fair_use_mod, 'redis_client', _mock_redis)
    monkeypatch.setattr(fair_use_mod, 'fair_use_db', _fair_use_db)
    monkeypatch.setattr(fair_use_mod, 'fair_use_caps_for_user', lambda _uid: fair_use_mod.fair_use_caps_for_plan())
    # The record_fallback patch is applied per-test (see
    # TestNormalizeExpiredRestrictionState.setup_method) and restored here so
    # it cannot leak into other test classes.
    yield
    monkeypatch.undo()


class TestRecordSpeechMs:
    """Test Redis recording of speech milliseconds."""

    def setup_method(self):
        _mock_redis.reset_mock()
        _mock_redis.pipeline.side_effect = None
        _mock_redis.pipeline.return_value = MagicMock()
        _mock_redis.zrangebyscore.return_value = []

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    def test_records_positive_speech(self):
        pipe = MagicMock()
        _mock_redis.pipeline.return_value = pipe
        fair_use_mod.record_speech_ms('user1', 5000)
        assert pipe.hincrby.called
        assert pipe.zadd.called
        assert pipe.execute.called

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    def test_content_id_uses_atomic_once_increment(self):
        fair_use_mod.record_speech_ms('user1', 5000, source='sync_backfill', idempotency_key='content-1')

        _mock_redis.eval.assert_called_once()
        args = _mock_redis.eval.call_args.args
        assert args[1] == 3
        assert args[2].endswith(':sync_backfill:user1:content-1')
        assert args[3].startswith('fair_use:v2:bucket:sync_backfill:user1')
        assert not _mock_redis.pipeline.return_value.execute.called

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    def test_durable_content_metering_propagates_redis_failure(self):
        _mock_redis.eval.side_effect = RuntimeError('redis unavailable')

        with pytest.raises(RuntimeError, match='redis unavailable'):
            fair_use_mod.record_speech_ms(
                'user1',
                5000,
                source='sync_backfill',
                idempotency_key='content-1',
                raise_on_error=True,
            )

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    def test_custom_stt_lane_records_under_its_own_keys(self):
        """#7690: custom-STT speech is metered in an isolated lane, never
        coerced into the live-enforced realtime lane."""
        pipe = MagicMock()
        _mock_redis.pipeline.return_value = pipe
        fair_use_mod.record_speech_ms('user1', 5000, source='custom_stt')
        bucket_key = pipe.hincrby.call_args.args[0]
        zset_key = pipe.zadd.call_args.args[0]
        assert bucket_key == 'fair_use:v2:bucket:custom_stt:user1'
        assert zset_key == 'fair_use:v2:speech:custom_stt:user1'

    def test_custom_stt_source_is_valid_and_outside_live_enforcement(self):
        """#7690: the lane must exist (unknown sources coerce to realtime,
        which would gate exempt users) and must stay out of the live meter."""
        assert fair_use_mod._normalize_speech_source('custom_stt') == 'custom_stt'
        assert fair_use_mod._normalize_speech_source('not-a-lane') == 'realtime'
        assert 'custom_stt' not in fair_use_mod.LIVE_SPEECH_SOURCES

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    def test_ignores_zero_speech(self):
        pipe = MagicMock()
        _mock_redis.pipeline.return_value = pipe
        fair_use_mod.record_speech_ms('user1', 0)
        assert not pipe.execute.called

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    def test_ignores_negative_speech(self):
        pipe = MagicMock()
        _mock_redis.pipeline.return_value = pipe
        fair_use_mod.record_speech_ms('user1', -100)
        assert not pipe.execute.called

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', False)
    def test_noop_when_disabled(self):
        pipe = MagicMock()
        _mock_redis.pipeline.return_value = pipe
        fair_use_mod.record_speech_ms('user1', 5000)
        assert not pipe.execute.called

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    def test_handles_redis_error(self):
        _mock_redis.pipeline.side_effect = Exception('Redis down')
        # Should not raise
        fair_use_mod.record_speech_ms('user1', 5000)

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    def test_prunes_stale_hash_fields(self):
        """Stale bucket hash fields are pruned alongside stale zset members."""
        pipe = MagicMock()
        _mock_redis.pipeline.return_value = pipe
        # Simulate stale members returned by zrangebyscore
        _mock_redis.zrangebyscore.return_value = [b'100', b'101']
        fair_use_mod.record_speech_ms('user1', 5000)
        # hdel should be called to prune the stale hash fields
        pipe.hdel.assert_called_once()
        args = pipe.hdel.call_args[0]
        assert '100' in args
        assert '101' in args

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    def test_no_hdel_when_no_stale_members(self):
        """No hdel when there are no stale bucket members to prune."""
        pipe = MagicMock()
        _mock_redis.pipeline.return_value = pipe
        _mock_redis.zrangebyscore.return_value = []
        fair_use_mod.record_speech_ms('user1', 5000)
        assert not pipe.hdel.called

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    def test_expire_set_on_both_keys(self):
        """Both bucket hash and zset keys get expire() with FAIR_USE_REDIS_RETENTION_SECONDS."""
        pipe = MagicMock()
        _mock_redis.pipeline.return_value = pipe
        fair_use_mod.record_speech_ms('user1', 5000)
        # expire should be called twice: once for bucket hash, once for zset
        expire_calls = [c for c in pipe.expire.call_args_list]
        assert len(expire_calls) == 2
        # Both should use the retention seconds
        for call in expire_calls:
            assert call[0][1] == fair_use_mod.FAIR_USE_REDIS_RETENTION_SECONDS

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    def test_cutoff_boundary_zrangebyscore_args(self):
        """Pruning fetches an inclusive, bounded stale-member batch."""
        import time

        pipe = MagicMock()
        _mock_redis.pipeline.return_value = pipe
        _mock_redis.zrangebyscore.return_value = [b'old-minute-1', b'old-minute-2']
        fair_use_mod.record_speech_ms('user1', 5000)
        # Verify zrangebyscore was called with correct cutoff
        zrange_call = _mock_redis.zrangebyscore.call_args
        assert zrange_call is not None
        # Args: (zset_key, min_score=0, max_score=cutoff_ts)
        _key, min_score, max_score = zrange_call[0]
        assert min_score == 0
        assert zrange_call.kwargs == {'start': 0, 'num': 128}
        # cutoff = now - RETENTION; max_score should be close to that
        expected_cutoff = int(time.time()) - fair_use_mod.FAIR_USE_REDIS_RETENTION_SECONDS
        assert abs(max_score - expected_cutoff) <= 2  # within 2s tolerance
        assert pipe.zrem.call_args_list == [
            ((fair_use_mod._redis_key('user1', 'realtime'), b'old-minute-1'),),
            ((fair_use_mod._redis_key('user1', 'realtime'), b'old-minute-2'),),
        ]
        assert pipe.hdel.call_args.args[1:] == ('old-minute-1', 'old-minute-2')


class TestGetRollingSpeechMs:
    """Test rolling window speech totals from Redis."""

    def setup_method(self):
        _mock_redis.reset_mock()

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    def test_returns_zeros_when_no_data(self):
        _mock_redis.zrangebyscore.return_value = []
        result = fair_use_mod.get_rolling_speech_ms('user1')
        assert result == {'daily_ms': 0, 'three_day_ms': 0, 'weekly_ms': 0}

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', False)
    def test_returns_zeros_when_disabled(self):
        result = fair_use_mod.get_rolling_speech_ms('user1')
        assert result == {'daily_ms': 0, 'three_day_ms': 0, 'weekly_ms': 0}

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_BUCKET_SECONDS', 60)
    def test_aggregates_buckets_correctly(self):
        import time

        now = int(time.time())
        # Bucket from 1 hour ago (within daily window)
        recent_bucket = str((now - 3600) // 60)
        # Bucket from 2 days ago (within 3-day window, outside daily)
        two_day_bucket = str((now - 2 * 86400) // 60)
        # Bucket from 5 days ago (within weekly, outside 3-day)
        five_day_bucket = str((now - 5 * 86400) // 60)

        _mock_redis.zrangebyscore.side_effect = [
            [recent_bucket.encode(), two_day_bucket.encode(), five_day_bucket.encode()],
            [],
            [],
        ]
        _mock_redis.hmget.return_value = [b'1000', b'2000', b'3000']

        result = fair_use_mod.get_rolling_speech_ms('user1')

        assert result['daily_ms'] == 1000
        assert result['three_day_ms'] == 3000  # 1000 + 2000
        assert result['weekly_ms'] == 6000  # 1000 + 2000 + 3000

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    def test_live_totals_include_legacy_meter_during_ttl_transition(self):
        now_bucket = str(int(__import__('time').time()) // fair_use_mod.FAIR_USE_BUCKET_SECONDS)
        _mock_redis.zrangebyscore.side_effect = [[], [], [now_bucket.encode()]]
        _mock_redis.hmget.return_value = [b'4000']

        result = fair_use_mod.get_rolling_speech_ms('user1')

        assert result['daily_ms'] == 4000


class TestCheckSoftCaps:
    """Test soft cap violation detection."""

    def setup_method(self):
        _mock_redis.reset_mock()

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_KILL_SWITCH', False)
    @patch.object(fair_use_mod, 'FAIR_USE_EXEMPT_UIDS', set())
    @patch.object(fair_use_mod, 'get_rolling_speech_ms')
    def test_no_violation_under_caps(self, mock_speech):
        mock_speech.return_value = {'daily_ms': 1000, 'three_day_ms': 2000, 'weekly_ms': 3000}
        result = fair_use_mod.check_soft_caps('user1')
        assert result == []

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_KILL_SWITCH', False)
    @patch.object(fair_use_mod, 'FAIR_USE_EXEMPT_UIDS', set())
    @patch.object(fair_use_mod, 'FAIR_USE_DAILY_SPEECH_MS', 7200000)
    @patch.object(fair_use_mod, 'get_rolling_speech_ms')
    def test_daily_cap_triggered(self, mock_speech):
        mock_speech.return_value = {'daily_ms': 8000000, 'three_day_ms': 8000000, 'weekly_ms': 8000000}
        result = fair_use_mod.check_soft_caps('user1')
        triggers = [t['trigger'] for t in result]
        assert SoftCapTrigger.DAILY in triggers

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_KILL_SWITCH', False)
    @patch.object(fair_use_mod, 'FAIR_USE_EXEMPT_UIDS', {'exempt-user'})
    @patch.object(fair_use_mod, 'get_rolling_speech_ms')
    def test_exempt_user_never_triggered(self, mock_speech):
        mock_speech.return_value = {'daily_ms': 999999999, 'three_day_ms': 999999999, 'weekly_ms': 999999999}
        result = fair_use_mod.check_soft_caps('exempt-user')
        assert result == []

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_KILL_SWITCH', True)
    def test_kill_switch_disables_caps(self):
        result = fair_use_mod.check_soft_caps('user1')
        assert result == []

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_KILL_SWITCH', False)
    @patch.object(fair_use_mod, 'FAIR_USE_EXEMPT_UIDS', set())
    @patch.object(fair_use_mod, 'FAIR_USE_DAILY_SPEECH_MS', 7200000)
    @patch.object(fair_use_mod, 'get_rolling_speech_ms')
    def test_precomputed_speech_totals_skips_redis(self, mock_speech):
        """When speech_totals is passed, check_soft_caps uses it instead of calling get_rolling_speech_ms."""
        precomputed = {'daily_ms': 8000000, 'three_day_ms': 8000000, 'weekly_ms': 8000000}
        result = fair_use_mod.check_soft_caps('user1', speech_totals=precomputed)
        triggers = [t['trigger'] for t in result]
        assert SoftCapTrigger.DAILY in triggers
        mock_speech.assert_not_called()

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_KILL_SWITCH', False)
    @patch.object(fair_use_mod, 'FAIR_USE_EXEMPT_UIDS', set())
    @patch.object(fair_use_mod, 'get_rolling_speech_ms')
    def test_no_speech_totals_calls_redis(self, mock_speech):
        """When speech_totals is not passed, check_soft_caps fetches from Redis."""
        mock_speech.return_value = {'daily_ms': 1000, 'three_day_ms': 2000, 'weekly_ms': 3000}
        result = fair_use_mod.check_soft_caps('user1')
        assert result == []
        mock_speech.assert_called_once_with('user1')

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', False)
    def test_disabled_returns_empty(self):
        result = fair_use_mod.check_soft_caps('user1')
        assert result == []


class TestEscalateEnforcement:
    """Test the graduated enforcement state machine."""

    def setup_method(self):
        _mock_redis.reset_mock()
        _fair_use_db.get_fair_use_state.reset_mock()
        _fair_use_db.update_fair_use_state.reset_mock()
        _fair_use_db.create_fair_use_event.reset_mock()
        _fair_use_db.get_violation_counts.reset_mock()
        _fair_use_db.create_fair_use_event.return_value = 'evt-123'

    @patch.object(
        fair_use_mod, 'get_rolling_speech_ms', return_value={'daily_ms': 0, 'three_day_ms': 0, 'weekly_ms': 0}
    )
    def test_none_to_warning_on_high_misuse_score(self, _):
        _fair_use_db.get_fair_use_state.return_value = {'stage': 'none'}
        _fair_use_db.get_violation_counts.return_value = {'violation_count_7d': 0, 'violation_count_30d': 0}

        triggered = [{'trigger': SoftCapTrigger.DAILY, 'speech_ms': 8000000, 'threshold_ms': 7200000}]
        classifier = {'misuse_score': 0.85, 'usage_type': 'audiobook'}

        result = fair_use_mod.escalate_enforcement('user1', triggered, classifier)

        assert result['action'] == 'warning'
        assert result['new_stage'] == 'warning'
        assert _fair_use_db.update_fair_use_state.called

    @patch.object(
        fair_use_mod, 'get_rolling_speech_ms', return_value={'daily_ms': 0, 'three_day_ms': 0, 'weekly_ms': 0}
    )
    def test_none_stays_none_on_low_misuse_score(self, _):
        _fair_use_db.get_fair_use_state.return_value = {'stage': 'none'}
        _fair_use_db.get_violation_counts.return_value = {'violation_count_7d': 0, 'violation_count_30d': 0}

        triggered = [{'trigger': SoftCapTrigger.DAILY, 'speech_ms': 8000000, 'threshold_ms': 7200000}]
        classifier = {'misuse_score': 0.3, 'usage_type': 'none'}

        result = fair_use_mod.escalate_enforcement('user1', triggered, classifier)

        assert result['action'] == 'none'
        assert result['new_stage'] == 'none'
        assert not _fair_use_db.update_fair_use_state.called

    @patch.object(
        fair_use_mod, 'get_rolling_speech_ms', return_value={'daily_ms': 0, 'three_day_ms': 0, 'weekly_ms': 0}
    )
    def test_warning_to_throttle_on_repeated_violations(self, _):
        _fair_use_db.get_fair_use_state.return_value = {'stage': 'warning'}
        _fair_use_db.get_violation_counts.return_value = {'violation_count_7d': 3, 'violation_count_30d': 5}

        triggered = [{'trigger': SoftCapTrigger.DAILY, 'speech_ms': 8000000, 'threshold_ms': 7200000}]
        classifier = {'misuse_score': 0.9, 'usage_type': 'podcast'}

        result = fair_use_mod.escalate_enforcement('user1', triggered, classifier)

        assert result['action'] == 'throttle'
        assert result['new_stage'] == 'throttle'

    @patch.object(
        fair_use_mod, 'get_rolling_speech_ms', return_value={'daily_ms': 0, 'three_day_ms': 0, 'weekly_ms': 0}
    )
    def test_throttle_to_restrict_on_persistent_misuse(self, _):
        _fair_use_db.get_fair_use_state.return_value = {'stage': 'throttle'}
        _fair_use_db.get_violation_counts.return_value = {'violation_count_7d': 4, 'violation_count_30d': 8}

        triggered = [{'trigger': SoftCapTrigger.WEEKLY, 'speech_ms': 40000000, 'threshold_ms': 36000000}]
        classifier = {'misuse_score': 0.95, 'usage_type': 'commercial'}

        result = fair_use_mod.escalate_enforcement('user1', triggered, classifier)

        assert result['action'] == 'restrict'
        assert result['new_stage'] == 'restrict'

    @patch.object(
        fair_use_mod, 'get_rolling_speech_ms', return_value={'daily_ms': 0, 'three_day_ms': 0, 'weekly_ms': 0}
    )
    def test_warning_stays_warning_with_insufficient_violations(self, _):
        _fair_use_db.get_fair_use_state.return_value = {'stage': 'warning'}
        _fair_use_db.get_violation_counts.return_value = {'violation_count_7d': 1, 'violation_count_30d': 1}
        _fair_use_db.renew_fair_use_warning.return_value = ({'stage': 'warning'}, {'stage': 'warning'})

        triggered = [{'trigger': SoftCapTrigger.DAILY, 'speech_ms': 8000000, 'threshold_ms': 7200000}]
        classifier = {'misuse_score': 0.9, 'usage_type': 'audiobook'}

        result = fair_use_mod.escalate_enforcement('user1', triggered, classifier)

        assert result['action'] == 'none'
        assert result['new_stage'] == 'warning'

    @patch.object(
        fair_use_mod, 'get_rolling_speech_ms', return_value={'daily_ms': 0, 'three_day_ms': 0, 'weekly_ms': 0}
    )
    def test_exact_threshold_triggers_warning(self, _):
        """Score exactly at threshold (0.7) should trigger (uses >=)."""
        _fair_use_db.get_fair_use_state.return_value = {'stage': 'none'}
        _fair_use_db.get_violation_counts.return_value = {'violation_count_7d': 0, 'violation_count_30d': 0}

        triggered = [{'trigger': SoftCapTrigger.DAILY, 'speech_ms': 8000000, 'threshold_ms': 7200000}]
        classifier = {'misuse_score': 0.7, 'usage_type': 'audiobook'}

        result = fair_use_mod.escalate_enforcement('user1', triggered, classifier)

        assert result['action'] == 'warning'
        assert result['new_stage'] == 'warning'

    @patch.object(
        fair_use_mod, 'get_rolling_speech_ms', return_value={'daily_ms': 0, 'three_day_ms': 0, 'weekly_ms': 0}
    )
    def test_just_below_threshold_no_warning(self, _):
        """Score just below threshold (0.69) should NOT trigger."""
        _fair_use_db.get_fair_use_state.return_value = {'stage': 'none'}
        _fair_use_db.get_violation_counts.return_value = {'violation_count_7d': 0, 'violation_count_30d': 0}

        triggered = [{'trigger': SoftCapTrigger.DAILY, 'speech_ms': 8000000, 'threshold_ms': 7200000}]
        classifier = {'misuse_score': 0.69, 'usage_type': 'audiobook'}

        result = fair_use_mod.escalate_enforcement('user1', triggered, classifier)

        assert result['action'] == 'none'
        assert result['new_stage'] == 'none'


class TestIsHardRestricted:
    """Test hard restriction check."""

    def setup_method(self):
        _mock_redis.reset_mock()

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_KILL_SWITCH', False)
    @patch.object(fair_use_mod, 'FAIR_USE_EXEMPT_UIDS', set())
    @patch.object(fair_use_mod, 'get_rolling_speech_ms')
    def test_restricted_user_over_cap_is_hard_restricted(self, mock_speech):
        _fair_use_db.get_fair_use_state.return_value = {
            'stage': 'restrict',
            'restrict_until': datetime.utcnow() + timedelta(days=7),
        }
        mock_speech.return_value = {'daily_ms': 8000000, 'three_day_ms': 0, 'weekly_ms': 0}

        assert fair_use_mod.is_hard_restricted('user1') is True

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_KILL_SWITCH', False)
    @patch.object(fair_use_mod, 'FAIR_USE_EXEMPT_UIDS', set())
    @patch.object(fair_use_mod, 'get_rolling_speech_ms')
    def test_restricted_user_under_cap_is_not_hard_restricted(self, mock_speech):
        _fair_use_db.get_fair_use_state.return_value = {
            'stage': 'restrict',
            'restrict_until': datetime.utcnow() + timedelta(days=7),
        }
        mock_speech.return_value = {'daily_ms': 1000, 'three_day_ms': 1000, 'weekly_ms': 1000}

        assert fair_use_mod.is_hard_restricted('user1') is False

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_KILL_SWITCH', False)
    @patch.object(fair_use_mod, 'FAIR_USE_EXEMPT_UIDS', set())
    def test_non_restricted_user_is_not_hard_restricted(self):
        _fair_use_db.get_fair_use_state.return_value = {
            'stage': 'warning',
            'warning_until': datetime.now(timezone.utc) + timedelta(days=1),
        }
        assert fair_use_mod.is_hard_restricted('user1') is False

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', False)
    def test_disabled_is_not_hard_restricted(self):
        assert fair_use_mod.is_hard_restricted('user1') is False

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_KILL_SWITCH', False)
    @patch.object(fair_use_mod, 'FAIR_USE_EXEMPT_UIDS', {'exempt-user'})
    def test_exempt_user_is_not_hard_restricted(self):
        assert fair_use_mod.is_hard_restricted('exempt-user') is False

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_KILL_SWITCH', False)
    @patch.object(fair_use_mod, 'FAIR_USE_EXEMPT_UIDS', set())
    def test_expired_restriction_resets_to_throttle(self):
        _fair_use_db.get_fair_use_state.return_value = {
            'stage': 'restrict',
            'restrict_until': datetime.utcnow() - timedelta(days=1),  # Expired
        }
        result = fair_use_mod.is_hard_restricted('user1')
        assert result is False
        _fair_use_db.update_fair_use_state.assert_called_once()


class TestEnforcementCache:
    """Test Redis-cached enforcement stage lookups."""

    def setup_method(self):
        _mock_redis.reset_mock()
        _fair_use_db.update_fair_use_state.reset_mock()

    def test_returns_cached_stage(self):
        _mock_redis.get.return_value = b'warning'
        stage = fair_use_mod.get_enforcement_stage('user1')
        assert stage == 'warning'

    def test_falls_back_to_firestore_on_cache_miss(self):
        _mock_redis.get.return_value = None
        _fair_use_db.get_fair_use_state.return_value = {
            'stage': 'throttle',
            'throttle_until': datetime.now(timezone.utc) + timedelta(days=1),
        }
        stage = fair_use_mod.get_enforcement_stage('user1')
        assert stage == 'throttle'
        _mock_redis.setex.assert_called_once()

    def test_expired_restriction_reads_as_throttle_on_cache_miss(self):
        """Live listen keys its restrict-stage DG budget cap on this stage, so a restriction
        past restrict_until must expire here exactly as it does for sync and the status API."""
        _mock_redis.get.return_value = None
        _fair_use_db.get_fair_use_state.return_value = {
            'stage': 'restrict',
            'restrict_until': datetime.now(timezone.utc) - timedelta(days=1),
        }

        stage = fair_use_mod.get_enforcement_stage('user1')

        assert stage == 'throttle'
        updates = _fair_use_db.update_fair_use_state.call_args.args[1]
        assert updates['stage'] == 'throttle'
        assert updates['restrict_until'] is None
        assert updates['throttle_until'] > datetime.now(timezone.utc)
        _mock_redis.setex.assert_called_once_with('fair_use:stage:user1', 60, 'throttle')

    def test_active_restriction_stays_restrict_on_cache_miss(self):
        _mock_redis.get.return_value = None
        _fair_use_db.get_fair_use_state.return_value = {
            'stage': 'restrict',
            'restrict_until': datetime.now(timezone.utc) + timedelta(days=1),
        }

        stage = fair_use_mod.get_enforcement_stage('user1')

        assert stage == 'restrict'
        _fair_use_db.update_fair_use_state.assert_not_called()
        _mock_redis.setex.assert_called_once_with('fair_use:stage:user1', 60, 'restrict')

    def test_invalidate_cache_deletes_keys(self):
        fair_use_mod.invalidate_enforcement_cache('user1')
        _mock_redis.delete.assert_called_once()


class TestReleaseLock:
    """Test atomic compare-and-delete lock release."""

    def setup_method(self):
        _mock_redis.reset_mock()

    def test_release_calls_eval_with_lua_script(self):
        fair_use_mod._release_lock('lock:key', 'token-123')
        _mock_redis.eval.assert_called_once()
        args = _mock_redis.eval.call_args
        # Should pass key and token as arguments
        assert args[0][1] == 1  # numkeys
        assert args[0][2] == 'lock:key'
        assert args[0][3] == 'token-123'


class TestDatetimeNormalization:
    """Test that timezone-aware Firestore datetimes don't break enforcement."""

    def setup_method(self):
        _mock_redis.reset_mock()
        _fair_use_db.get_fair_use_state.reset_mock()
        _fair_use_db.update_fair_use_state.reset_mock()

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_KILL_SWITCH', False)
    @patch.object(fair_use_mod, 'FAIR_USE_EXEMPT_UIDS', set())
    def test_aware_datetime_does_not_raise(self):
        from datetime import timezone

        # Simulate Firestore returning an aware datetime
        aware_past = datetime.now(timezone.utc) - timedelta(days=1)
        _fair_use_db.get_fair_use_state.return_value = {'stage': 'restrict', 'restrict_until': aware_past}

        # Should not raise TypeError from naive/aware comparison
        result = fair_use_mod.is_hard_restricted('user1')
        assert result is False  # Expired restriction
        _fair_use_db.update_fair_use_state.assert_called_once()

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_KILL_SWITCH', False)
    @patch.object(fair_use_mod, 'FAIR_USE_EXEMPT_UIDS', set())
    @patch.object(fair_use_mod, 'get_rolling_speech_ms')
    def test_aware_future_datetime_still_restricts(self, mock_speech):
        from datetime import timezone

        aware_future = datetime.now(timezone.utc) + timedelta(days=7)
        _fair_use_db.get_fair_use_state.return_value = {'stage': 'restrict', 'restrict_until': aware_future}
        mock_speech.return_value = {'daily_ms': 8000000, 'three_day_ms': 0, 'weekly_ms': 0}

        result = fair_use_mod.is_hard_restricted('user1')
        assert result is True


class TestDgBudget:
    """Test daily Deepgram budget tracking for restricted users."""

    def setup_method(self):
        _mock_redis.reset_mock()
        _mock_redis.pipeline.side_effect = None
        _mock_redis.pipeline.return_value = MagicMock()

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_RESTRICT_DAILY_DG_MS', 1800000)
    def test_record_dg_usage_increments_counter(self):
        pipe = MagicMock()
        _mock_redis.pipeline.return_value = pipe
        fair_use_mod.record_dg_usage_ms('user1', 5000)
        assert pipe.incrby.called
        assert pipe.expire.called
        assert pipe.execute.called

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_RESTRICT_DAILY_DG_MS', 1800000)
    def test_record_dg_usage_ignores_zero(self):
        pipe = MagicMock()
        _mock_redis.pipeline.return_value = pipe
        fair_use_mod.record_dg_usage_ms('user1', 0)
        assert not pipe.execute.called

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_RESTRICT_DAILY_DG_MS', 0)
    def test_record_dg_usage_noop_when_budget_disabled(self):
        pipe = MagicMock()
        _mock_redis.pipeline.return_value = pipe
        fair_use_mod.record_dg_usage_ms('user1', 5000)
        assert not pipe.execute.called

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_RESTRICT_DAILY_DG_MS', 1800000)
    def test_is_dg_budget_exhausted_true(self):
        _mock_redis.get.return_value = b'1800000'
        assert fair_use_mod.is_dg_budget_exhausted('user1') is True

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_RESTRICT_DAILY_DG_MS', 1800000)
    def test_is_dg_budget_exhausted_false_under_limit(self):
        _mock_redis.get.return_value = b'900000'
        assert fair_use_mod.is_dg_budget_exhausted('user1') is False

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_RESTRICT_DAILY_DG_MS', 1800000)
    def test_is_dg_budget_exhausted_false_no_data(self):
        _mock_redis.get.return_value = None
        assert fair_use_mod.is_dg_budget_exhausted('user1') is False

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_RESTRICT_DAILY_DG_MS', 1800000)
    def test_is_dg_budget_exhausted_false_on_redis_error(self):
        _mock_redis.get.side_effect = Exception('Redis down')
        assert fair_use_mod.is_dg_budget_exhausted('user1') is False
        _mock_redis.get.side_effect = None

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_RESTRICT_DAILY_DG_MS', 1800000)
    def test_get_dg_budget_status_returns_correct_fields(self):
        _mock_redis.get.return_value = b'600000'
        result = fair_use_mod.get_dg_budget_status('user1')
        assert result['daily_limit_ms'] == 1800000
        assert result['used_ms'] == 600000
        assert result['remaining_ms'] == 1200000
        assert result['exhausted'] is False
        assert result['resets_at'] is not None
        assert result['resets_at'].endswith('Z')

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_RESTRICT_DAILY_DG_MS', 1800000)
    def test_get_dg_budget_status_resets_at_is_valid_iso8601(self):
        # resets_at is emitted to API clients (routers/fair_use_admin). tomorrow is tz-aware,
        # so a naive `isoformat() + 'Z'` produced an invalid "…+00:00Z" that both carries an
        # offset and a Zulu suffix — datetime.fromisoformat rejects it.
        _mock_redis.get.return_value = b'600000'
        result = fair_use_mod.get_dg_budget_status('user1')
        resets_at = result['resets_at']
        assert '+00:00Z' not in resets_at, f'malformed offset+Z timestamp: {resets_at!r}'
        # Must be parseable as ISO-8601 (the reason a client would consume this field).
        parsed = datetime.fromisoformat(resets_at.replace('Z', '+00:00'))
        assert parsed.tzinfo is not None
        # Next-midnight-UTC contract: time component is zeroed.
        assert (parsed.hour, parsed.minute, parsed.second, parsed.microsecond) == (0, 0, 0, 0)

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_RESTRICT_DAILY_DG_MS', 1800000)
    def test_get_dg_budget_status_exhausted(self):
        _mock_redis.get.return_value = b'2000000'
        result = fair_use_mod.get_dg_budget_status('user1')
        assert result['used_ms'] == 2000000
        assert result['remaining_ms'] == 0
        assert result['exhausted'] is True

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_RESTRICT_DAILY_DG_MS', 1800000)
    def test_dg_budget_key_includes_date(self):
        """Budget key includes date for daily reset."""
        key = fair_use_mod._dg_budget_key('user1')
        today = datetime.utcnow().strftime('%Y%m%d')
        assert today in key
        assert 'user1' in key

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_RESTRICT_DAILY_DG_MS', 1800000)
    def test_record_dg_usage_ignores_negative(self):
        """Negative ms values should be ignored (no Redis call)."""
        pipe = MagicMock()
        _mock_redis.pipeline.return_value = pipe
        fair_use_mod.record_dg_usage_ms('user1', -100)
        assert not pipe.execute.called

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', False)
    @patch.object(fair_use_mod, 'FAIR_USE_RESTRICT_DAILY_DG_MS', 1800000)
    def test_record_dg_usage_noop_when_fair_use_disabled(self):
        """record_dg_usage_ms is a no-op when FAIR_USE_ENABLED=False."""
        pipe = MagicMock()
        _mock_redis.pipeline.return_value = pipe
        fair_use_mod.record_dg_usage_ms('user1', 5000)
        assert not pipe.execute.called

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', False)
    @patch.object(fair_use_mod, 'FAIR_USE_RESTRICT_DAILY_DG_MS', 1800000)
    def test_is_dg_budget_exhausted_false_when_disabled(self):
        """is_dg_budget_exhausted returns False when FAIR_USE_ENABLED=False."""
        assert fair_use_mod.is_dg_budget_exhausted('user1') is False
        assert not _mock_redis.get.called

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', False)
    @patch.object(fair_use_mod, 'FAIR_USE_RESTRICT_DAILY_DG_MS', 1800000)
    def test_get_dg_budget_status_defaults_when_disabled(self):
        """get_dg_budget_status returns defaults when FAIR_USE_ENABLED=False."""
        result = fair_use_mod.get_dg_budget_status('user1')
        assert result['daily_limit_ms'] == 1800000
        assert result['used_ms'] == 0
        assert result['remaining_ms'] == 1800000
        assert result['exhausted'] is False
        assert not _mock_redis.get.called

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_RESTRICT_DAILY_DG_MS', 1800000)
    def test_is_dg_budget_exhausted_fail_open_on_invalid_data(self):
        """Non-integer Redis payload should fail open (return False)."""
        _mock_redis.get.return_value = b'not-a-number'
        # ValueError from int() is caught by the except Exception block
        assert fair_use_mod.is_dg_budget_exhausted('user1') is False

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_RESTRICT_DAILY_DG_MS', 1800000)
    def test_get_dg_budget_status_exact_limit(self):
        """At exactly the limit, remaining_ms == 0 and exhausted == True."""
        _mock_redis.get.return_value = b'1800000'
        result = fair_use_mod.get_dg_budget_status('user1')
        assert result['used_ms'] == 1800000
        assert result['remaining_ms'] == 0
        assert result['exhausted'] is True

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_RESTRICT_DAILY_DG_MS', 1800000)
    def test_record_dg_usage_ttl_in_expected_range(self):
        """TTL should be between 3600 (at midnight) and 90000 (just after midnight + 1h buffer)."""
        pipe = MagicMock()
        _mock_redis.pipeline.return_value = pipe
        fair_use_mod.record_dg_usage_ms('user1', 1000)
        expire_args = pipe.expire.call_args[0]
        ttl = expire_args[1]
        # TTL = seconds_until_midnight + 3600; range: 3600 (at 23:59:59) to 90000 (at 00:00:01)
        assert 3600 <= ttl <= 90000, f'TTL {ttl} outside expected range [3600, 90000]'

    @patch.object(fair_use_mod, 'FAIR_USE_ENABLED', True)
    @patch.object(fair_use_mod, 'FAIR_USE_RESTRICT_DAILY_DG_MS', 1800000)
    def test_get_dg_budget_status_fail_open_on_redis_error(self):
        """Redis error should return safe defaults (not exhausted)."""
        _mock_redis.get.side_effect = Exception('Redis down')
        result = fair_use_mod.get_dg_budget_status('user1')
        assert result['exhausted'] is False
        assert result['used_ms'] == 0
        assert result['remaining_ms'] == 1800000
        _mock_redis.get.side_effect = None


class TestNormalizeExpiredRestrictionState:
    """restrict_until expiry must always clear, even on malformed stored data."""

    NOW = datetime(2026, 7, 21, 12, 0, 0, tzinfo=timezone.utc)

    @pytest.fixture(autouse=True)
    def _legacy_behavior(self, monkeypatch):
        # Preserve coverage of the exact pre-decay contract behind the kill switch.
        monkeypatch.setattr(fair_use_mod, 'FAIR_USE_THROTTLE_DECAY_ENABLED', False)

    def setup_method(self):
        _fair_use_db.update_fair_use_state.reset_mock()
        _fair_use_db.invalidate_enforcement_cache.reset_mock()
        self._record_fallback = MagicMock()
        fair_use_mod.record_fallback = self._record_fallback

    def _state(self, stage='restrict', restrict_until=None):
        return {'stage': stage, 'restrict_until': restrict_until}

    def test_active_restriction_is_kept(self):
        future = self.NOW + timedelta(days=1)
        result = fair_use_mod.normalize_expired_restriction_state(
            'uid', self._state(restrict_until=future), now=self.NOW
        )
        assert result['stage'] == 'restrict'
        _fair_use_db.update_fair_use_state.assert_not_called()

    def test_expired_datetime_restriction_clears(self):
        past = self.NOW - timedelta(minutes=1)
        result = fair_use_mod.normalize_expired_restriction_state('uid', self._state(restrict_until=past), now=self.NOW)
        assert result['stage'] == 'throttle'
        assert result['restrict_until'] is None
        _fair_use_db.update_fair_use_state.assert_called_once_with('uid', {'stage': 'throttle', 'restrict_until': None})
        # A legitimate expiry is normal operation, not a silent heal.
        self._record_fallback.assert_not_called()

    def test_expired_iso_string_restriction_clears(self):
        """A string timestamp (older write / admin import) must still expire —
        previously it was skipped by an isinstance check and the user stayed
        hard-restricted forever."""
        past_str = (self.NOW - timedelta(minutes=1)).isoformat()
        result = fair_use_mod.normalize_expired_restriction_state(
            'uid', self._state(restrict_until=past_str), now=self.NOW
        )
        assert result['stage'] == 'throttle'
        assert result['restrict_until'] is None
        _fair_use_db.update_fair_use_state.assert_called_once_with('uid', {'stage': 'throttle', 'restrict_until': None})

    def test_unparseable_restriction_clears_fail_safe(self):
        result = fair_use_mod.normalize_expired_restriction_state(
            'uid', self._state(restrict_until='not-a-timestamp'), now=self.NOW
        )
        assert result['stage'] == 'throttle'
        assert result['restrict_until'] is None
        # The malformed-timestamp heal must be observable, not silent.
        self._record_fallback.assert_called_once_with(
            component='other',
            from_mode='restrict',
            to_mode='throttle',
            reason='malformed_doc',
            outcome='recovered',
            log=fair_use_mod.logger,
        )

    def test_utc_z_suffix_string_restriction_is_kept_while_active(self):
        future = (self.NOW + timedelta(hours=2)).isoformat().replace('+00:00', 'Z')
        result = fair_use_mod.normalize_expired_restriction_state(
            'uid', self._state(restrict_until=future), now=self.NOW
        )
        assert result['stage'] == 'restrict'

    def test_non_restrict_stage_untouched(self):
        result = fair_use_mod.normalize_expired_restriction_state(
            'uid', self._state(stage='throttle', restrict_until=self.NOW + timedelta(days=1)), now=self.NOW
        )
        assert result['stage'] == 'throttle'
        _fair_use_db.update_fair_use_state.assert_not_called()


def test_the_saved_event_records_the_limits_that_were_applied(monkeypatch):
    raised = fair_use_mod.fair_use_caps_for_plan(PlanType.unlimited)
    assert raised != fair_use_mod.fair_use_caps_for_plan()
    monkeypatch.setattr(fair_use_mod, 'fair_use_caps_for_user', lambda uid: raised)
    monkeypatch.setattr(
        fair_use_mod, 'get_rolling_speech_ms', lambda uid: {'daily_ms': 0, 'three_day_ms': 0, 'weekly_ms': 0}
    )
    _fair_use_db.get_fair_use_state.return_value = {'stage': 'none'}
    _fair_use_db.get_violation_counts.return_value = {'violation_count_7d': 0, 'violation_count_30d': 0}

    fair_use_mod.escalate_enforcement('user1', [], None)

    event = _fair_use_db.create_fair_use_event.call_args.args[1]
    assert event['thresholds_ms'] == dict(zip(('daily', 'three_day', 'weekly'), raised))
