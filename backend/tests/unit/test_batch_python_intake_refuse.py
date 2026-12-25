"""BATCH_PIPELINE_PYTHON_INTAKE_REFUSE: the Python paths Go cannot take stop admitting."""

import json
from types import SimpleNamespace
from typing import Any, cast

import pytest

from config import batch_pipeline_coalescing
from utils.batch_pipeline import go_engine, go_session_intake, intake, serving
from utils.observability import batch_rollout
from utils.sync.legacy_dark import LegacySyncMode

FLAG = 'BATCH_PIPELINE_PYTHON_INTAKE_REFUSE'
PYTHON = SimpleNamespace(engine='python')
EXCLUSIONS = dict(
    journal=False,
    byok=False,
    repair=False,
    release=False,
    held_decode=False,
    coalesced=False,
    record_target=False,
    prior_content=False,
)


def reason(pin=PYTHON, mode=LegacySyncMode.DARK, batch_enabled=True, **excluded):
    return go_session_intake.python_intake_reason(
        'synthetic-owner', pin, mode, batch_enabled, **{**EXCLUSIONS, **excluded}
    )


def test_reason_is_the_first_enroll_exclusion_in_order():
    assert reason(release=True, held_decode=True) == 'release'
    assert reason(held_decode=True) == 'held_decode'
    assert reason(coalesced=True, prior_content=True) == 'coalesced'
    assert reason(prior_content=True) == 'prior_content'
    assert reason(journal=True, byok=True) == 'journal'


def test_reason_without_an_exclusion_names_the_owner_gate(monkeypatch):
    monkeypatch.setattr(go_session_intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(go_session_intake, 'step0_session_cohort_contains', lambda uid: False)
    monkeypatch.setattr(go_session_intake, 'external_session_cohort_contains', lambda uid, **_: False)
    assert reason(pin=SimpleNamespace(engine='to_python')) == 'handback'
    assert reason(mode=LegacySyncMode.ON) == 'legacy_mode'
    assert reason(batch_enabled=False) == 'batch_disabled'
    assert reason() == 'cohort'
    monkeypatch.setattr(go_session_intake, 'external_session_cohort_contains', lambda uid, **_: True)
    assert reason() == 'other'


@pytest.mark.parametrize('flag,expected', [(None, True), ('false', True), ('true', False)])
def test_refusing_python_intake_stops_new_coalescing_holds(monkeypatch, flag, expected):
    monkeypatch.setenv('BATCH_PIPELINE_UPLOAD_COALESCING_ENABLED', 'true')
    if flag is None:
        monkeypatch.delenv(FLAG, raising=False)
    else:
        monkeypatch.setenv(FLAG, flag)
    assert batch_pipeline_coalescing.enabled() is expected


@pytest.mark.asyncio
async def test_refused_repair_keeps_the_original_job_and_answers_retryable_503(monkeypatch):
    from utils.batch_pipeline import artifact_reupload

    monkeypatch.setenv(FLAG, 'true')

    async def restore(*args, **kwargs):
        raise AssertionError('refused repair must not restage Python units')

    monkeypatch.setattr(artifact_reupload, 'restore_upload', restore)
    previous = {'dispatch_protocol': 'batch_v1', 'job_id': 'bp_original', 'artifact_missing_units': ['segment']}
    marks = []
    monkeypatch.setattr(intake.designed_refusal, 'mark_designed_refusal', marks.append)
    response = await intake._repair_prior_upload(None, previous, 'synthetic-owner', 'content', [], None, None, {})
    assert marks == ['python_intake_refused']
    assert response.status_code == 503
    assert response.headers['retry-after'] == '30'
    assert json.loads(response.body)['code'] == 'sync_batch_unavailable'


def test_refusing_python_intake_leaves_allowance_holds_parked(monkeypatch):
    # Both the dedicated loop and the maintenance pass call this tick; it must not touch the store.
    monkeypatch.setenv(FLAG, 'true')
    assert serving.Serving.tick_allowance_holds(SimpleNamespace()) == 0


@pytest.mark.parametrize('receipt,outcome', [({'outcome': 'batch'}, 'ok'), ({'outcome': 'refused'}, 'error')])
def test_python_admission_counts_by_reason(receipt, outcome):
    counter = batch_rollout.python_intake(outcome, 'coalesced')
    before = counter._value.get()
    assert go_engine.attempt_python_admission(lambda store: receipt, object(), reason='coalesced') == receipt
    assert counter._value.get() == before + 1


@pytest.mark.parametrize('cause', ['readiness', 'transport', 'grant_expired', 'account_policy'])
def test_refusal_cause_from_handoff_gate(monkeypatch, cause):
    from database import batch_engine_pin as pins
    from utils.batch_pipeline import go_session

    monkeypatch.setattr(pins, 'session_cohort_contains', lambda uid, **_: cause != 'grant_expired')
    monkeypatch.setattr(pins, 'session_log_configured', lambda: cause != 'transport')
    monkeypatch.setattr(pins, 'step0_session_cohort_contains', lambda uid: False)
    monkeypatch.setattr(go_session, '_call', lambda *a: None)
    with pytest.raises(pins.GoCohortRefused) as error:
        if cause == 'readiness':
            go_session.require_ready_transport('synthetic-owner')
        else:
            pins.require_go_cohort('synthetic-owner', {'private_cloud_sync_enabled': False})
    assert error.value.cause.value == cause


def test_only_python_ok_other_has_a_closed_refusal_label():
    cause = batch_rollout.RefusalCause.READINESS
    assert batch_rollout.python_intake('ok', 'other', cast(Any, 'sensitive')) is batch_rollout.python_intake(
        'ok', 'other'
    )
    assert batch_rollout.python_intake('error', 'other', cause) is batch_rollout.python_intake('error', 'other')
    assert batch_rollout.python_intake('ok', 'cohort', cause) is batch_rollout.python_intake('ok', 'cohort')
    for metric in batch_rollout.INTAKE.collect():
        for sample in metric.samples:
            labels = sample.labels
            if labels['refusal_cause']:
                assert labels['refusal_cause'] in {value.value for value in batch_rollout.RefusalCause}
                assert (labels['engine'], labels['outcome'], labels['reason']) == ('python', 'ok', 'other')
