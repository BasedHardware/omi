"""Explicit Finish uses canonical provider jobs and complete retained-frame coverage."""

from datetime import datetime, timedelta, timezone
import pytest
from utils.batch_pipeline import live, record_provider


def row(seconds=180, language='ja'):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return {
        'started_at': start,
        'finished_at': start + timedelta(seconds=seconds),
        'language': language,
        'v3_native_manual_stop': {'revision': 1},
    }


@pytest.fixture
def enabled(monkeypatch):
    # Even with a socket configured, explicit rollback restores the former rollout.
    monkeypatch.setenv('OMI_PRIORITY_FINISH_ENABLED', 'false')
    monkeypatch.setenv('OMI_FINISH_SOCKET', '/private/apid')
    monkeypatch.setenv('CONVERSATIONS_V3_FAST_FINISH', 'on')
    monkeypatch.setenv('CONVERSATIONS_V3_FAST_FINISH_SONIOX_PERCENT', '100')
    monkeypatch.setenv('CONVERSATIONS_V3_FAST_FINISH_LONG_PERCENT', '100')


def test_rollback_short_and_hour_finish_choose_canonical_soniox(enabled):
    for seconds in (180, 780, 1800, 3600):
        route = record_provider.native_finish_route('synthetic-owner', row(seconds))
        assert route.provider_service == 'soniox'
        assert route.stt_route == 'provider'


@pytest.mark.parametrize('language', ['en', 'de', '', 'multi'])
def test_parakeet_languages_keep_the_gpu_lane_until_the_switch_is_off(enabled, monkeypatch, language):
    assert record_provider.native_finish_route('synthetic-owner', row(language=language)) is None
    monkeypatch.setenv('BATCH_NATIVE_FINISH_PARAKEET_FIRST_ENABLED', 'false')
    assert record_provider.native_finish_route('synthetic-owner', row(language=language)).provider_service == 'soniox'


@pytest.mark.parametrize(
    'changes',
    [
        {'v3_native_manual_stop': None},
        {'record_audio_partial': True},
        {'language': 'not-a-language'},
        {'finished_at': None},
    ],
)
def test_automatic_partial_unsupported_or_incomplete_capture_keeps_route(enabled, changes):
    assert record_provider.native_finish_route('synthetic-owner', {**row(), **changes}) is None


@pytest.mark.parametrize(
    'name,value,seconds',
    [
        ('CONVERSATIONS_V3_FAST_FINISH', 'off', 180),
        ('CONVERSATIONS_V3_FAST_FINISH_SONIOX_PERCENT', '0', 180),
        ('CONVERSATIONS_V3_FAST_FINISH_LONG_PERCENT', '0', 3600),
        ('CONVERSATIONS_V3_FAST_FINISH', 'on', 10801),
    ],
)
def test_rollout_and_duration_fences(enabled, monkeypatch, name, value, seconds):
    monkeypatch.setenv(name, value)
    assert record_provider.native_finish_route('synthetic-owner', row(seconds)) is None


def test_five_minute_units_preserve_every_retained_frame(monkeypatch):
    samples = 601 * 16000
    pcm = b'\x01\x00' * samples
    monkeypatch.setattr(live, 'read_reference', lambda *a, **kw: pcm)
    chunk = {'path': 'synthetic/audio', 'generation': 1, 'timestamp': 1000}
    units = list(live.retained_record_units('synthetic-owner', 'recording', [chunk], None, b'', unit_seconds=300))
    assert [duration for _, duration, refs in units] == [300, 300, 1]
    refs = [ref for _, _, references in units for ref in references]
    assert sum(ref['frames'] for ref in refs) == samples
    assert [ref['offset_frame'] for ref in refs] == [0, 300 * 16000, 600 * 16000]


@pytest.mark.parametrize('byok', [False, True])
def test_native_route_keeps_canonical_outbox_and_admission_barrier(enabled, monkeypatch, byok):
    from unittest.mock import Mock
    from config.policy import BatchUnitPolicy
    from utils.batch_pipeline.contracts import WorkItem, ProjectionBinding, Priority

    item = WorkItem('unit', 'synthetic-owner', 1000, 'gs://synthetic/audio', 180, Priority.FRESH)
    binding = ProjectionBinding(
        'synthetic-owner',
        'job',
        'content',
        ('unit',),
        native_record=True,
        record_origin=True,
        language='en',
        target_conversation_id='recording',
    )
    outbox = Mock()
    route = record_provider.native_finish_route('synthetic-owner', row())
    barrier = {'record_upload_revision': 4}
    admitted = Mock(return_value={'outcome': 'batch'})
    hook = Mock(return_value=object())
    monkeypatch.setattr(record_provider, 'admit', admitted)
    monkeypatch.setattr(record_provider, 'provider_enqueue', hook)
    result = record_provider.admit_record_units(
        object(),
        [item],
        binding,
        1200,
        policy=BatchUnitPolicy(batch_enabled=True, provider_reason='byok' if byok else 'none'),
        provider_outbox_factory=lambda: outbox,
        finish_route=route,
        record_barrier=barrier,
    )
    assert result == {'outcome': 'batch'}
    assert admitted.call_args.kwargs['record_barrier'] is barrier
    assert admitted.call_args.kwargs['policy'].provider_service == 'soniox'
    assert admitted.call_args.args[1][0].requires_compute_admission is False
    admitted_route, admitted_outbox = hook.call_args.args[:2]
    assert admitted_outbox is outbox
    assert admitted_route.provider_service == 'soniox'
    assert admitted_route.provider_reason == ('byok' if byok else 'none')
    assert admitted.call_args.kwargs['policy'].provider_reason == admitted_route.provider_reason
    assert hook.call_args.kwargs == {'native_record': True}
