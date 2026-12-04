"""SCA-6157: quarantine recovery and speech redrive treat pre-rollover stock as legacy.

A legacy unit's recovery intent records its billing month in the transaction that
mints the paid intent (panel F2), so a later switch-off cannot move the audio onto
the current month's allowance. Synthetic owners only; Firestore is in memory.
"""

from unittest.mock import Mock

import pytest

from tests.unit.test_batch_pipeline_quarantine_recovery import setup, legacy_dependencies, row  # noqa: F401
from tests.unit.test_batch_pipeline_speech_redrive import enabled
from tests.unit.test_batch_pipeline_empty_disposition import SERVING_ENV
from tests.unit.test_batch_pipeline_second_provider import second_setup
from utils.batch_pipeline import quarantine_recovery
from tests.unit.test_batch_pipeline_prepared_independent import duration_limited_unit, prepared_setup
from database.batch_pipeline_quarantine_recovery import RecoveryStore
from database.batch_pipeline_legacy_period import FIELD, SWITCH, unit_period
from utils.batch_pipeline.admission import LegacyWaiver
from utils.batch_pipeline.speech_redrive import prepared_independent_one, redrive_one

# 2026-11-20T08:00Z, before the 2026-12-01 rollover. The fixtures' capture clock is
# below the plausibility floor, so the billing month is the enqueue month.
LEGACY_ENQUEUED_AT = 1795161600.0
LEGACY_MONTH = '2026-11'


@pytest.fixture(autouse=True)
def switch_default(monkeypatch):
    monkeypatch.delenv(SWITCH, raising=False)


def _billing_survives_switch_off(monkeypatch, job):
    monkeypatch.setenv(SWITCH, 'off')
    assert unit_period(job) == LEGACY_MONTH


# --- F2: the recovery intent records the legacy month ----------------------------------------------


def test_quarantine_intent_records_the_legacy_month(setup, monkeypatch):
    client, _, binding, _, stt, recovery = setup
    row(client)['enqueued_at'] = LEGACY_ENQUEUED_AT
    recovery.recover('bad', binding.owner_id)
    stt.assert_called_once()
    assert row(client)[FIELD] == LEGACY_MONTH
    _billing_survives_switch_off(monkeypatch, row(client))


def test_quarantine_intent_of_new_stock_records_nothing(setup):
    client, _, binding, _, stt, recovery = setup
    recovery.recover('bad', binding.owner_id)
    stt.assert_called_once()
    assert FIELD not in row(client)


def test_speech_redrive_intent_records_the_legacy_month(setup, monkeypatch, legacy_dependencies):
    client, store, binding, artifacts, _, _, old = enabled(setup, monkeypatch, legacy_dependencies)
    monkeypatch.setattr('utils.batch_pipeline.speech_redrive.sync_allowed', lambda *a, **k: True)
    row(client)['enqueued_at'] = LEGACY_ENQUEUED_AT
    outcome = redrive_one(
        store, artifacts, 'bad', binding.owner_id, 'plan', old, server_flags=SERVING_ENV, clock=lambda: 100
    )
    assert outcome == 'recovered'
    assert row(client)[FIELD] == LEGACY_MONTH
    _billing_survives_switch_off(monkeypatch, row(client))


def test_guarded_takeover_intent_records_the_legacy_month(setup, monkeypatch, legacy_dependencies):
    client, store, binding, artifacts, _, _, soniox = prepared_setup(
        setup, monkeypatch, legacy_dependencies, speech=30.0
    )
    row(client)['enqueued_at'] = LEGACY_ENQUEUED_AT
    outcome = prepared_independent_one(
        store, artifacts, 'bad', binding.owner_id, 190, server_flags=SERVING_ENV, clock=lambda: 100
    )
    assert outcome == 'recovered'
    soniox.assert_called_once()
    assert row(client)[FIELD] == LEGACY_MONTH
    _billing_survives_switch_off(monkeypatch, row(client))


def test_guarded_takeover_retry_records_the_legacy_month(setup, monkeypatch, legacy_dependencies):
    client, store, binding, artifacts, _, _, soniox = prepared_setup(
        setup, monkeypatch, legacy_dependencies, speech=30.0
    )
    row(client)['enqueued_at'] = LEGACY_ENQUEUED_AT
    soniox.side_effect = [TimeoutError('synthetic'), soniox.return_value]
    first = prepared_independent_one(
        store, artifacts, 'bad', binding.owner_id, 190, server_flags=SERVING_ENV, clock=lambda: 100
    )
    assert first == 'failed_held'
    row(client).pop(FIELD)  # only the retry's own intent may record it now
    second = prepared_independent_one(
        store, artifacts, 'bad', binding.owner_id, 190, server_flags=SERVING_ENV, clock=lambda: 101
    )
    assert second == 'recovered'
    assert soniox.call_count == 2
    assert row(client)[FIELD] == LEGACY_MONTH


def test_duration_limited_reopen_records_the_legacy_month(setup, monkeypatch, legacy_dependencies):
    client, store, *_ = duration_limited_unit(setup, monkeypatch, legacy_dependencies)
    token = row(client)['recovery']['token']
    assert RecoveryStore(store).start_duration_limited(
        'bad', token, 200, audio_uri='gs://synthetic/audio', audio_seconds=75.0, legacy_usage_period=LEGACY_MONTH
    )
    assert row(client)[FIELD] == LEGACY_MONTH


def test_recorded_month_is_never_cleared_by_a_later_intent(setup, monkeypatch):
    client, _, binding, _, stt, recovery = setup
    row(client)[FIELD] = '2026-10'
    monkeypatch.setenv(SWITCH, 'off')
    recovery.recover('bad', binding.owner_id)
    stt.assert_called_once()
    assert row(client)[FIELD] == '2026-10'


# --- F5: each recovery/redrive allowance check waives legacy stock and only legacy stock ----------


@pytest.mark.parametrize('switch,held', [(None, False), ('off', True)])
def test_quarantine_allowance_checks_waive_legacy_stock(setup, monkeypatch, switch, held):
    """The pre-download and pre-call checks (one pass) refuse new stock and waive legacy stock."""
    client, _, binding, artifacts, stt, recovery = setup
    if switch:
        monkeypatch.setenv(SWITCH, switch)
    row(client)['enqueued_at'] = LEGACY_ENQUEUED_AT
    funding = Mock(return_value=False)
    monkeypatch.setattr(quarantine_recovery, 'sync_allowed', funding)
    outcome = recovery.recover('bad', binding.owner_id)
    if held:
        assert outcome == 'held' and row(client)['recovery_state'] == 'prepared'
        stt.assert_not_called()
        funding.assert_called_once()
    else:
        stt.assert_called_once()
        funding.assert_not_called()


@pytest.mark.parametrize('switch,second_calls', [(None, 1), ('off', 0)])
def test_second_provider_allowance_check_waives_legacy_stock(
    setup, monkeypatch, legacy_dependencies, switch, second_calls
):
    client, binding, _, _, second, recovery = second_setup(setup, monkeypatch, legacy_dependencies)
    if switch:
        monkeypatch.setenv(SWITCH, switch)
    row(client)['enqueued_at'] = LEGACY_ENQUEUED_AT
    # New stock passes the first provider's checks and is refused the extra call.
    funding = Mock(side_effect=[True, False])
    monkeypatch.setattr(quarantine_recovery, 'sync_allowed', funding)
    recovery.recover('bad', binding.owner_id)
    assert second.call_count == second_calls
    assert funding.call_count == (0 if second_calls else 2)


@pytest.mark.parametrize('switch,outcome', [(None, 'recovered'), ('off', 'allowance_held')])
def test_speech_redrive_preflight_waives_legacy_stock(setup, monkeypatch, legacy_dependencies, switch, outcome):
    client, store, binding, artifacts, _, _, old = enabled(setup, monkeypatch, legacy_dependencies)
    if switch:
        monkeypatch.setenv(SWITCH, switch)
    monkeypatch.setattr('utils.batch_pipeline.speech_redrive.sync_allowed', lambda *a, **k: False)
    row(client)['enqueued_at'] = LEGACY_ENQUEUED_AT
    result = redrive_one(
        store, artifacts, 'bad', binding.owner_id, 'plan', old, server_flags=SERVING_ENV, clock=lambda: 100
    )
    assert result == outcome


@pytest.mark.parametrize('switch,outcome', [(None, 'recovered'), ('off', 'allowance_held')])
def test_guarded_takeover_waives_legacy_stock(setup, monkeypatch, legacy_dependencies, switch, outcome):
    client, store, binding, artifacts, _, _, soniox = prepared_setup(
        setup, monkeypatch, legacy_dependencies, speech=30.0
    )
    if switch:
        monkeypatch.setenv(SWITCH, switch)
    monkeypatch.setattr('utils.batch_pipeline.speech_redrive.sync_allowed', lambda *a, **k: False)
    row(client)['enqueued_at'] = LEGACY_ENQUEUED_AT
    result = prepared_independent_one(
        store, artifacts, 'bad', binding.owner_id, 190, server_flags=SERVING_ENV, clock=lambda: 100
    )
    assert result == outcome
    assert soniox.call_count == (1 if outcome == 'recovered' else 0)


# --- F2 follow-up: the intent records the month the waiver used, never a recomputed one ------------


@pytest.fixture
def off_after_waive(monkeypatch):
    """Turn the switch off the moment a waiver is granted, before the paid intent starts."""
    granted = LegacyWaiver.__call__

    def waive_then_flip(self):
        waived = granted(self)
        if waived:
            monkeypatch.setenv(SWITCH, 'off')
        return waived

    monkeypatch.setattr(LegacyWaiver, '__call__', waive_then_flip)


def test_speech_redrive_intent_keeps_the_waived_month_after_a_switch_flip(
    setup, monkeypatch, legacy_dependencies, off_after_waive
):
    client, store, binding, artifacts, _, _, old = enabled(setup, monkeypatch, legacy_dependencies)
    funding = Mock(return_value=False)
    monkeypatch.setattr('utils.batch_pipeline.speech_redrive.sync_allowed', funding)
    row(client)['enqueued_at'] = LEGACY_ENQUEUED_AT
    outcome = redrive_one(
        store, artifacts, 'bad', binding.owner_id, 'plan', old, server_flags=SERVING_ENV, clock=lambda: 100
    )
    assert outcome == 'recovered'
    funding.assert_not_called()
    assert row(client)[FIELD] == LEGACY_MONTH


def test_quarantine_intent_keeps_the_waived_month_after_a_switch_flip(setup, monkeypatch, off_after_waive):
    client, _, binding, _, stt, recovery = setup
    funding = Mock(return_value=False)
    monkeypatch.setattr(quarantine_recovery, 'sync_allowed', funding)
    row(client)['enqueued_at'] = LEGACY_ENQUEUED_AT
    recovery.recover('bad', binding.owner_id)
    stt.assert_called_once()
    funding.assert_not_called()
    assert row(client)[FIELD] == LEGACY_MONTH


def test_guarded_takeover_intent_keeps_the_waived_month_after_a_switch_flip(
    setup, monkeypatch, legacy_dependencies, off_after_waive
):
    client, store, binding, artifacts, _, _, soniox = prepared_setup(
        setup, monkeypatch, legacy_dependencies, speech=30.0
    )
    monkeypatch.setattr('utils.batch_pipeline.speech_redrive.sync_allowed', lambda *a, **k: False)
    row(client)['enqueued_at'] = LEGACY_ENQUEUED_AT
    outcome = prepared_independent_one(
        store, artifacts, 'bad', binding.owner_id, 190, server_flags=SERVING_ENV, clock=lambda: 100
    )
    assert outcome == 'recovered'
    soniox.assert_called_once()
    assert row(client)[FIELD] == LEGACY_MONTH


def test_guarded_takeover_retry_keeps_the_waived_month_after_a_switch_flip(
    setup, monkeypatch, legacy_dependencies, off_after_waive
):
    client, store, binding, artifacts, _, _, soniox = prepared_setup(
        setup, monkeypatch, legacy_dependencies, speech=30.0
    )
    monkeypatch.setattr('utils.batch_pipeline.speech_redrive.sync_allowed', lambda *a, **k: False)
    row(client)['enqueued_at'] = LEGACY_ENQUEUED_AT
    soniox.side_effect = [TimeoutError('synthetic'), soniox.return_value]
    first = prepared_independent_one(
        store, artifacts, 'bad', binding.owner_id, 190, server_flags=SERVING_ENV, clock=lambda: 100
    )
    assert first == 'failed_held'
    row(client).pop(FIELD)  # only the retry's own intent may record it now
    monkeypatch.delenv(SWITCH)  # the retry pass waives again, then the switch flips again
    second = prepared_independent_one(
        store, artifacts, 'bad', binding.owner_id, 190, server_flags=SERVING_ENV, clock=lambda: 101
    )
    assert second == 'recovered'
    assert row(client)[FIELD] == LEGACY_MONTH
