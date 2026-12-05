"""Capture day mark: one PostHog row per account per captured UTC day."""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import fakeredis
import pytest

import database.redis_db as redis_db
from utils import capture_day_mark as mark
from utils import product_telemetry as telemetry

NOW = datetime(2026, 12, 4, 15, 30, tzinfo=timezone.utc)
CAPTURED = datetime(2026, 12, 4, 9, 10, tzinfo=timezone.utc)


@pytest.fixture
def redis(monkeypatch):
    server = fakeredis.FakeRedis()
    monkeypatch.setattr(redis_db, '_REQUEST_DEADLINE_REDIS_CLIENT', server)
    monkeypatch.delenv(mark.ENABLED_ENV, raising=False)
    return server


@pytest.fixture
def emit():
    return Mock(return_value=True)


def send(emit, *, uid='u1', source='live', captured_at=CAPTURED, **kwargs):
    return mark.mark_capture_day(uid, source=source, captured_at=captured_at, now=NOW, emit=emit, **kwargs)


def test_first_conversation_of_a_day_sends_one_mark(redis, emit):
    assert send(emit) is True
    assert send(emit) is False
    assert send(emit, source='sync', captured_at=CAPTURED + timedelta(hours=3)) is False
    emit.assert_called_once_with(
        uid='u1',
        event='Capture Day Marked',
        properties={'source': 'live', 'capture_day': '2026-12-04', 'schema_version': 1},
        timestamp=CAPTURED,
    )


def test_each_account_and_each_day_gets_its_own_mark(redis, emit):
    assert send(emit) is True
    assert send(emit, uid='u2') is True
    assert send(emit, captured_at=CAPTURED - timedelta(days=1)) is True
    assert emit.call_count == 3


def test_late_audio_marks_the_day_it_was_captured(redis, emit):
    held = CAPTURED - timedelta(days=5)
    assert send(emit, source='sync', captured_at=held) is True
    assert emit.call_args.kwargs['properties']['capture_day'] == '2026-11-29'
    assert emit.call_args.kwargs['timestamp'] == held


def test_capture_time_is_read_in_utc(redis, emit):
    naive = datetime(2026, 12, 3, 23, 50)
    ahead = datetime(2026, 12, 4, 1, 0, tzinfo=timezone(timedelta(hours=3)))
    assert send(emit, captured_at=naive) is True
    assert send(emit, uid='u2', captured_at=ahead) is True
    assert [call.kwargs['properties']['capture_day'] for call in emit.call_args_list] == ['2026-12-03', '2026-12-03']


@pytest.mark.parametrize('captured_at', [None, NOW + timedelta(days=3)])
def test_missing_or_far_future_capture_time_uses_now(redis, emit, captured_at):
    assert send(emit, captured_at=captured_at) is True
    assert emit.call_args.kwargs['timestamp'] == NOW
    assert emit.call_args.kwargs['properties']['capture_day'] == '2026-12-04'


@pytest.mark.parametrize('source', ['import', 'integration', 'unknown', ''])
def test_only_the_accounts_own_capture_counts(redis, emit, source):
    assert send(emit, source=source) is False
    emit.assert_not_called()
    assert redis.keys() == []


def test_discarded_conversation_and_missing_uid_do_not_mark(redis, emit):
    assert send(emit, discarded=True) is False
    assert send(emit, uid='') is False
    emit.assert_not_called()
    assert redis.keys() == []
    # The day is still open for a kept conversation.
    assert send(emit) is True


@pytest.mark.parametrize('value', ['0', 'false', 'OFF', ' no '])
def test_kill_switch_stops_marks_without_touching_redis(redis, emit, monkeypatch, value):
    monkeypatch.setenv(mark.ENABLED_ENV, value)
    assert send(emit) is False
    emit.assert_not_called()
    assert redis.keys() == []


def test_claim_expires_after_the_late_audio_window(redis, emit):
    send(emit)
    ttl = redis.ttl('users:u1:capture_day:2026-12-04')
    assert mark.KEY_TTL_SECONDS - 5 <= ttl <= mark.KEY_TTL_SECONDS
    assert mark.KEY_TTL_SECONDS >= 7 * 86400


def test_rejected_send_gives_the_day_back(redis, emit):
    emit.return_value = False
    assert send(emit) is False
    assert redis.keys() == []
    emit.return_value = True
    assert send(emit) is True
    assert emit.call_count == 2


def test_redis_failure_sends_the_mark_and_records_a_fallback(emit, monkeypatch):
    fallback = Mock()
    monkeypatch.setattr(mark, 'record_fallback', fallback)
    monkeypatch.delenv(mark.ENABLED_ENV, raising=False)
    release = Mock()
    claim = Mock(side_effect=ConnectionError('redis down'))
    assert send(emit, claim=claim, release=release) is True
    emit.assert_called_once()
    release.assert_not_called()
    assert fallback.call_args.kwargs['component'] == 'capture_day_mark'
    assert fallback.call_args.kwargs['reason'] == 'dependency_unavailable'
    assert fallback.call_args.kwargs['outcome'] == 'degraded'


def test_mark_never_raises_into_the_persist_path(redis, monkeypatch):
    assert send(Mock(side_effect=RuntimeError('capture failed'))) is False
    monkeypatch.setattr(mark, 'record_fallback', Mock(side_effect=RuntimeError('metric failed')))
    assert send(Mock(return_value=True), claim=Mock(side_effect=ConnectionError())) is False


def test_service_without_an_admission_key_does_nothing(redis, monkeypatch):
    for name in telemetry._CAPTURE_KEYS:
        monkeypatch.delenv(name, raising=False)
    telemetry.set_product_telemetry_client_for_tests(None)
    fallback = Mock()
    monkeypatch.setattr(telemetry, 'record_fallback', fallback)
    assert mark.mark_capture_day('u1', source='live', captured_at=CAPTURED, now=NOW) is False
    assert redis.keys() == []
    fallback.assert_not_called()


def test_default_path_sends_through_the_shared_emitter(redis):
    client = Mock()
    telemetry.set_product_telemetry_client_for_tests(client)
    try:
        assert mark.mark_capture_day('u1', source='desktop', captured_at=CAPTURED, now=NOW) is True
        assert mark.mark_capture_day('u1', source='desktop', captured_at=CAPTURED, now=NOW) is False
    finally:
        telemetry.set_product_telemetry_client_for_tests(None)
    client.capture.assert_called_once()
    sent = client.capture.call_args.kwargs
    assert sent['distinct_id'] == 'u1'
    assert sent['event'] == 'Capture Day Marked'
    assert sent['timestamp'] == CAPTURED
    assert sent['properties']['source'] == 'desktop'
    assert sent['properties']['capture_day'] == '2026-12-04'
    assert sent['properties']['emitter'] == 'server'
