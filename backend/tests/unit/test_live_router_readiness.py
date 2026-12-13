"""Router-on blockers: protected breakers, capacity promotion and bounded rescue."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from config.live_stt_registry import MAX_REGISTRY_TARGETS, Target
from tests.unit.test_live_router_hardening import isolated, _prime_chain
from utils.stt import live_chain, live_recovery, live_router
from utils.stt.live_gate import GateState
from utils.stt.no_text_rescue import NoTextRescue
from utils.stt.recovery_state import LiveRecoveryController, MAX_RECOVERY_TARGETS
from utils.stt.streaming import STTService


@pytest.mark.asyncio
@pytest.mark.parametrize('recovery', [False, True])
@pytest.mark.parametrize('capacity', [False, True])
async def test_all_breakers_protected_keeps_static_alias(monkeypatch, isolated, recovery, capacity):
    monkeypatch.setenv('STT_FAILOVER_RECOVERY_ENABLED', str(recovery).lower())
    monkeypatch.setenv('STT_ROUTING_MODE', 'on')
    monkeypatch.setenv('STT_ROUTING_ON_PERCENT', '100')
    monkeypatch.setenv('SYNTHETIC_FULL', str(capacity).lower())
    _prime_chain(
        monkeypatch,
        [
            dict(
                id='modulate-custom',
                family='modulate',
                cost_per_audio_hour=0.01,
                endpoint='wss://custom.invalid/stream',
                capacity_env='SYNTHETIC_FULL',
            ),
            dict(
                id='modulate-static-alias', family='modulate', cost_per_audio_hour=0.05, capacity_env='SYNTHETIC_FULL'
            ),
        ],
    )
    monkeypatch.setattr(live_chain.health, 'cost_snapshot', lambda targets, _: {t.id: GateState() for t in targets})
    for index in range(live_router._TARGET_CIRCUITS_CAP):
        circuit = live_router.target_circuit(
            Target(f'modulate-{index}', 'modulate', 0.05, endpoint=f'wss://protected-{index}.invalid/x')
        )
        circuit.record_serve_failure()
    assert all(c.state == 'open' for c in live_router._target_circuits.values())
    calls = []

    async def connect():
        calls.append(live_router.connecting_target.get())
        return SimpleNamespace(is_connection_dead=False)

    _, service = await live_chain.connect_configured_chain(
        primary_service=STTService.modulate,
        connect_primary=connect,
        callbacks={},
        failed=set(),
        models=['modulate-velma-2'],
        routing_uid='synthetic',
        routing_language='en',
    )
    assert service == STTService.modulate
    assert len(calls) == 1 and calls[0].endpoint is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'mode,expected,percent',
    [
        ('on', 'soniox', 100),
        ('shadow', 'modulate', 100),
        ('on', 'modulate', 0),
        ('off', 'modulate', 100),
    ],
)
async def test_parakeet_capacity_refusal_promotes_cost_order_only_when_routed(
    monkeypatch, isolated, mode, expected, percent
):
    monkeypatch.setenv('STT_ROUTING_MODE', mode)
    monkeypatch.setenv('STT_ROUTING_ON_PERCENT', str(percent))
    monkeypatch.setenv('PARAKEET_WINDOW_ALLOCATION_PERCENT', '100')
    monkeypatch.setenv('PARAKEET_FULL', 'true')
    _prime_chain(
        monkeypatch,
        [
            dict(id='parakeet-window', family='parakeet', cost_per_audio_hour=0.02, capacity_env='PARAKEET_FULL'),
            dict(id='soniox', family='soniox', cost_per_audio_hour=0.04),
            dict(id='modulate-velma-2', family='modulate', cost_per_audio_hour=0.05),
        ],
    )
    monkeypatch.setattr(live_chain.health, 'cost_snapshot', lambda targets, _: {t.id: GateState() for t in targets})

    async def paid():
        return SimpleNamespace(is_connection_dead=False)

    # Configured order has Modulate first, cost order Soniox first.
    _, service = await live_chain.connect_configured_chain(
        primary_service=STTService.modulate,
        connect_primary=paid,
        callbacks={STTService.parakeet: paid, STTService.soniox: paid},
        failed=set(),
        models=['modulate-velma-2', 'parakeet-window', 'soniox'],
        routing_uid='synthetic',
        routing_language='en',
        routing_models={'parakeet': 'parakeet-window'},
    )
    assert service.value == expected


def test_rescue_has_one_absolute_deadline_and_ambiguous_proof(monkeypatch):
    monkeypatch.setenv('STT_NO_TEXT_RESCUE_ENABLED', 'true')
    now = [100.0]
    rescue = NoTextRescue(recovery_enabled=True, clock=lambda: now[0])
    rescue.start('first_text_deadline')
    now[0] += 30
    rescue.start('empty_streak')  # successor swaps cannot renew the lease
    assert rescue.remaining() == 30
    now[0] += 30
    assert rescue.remaining() == 0
    rescue.complete()
    assert rescue.completed and not rescue.allow_window_rescue()
    assert not rescue.text  # no claim that the audio was noise
    rescue.start('first_text_deadline')
    assert not rescue.active


def test_rescue_default_off_and_requires_recovery(monkeypatch):
    monkeypatch.delenv('STT_NO_TEXT_RESCUE_ENABLED', raising=False)
    rescue = NoTextRescue(recovery_enabled=True)
    rescue.start('first_text_deadline')
    assert not rescue.active
    monkeypatch.setenv('STT_NO_TEXT_RESCUE_ENABLED', 'true')
    assert not NoTextRescue(recovery_enabled=False).enabled


def test_rescue_proof_requires_text_in_original_capture_interval(monkeypatch):
    monkeypatch.setenv('STT_NO_TEXT_RESCUE_ENABLED', 'true')
    rescue = NoTextRescue(recovery_enabled=True)
    rescue.start('first_text_deadline', capture_interval=(16000, 64000))
    rescue.note_transcript([{'text': 'Unmapped.'}])
    rescue.note_transcript([{'text': 'Later.', '_capture_start_sample': 64000, '_capture_end_sample': 96000}])
    rescue.note_transcript([{'text': 'Before.', '_capture_start_sample': 0, '_capture_end_sample': 16000}])
    rescue.note_transcript([{'text': '', '_capture_start_sample': 32000, '_capture_end_sample': 48000}])
    assert not rescue.text
    rescue.start('empty_streak', capture_interval=(64000, 96000))
    assert rescue.capture_interval == (16000, 64000)
    rescue.note_transcript([{'text': 'Recovered.', '_capture_start_sample': 32000, '_capture_end_sample': 48000}])
    assert rescue.text


def test_failback_does_not_bench_paid_or_reset_attempt_accounting(monkeypatch):
    monkeypatch.setenv('STT_NO_TEXT_RESCUE_ENABLED', 'true')
    rescue = NoTextRescue(recovery_enabled=True)
    rescue.start('first_text_deadline')
    host = SimpleNamespace(state=SimpleNamespace(active=True), stt_language='en')
    recovery = LiveRecoveryController(host)
    recovery.mark_attempted('parakeet-window')
    recovery.mark_attempted('soniox')
    recovery.begin(family='soniox')
    receiver = SimpleNamespace(
        host=host,
        recovery=recovery,
        _managed_live_chain=SimpleNamespace(no_text_rescue=rescue),
        stt_socket=SimpleNamespace(typed_death_reason='no_text_rescue_complete'),
        _stt_failed_targets={'parakeet-window'},
        _stt_failed_providers={'parakeet'},
        _settle_pending_live_failover_failure=Mock(),
    )
    selected = live_recovery.select_live_replacement(receiver, 'soniox', Mock(), managed=True)
    assert selected == (STTService.parakeet, 'en', 'parakeet-window')
    assert receiver._stt_failed_providers == set()
    assert recovery.reserve('parakeet-window', 'parakeet')
    assert not recovery.reserve('parakeet-window', 'parakeet')
    assert recovery.dial_attempts == 3
    assert recovery.deadline is not None  # no deadline reset


def test_rebuild_cap_tracks_registry_without_changing_shadow(monkeypatch):
    assert MAX_RECOVERY_TARGETS >= MAX_REGISTRY_TARGETS + 4
    monkeypatch.setenv('STT_ROUTING_MODE', 'on')
    monkeypatch.setenv('STT_ROUTING_ON_PERCENT', '100')
    host = SimpleNamespace(
        request=SimpleNamespace(uid='synthetic'),
        stt_language='en',
        language='en',
        multi_lang_enabled=False,
        language_profile=None,
        stt_service=STTService.modulate,
    )
    receiver = SimpleNamespace(
        host=host,
        stt_socket=SimpleNamespace(routing_target='fourth', _routing_active=True),
        _stt_failed_targets=set(),
        _stt_failed_providers=set(),
        _stt_failed_reasons={},
        _stt_rebuild_attempts=3,
        _settle_pending_live_failover_failure=Mock(),
        _stt_rescue_retries=set(),
    )
    monkeypatch.setattr(live_recovery, 'note_typed_provider_death', lambda *_: None)
    monkeypatch.setattr(live_recovery, 'window_selection_kwargs', lambda *_: {})
    select = Mock(return_value=(STTService.modulate, 'en', 'velma-2'))
    assert live_recovery.select_live_replacement(receiver, 'modulate', select, managed=True)[0] is not None
    monkeypatch.setenv('STT_ROUTING_MODE', 'shadow')
    assert live_recovery.select_live_replacement(receiver, 'modulate', select, managed=True) == (None, None, None)


@pytest.mark.asyncio
async def test_cheap_reentry_grant_consumed_by_new_identity_dial(monkeypatch, isolated):
    """The no-text lease failback authorizes exactly one Parakeet dial: after
    the first Parakeet reservation (even under a new endpoint identity), the
    configured-chain retry after TargetEngineMismatch cannot dial Parakeet
    again through the grant."""
    host = SimpleNamespace(state=SimpleNamespace(active=True), stt_language='en')
    recovery = LiveRecoveryController(host)
    recovery.mark_attempted('parakeet-window')
    recovery.mark_attempted('soniox')
    recovery.begin(family='soniox')
    assert recovery.grant_cheap_reentry('parakeet-window')
    # Lease-return dial lands on a different Parakeet endpoint identity.
    assert recovery.reserve('parakeet-custom-endpoint', 'parakeet')
    assert 'parakeet-custom-endpoint' in recovery.attempted_targets
    # The grant is consumed by the first Parakeet-family reservation...
    assert not recovery._cheap_reentry_available('parakeet-window')
    # ...so the original window identity cannot re-enter through the grant.
    assert not recovery.can_attempt('parakeet-window')
    assert not recovery.reserve('parakeet-window', 'parakeet')


def test_malformed_routing_percent_keeps_legacy_failover_alive(monkeypatch):
    """A malformed STT_ROUTING_ON_PERCENT must degrade the rebuild cap to the
    router-off policy, not abort legacy failover selection with ValueError."""
    monkeypatch.setenv('STT_ROUTING_MODE', 'on')
    monkeypatch.setenv('STT_ROUTING_ON_PERCENT', 'not-a-number')
    host = SimpleNamespace(
        request=SimpleNamespace(uid='synthetic'),
        stt_language='en',
        language='en',
        multi_lang_enabled=False,
        language_profile=None,
        stt_service=STTService.modulate,
    )
    receiver = SimpleNamespace(
        host=host,
        stt_socket=SimpleNamespace(routing_target='fourth', _routing_active=True),
        _stt_failed_targets=set(),
        _stt_failed_providers=set(),
        _stt_failed_reasons={},
        _stt_rebuild_attempts=3,
        _settle_pending_live_failover_failure=Mock(),
        _stt_rescue_retries=set(),
    )
    monkeypatch.setattr(live_recovery, 'note_typed_provider_death', lambda *_: None)
    monkeypatch.setattr(live_recovery, 'window_selection_kwargs', lambda *_: {})
    select = Mock(return_value=(STTService.modulate, 'en', 'velma-2'))
    # Router-on cap (MAX_RECOVERY_TARGETS=20) would allow the rebuild; the
    # malformed percent must fall back to the managed router-off cap of 3,
    # which this receiver has already exhausted.
    assert live_recovery.select_live_replacement(receiver, 'modulate', select, managed=True) == (None, None, None)


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['off', 'shadow', 'on'])
@pytest.mark.parametrize('allocation', ['private-malformed-value', '-1', '101', 'nan', 'inf'])
async def test_invalid_hard_permission_is_bounded_chain_unavailability(monkeypatch, isolated, mode, allocation):
    monkeypatch.setenv('STT_ROUTING_MODE', mode)
    monkeypatch.setenv('STT_ROUTING_ON_PERCENT', '100')
    monkeypatch.setenv('PARAKEET_WINDOW_ALLOCATION_PERCENT', allocation)
    connect = AsyncMock()
    fallback = Mock()
    monkeypatch.setattr(live_chain, 'record_fallback', fallback)
    before = live_chain.COST_FAIL_OPEN.labels(reason='router_error')._value.get()
    failed = set()
    failed_targets = set()
    with pytest.raises(live_chain.ProviderChainUnavailable) as caught:
        await live_chain.connect_configured_chain(
            primary_service=STTService.parakeet,
            connect_primary=connect,
            callbacks={STTService.soniox: connect},
            failed=failed,
            failed_targets=failed_targets,
            models=['parakeet-window', 'soniox'],
            routing_uid='synthetic',
            routing_language='en',
            routing_models={'parakeet': 'parakeet-window', 'soniox': 'soniox'},
        )
    assert caught.value.retry_after == 5
    assert allocation not in str(caught.value)
    connect.assert_not_awaited()
    assert failed == failed_targets == set()
    assert live_chain.COST_FAIL_OPEN.labels(reason='router_error')._value.get() == before + 1
    fallback.assert_called_once_with(
        component='stt_selection',
        from_mode='parakeet',
        to_mode='parakeet',
        reason='config_incomplete',
        outcome='degraded',
    )
