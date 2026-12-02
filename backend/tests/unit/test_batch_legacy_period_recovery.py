"""SCA-6157: quarantine recovery and speech redrive treat pre-rollover stock as legacy.

A legacy unit's recovery intent records its billing month in the transaction that
mints the paid intent (panel F2), so a later switch-off cannot move the audio onto
the current month's allowance. Synthetic owners only; Firestore is in memory.
"""

import pytest

from tests.unit.test_batch_pipeline_quarantine_recovery import setup, legacy_dependencies, row  # noqa: F401
from tests.unit.test_batch_pipeline_speech_redrive import enabled
from tests.unit.test_batch_pipeline_empty_disposition import SERVING_ENV
from tests.unit.test_batch_pipeline_prepared_independent import duration_limited_unit, prepared_setup
from database.batch_pipeline_quarantine_recovery import RecoveryStore
from database.batch_pipeline_legacy_period import FIELD, SWITCH, binding_period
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
    assert binding_period([job]) == LEGACY_MONTH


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
