"""Quarantine recovery closes a unit below the strict-VAD speech floor without a vendor call (SCA-6889).

Near-silence froze native record units 'und'; recovery sent them to Velma multi, which invented text on the
silence. Behind ``speech_first_lid`` a unit whose strict speech is under the floor closes as no recoverable
speech, labelled with the floor rather than a recognizer.
"""

from unittest.mock import Mock

import pytest

from config.batch_language_recovery import SPEECH_FLOOR_SECONDS, below_speech_floor
from tests.unit.test_batch_language_recovery import guarded
from tests.unit.test_batch_pipeline_quarantine_recovery import setup, legacy_dependencies, row  # noqa: F401
from utils.batch_pipeline.contracts import held_result_allowed
from utils.batch_pipeline.quarantine_recovery import speech_floor_close
from utils.batch_pipeline.recovery_disposition import (
    SPEECH_FLOOR_PROVIDER,
    RecoveryFailure,
    result_outcome,
    result_vad_evidence,
    speech_floor_payload,
)

GUARDED = {'duration_seconds': 30, 'worker_failure': {'stage': 'vad_windows', 'reason': 'unsupported_language'}}


def floor_on(monkeypatch):
    monkeypatch.setenv('OMI_RELIABILITY_EXPERIMENTS', 'speech_first_lid')


def test_floor_is_shared_with_the_language_proof():
    from utils.stt import batch_language

    assert batch_language.SPEECH_FLOOR_SECONDS is SPEECH_FLOOR_SECONDS == 1.0
    assert below_speech_floor(0.0) and below_speech_floor(0.99)
    assert not below_speech_floor(1.0) and not below_speech_floor(None) and not below_speech_floor(float('nan'))


def test_floor_payload_names_the_floor_and_validates_only_below_it():
    payload = speech_floor_payload(30.0, [{'start': 3.0, 'end': 3.6}])
    assert result_outcome(payload) == 'no_recoverable_speech'
    assert payload['words_provider'] == SPEECH_FLOOR_PROVIDER
    assert payload['recognition_evidence'] == {'strict_vad_speech': 'below_floor', 'floor_seconds': 1.0}
    assert payload['words'] == [] and payload['speech_seconds'] == pytest.approx(0.6)
    with pytest.raises(RecoveryFailure):
        speech_floor_payload(30.0, [{'start': 3.0, 'end': 4.2}])
    with pytest.raises(RecoveryFailure):
        result_outcome({**payload, 'recognition_evidence': {'gpu_padded_retry': 'empty'}})
    with pytest.raises(RecoveryFailure):
        result_outcome({**payload, 'words': [{'text': 'x'}]})


def test_guarded_unit_may_settle_below_the_floor_and_never_above_it():
    assert held_result_allowed(GUARDED, 'no_recoverable_speech', 0.6, floor_limit_seconds=1.0)
    assert not held_result_allowed(GUARDED, 'no_recoverable_speech', 1.2, floor_limit_seconds=1.0)
    # Cumulative census: an earlier larger measurement cannot be erased by a later small one.
    assert not held_result_allowed(
        {**GUARDED, 'measured_held_vad_speech_seconds': 2.0},
        'no_recoverable_speech',
        0.6,
        floor_limit_seconds=1.0,
    )
    # Recognizer exhaustion has its own receipt rule; it cannot borrow a live speech-floor value.
    assert not held_result_allowed(GUARDED, 'no_recoverable_speech', 0.6)


def test_close_needs_every_vad_below_the_floor_and_the_rule(monkeypatch):
    spans = [{'start': 0, 'end': 0.6}]
    assert not speech_floor_close(GUARDED, 'uid', spans, 0.6, None)  # rule off: today's route
    floor_on(monkeypatch)
    assert speech_floor_close(GUARDED, 'uid', spans, 0.6, None)
    assert speech_floor_close(GUARDED, 'uid', spans, 0.6, 0.8)
    assert not speech_floor_close(GUARDED, 'uid', spans, 0.6, 2.5)  # the worker heard more speech
    assert not speech_floor_close(GUARDED, 'uid', [{'start': 0, 'end': 1.4}], 1.4, None)
    assert not speech_floor_close(GUARDED, 'uid', [], 0.0, None)  # no VAD heard anything: existing silence rules
    assert speech_floor_close(GUARDED, 'uid', [], 0.0, 0.4)  # only the worker heard sub-floor speech
    assert not speech_floor_close(GUARDED, 'uid', [], 0.0, 2.0)
    assert not speech_floor_close({**GUARDED, 'measured_held_vad_speech_seconds': 3.0}, 'uid', spans, 0.6, None)


def test_guarded_unit_below_the_floor_closes_without_any_vendor(setup, monkeypatch, legacy_dependencies):
    client, _, binding, artifacts, modulate, soniox, recovery, _ = guarded(
        setup, monkeypatch, legacy_dependencies, speech=0.6
    )
    floor_on(monkeypatch)
    meter = Mock()
    monkeypatch.setattr('utils.batch_pipeline.quarantine_recovery.record_accepted', meter)
    assert recovery.recover('bad', binding.owner_id) == 'recovered'
    payload = artifacts.persist_recovery_result.call_args.args[1]
    assert result_outcome(payload) == 'no_recoverable_speech'
    assert payload['words_provider'] == SPEECH_FLOOR_PROVIDER
    job = row(client)
    assert job['result']['outcome'] == 'no_recoverable_speech'
    assert job['recovery']['no_vendor_call'] == {
        'version': 1,
        'reason': 'speech_floor',
        'vad_speech_seconds': 0.6,
        'floor_seconds': SPEECH_FLOOR_SECONDS,
    }
    assert not job['recovery'].get('recognizers')
    modulate.assert_not_called()
    soniox.assert_not_called()
    meter.assert_not_called()


def test_rule_off_keeps_the_multilingual_route(setup, monkeypatch, legacy_dependencies):
    _, _, binding, artifacts, modulate, _, recovery, _ = guarded(setup, monkeypatch, legacy_dependencies, speech=0.6)
    monkeypatch.delenv('OMI_RELIABILITY_EXPERIMENTS', raising=False)
    modulate.return_value = ([{'text': 'Synthetic.', 'timestamp': [0, 0.5], 'speaker': '0'}], 'ja')
    recovery.recover('bad', binding.owner_id)
    modulate.assert_called_once()


def test_unit_at_the_floor_still_reaches_the_recognizer(setup, monkeypatch, legacy_dependencies):
    _, _, binding, _, modulate, _, recovery, _ = guarded(setup, monkeypatch, legacy_dependencies, speech=1.5)
    floor_on(monkeypatch)
    recovery.recover('bad', binding.owner_id)
    modulate.assert_called_once()


def test_start_refuses_a_floor_close_above_the_floor(setup, monkeypatch, legacy_dependencies):
    client, _, binding, _, modulate, _, recovery, _ = guarded(setup, monkeypatch, legacy_dependencies, speech=0.6)
    floor_on(monkeypatch)
    real_start = recovery.protocol.start
    seen = {}

    def start(segment_id, token, now, **kwargs):
        seen['token'] = token
        with pytest.raises(ValueError):
            real_start(segment_id, token, now, **{**kwargs, 'speech_floor_seconds': 1.5})
        with pytest.raises(ValueError):
            real_start(segment_id, token, now, **{**kwargs, 'local_silence': True})
        return real_start(segment_id, token, now, **kwargs)

    monkeypatch.setattr(recovery.protocol, 'start', start)
    assert recovery.recover('bad', binding.owner_id) == 'recovered'
    assert seen['token'] and row(client)['recovery']['no_vendor_call']['reason'] == 'speech_floor'
    modulate.assert_not_called()


def test_closed_payload_keeps_validating_after_the_floor_is_tuned(monkeypatch):
    import config.batch_language_recovery as recovery_config

    payload = speech_floor_payload(30.0, [{'start': 3.0, 'end': 3.8}])
    monkeypatch.setattr(recovery_config, 'SPEECH_FLOOR_SECONDS', 0.5)
    assert result_outcome(payload) == 'no_recoverable_speech'  # judged against the floor it was closed under
    with pytest.raises(RecoveryFailure):
        result_outcome({**payload, 'recognition_evidence': {'strict_vad_speech': 'below_floor', 'floor_seconds': 0.5}})
    with pytest.raises(RecoveryFailure):
        result_outcome({**payload, 'worker_vad_speech_seconds': 1.2})


def test_worker_heard_sub_floor_speech_the_cpu_vad_missed(setup, monkeypatch, legacy_dependencies):
    """Panel F1: empty strict spans plus a bound 0.4 s worker receipt must not reach Velma."""
    from tests.unit.test_batch_language_recovery import worker_receipt

    client, _, binding, artifacts, modulate, soniox, recovery, _ = guarded(
        setup, monkeypatch, legacy_dependencies, speech=0
    )
    worker_receipt(client, 0.4)
    floor_on(monkeypatch)
    assert recovery.recover('bad', binding.owner_id) == 'recovered'
    payload = artifacts.persist_recovery_result.call_args.args[1]
    assert payload['words_provider'] == SPEECH_FLOOR_PROVIDER
    assert payload['speech_seconds'] == 0 and payload['worker_vad_speech_seconds'] == pytest.approx(0.4)
    assert row(client)['recovery']['no_vendor_call']['vad_speech_seconds'] == pytest.approx(0.4)
    assert row(client)['measured_held_vad_speech_seconds'] == pytest.approx(0.4)
    assert result_vad_evidence(payload) == pytest.approx(0.4)
    modulate.assert_not_called()
    soniox.assert_not_called()


def test_worker_heard_real_speech_keeps_the_recognizer(setup, monkeypatch, legacy_dependencies):
    from tests.unit.test_batch_language_recovery import worker_receipt

    client, _, binding, _, modulate, _, recovery, _ = guarded(setup, monkeypatch, legacy_dependencies, speech=0)
    worker_receipt(client, 2)
    floor_on(monkeypatch)
    recovery.recover('bad', binding.owner_id)
    modulate.assert_called_once()


def test_floor_close_without_strict_spans_needs_the_worker_measure():
    assert result_outcome(speech_floor_payload(30.0, [], 0.4)) == 'no_recoverable_speech'
    with pytest.raises(RecoveryFailure):
        speech_floor_payload(30.0, [])  # no VAD heard anything: not a floor close
    with pytest.raises(RecoveryFailure):
        speech_floor_payload(30.0, [], 0.0)


def _interrupt_first_floor_settlement(monkeypatch, recovery):
    settle = recovery.protocol.settle
    interrupted = False

    def interrupt(*args, **kwargs):
        nonlocal interrupted
        if (
            not interrupted
            and kwargs.get('outcome') == 'no_recoverable_speech'
            and len(args) > 3
            and args[3] is not None
        ):
            interrupted = True
            return False  # The upload exists, but this worker did not settle it.
        return settle(*args, **kwargs)

    monkeypatch.setattr(recovery.protocol, 'settle', interrupt)
    return settle


def test_uploaded_floor_result_reconciles_after_live_floor_is_lowered(setup, monkeypatch, legacy_dependencies):
    from config import batch_language_recovery as floor_config
    from tests.unit.test_batch_language_recovery import worker_receipt

    client, _, binding, artifacts, modulate, soniox, recovery, _ = guarded(
        setup, monkeypatch, legacy_dependencies, speech=0
    )
    worker_receipt(client, 0.4)
    floor_on(monkeypatch)
    settle = _interrupt_first_floor_settlement(monkeypatch, recovery)
    assert recovery.recover('bad', binding.owner_id) == 'result_held'
    payload = artifacts.persist_recovery_result.call_args.args[1]
    assert payload['recognition_evidence']['floor_seconds'] == 1.0
    assert result_vad_evidence(payload) == pytest.approx(0.4)

    artifacts.find_recovery_result.return_value = 'gs://synthetic/floor-result'
    artifacts.load_result.return_value = payload
    monkeypatch.setattr(floor_config, 'SPEECH_FLOOR_SECONDS', 0.3)
    monkeypatch.setattr(recovery.protocol, 'settle', settle)
    assert recovery.recover('bad', binding.owner_id) == 'reconciled'
    assert row(client)['result']['outcome'] == 'no_recoverable_speech'
    assert row(client)['measured_held_vad_speech_seconds'] == pytest.approx(0.4)
    modulate.assert_not_called()
    soniox.assert_not_called()


def test_settlement_veto_uses_saved_floor_and_latest_census_after_floor_rises(setup, monkeypatch, legacy_dependencies):
    from config import batch_language_recovery as floor_config

    client, _, binding, artifacts, modulate, soniox, recovery, _ = guarded(
        setup, monkeypatch, legacy_dependencies, speech=0.8
    )
    floor_on(monkeypatch)
    settle = _interrupt_first_floor_settlement(monkeypatch, recovery)
    assert recovery.recover('bad', binding.owner_id) == 'result_held'
    payload = artifacts.persist_recovery_result.call_args.args[1]
    artifacts.find_recovery_result.return_value = 'gs://synthetic/floor-result'
    artifacts.load_result.return_value = payload
    monkeypatch.setattr(floor_config, 'SPEECH_FLOOR_SECONDS', 2.0)

    def race_with_newer_census(*args, **kwargs):
        # Simulate a concurrent observer between caller validation and the CAS settlement.
        row(client)['measured_held_vad_speech_seconds'] = 1.2
        return settle(*args, **kwargs)

    monkeypatch.setattr(recovery.protocol, 'settle', race_with_newer_census)
    assert recovery.recover('bad', binding.owner_id) == 'held'
    assert row(client)['measured_held_vad_speech_seconds'] == pytest.approx(1.2)
    assert 'result' not in row(client)
    assert row(client)['recovery_state'] == 'running'
    modulate.assert_not_called()
    soniox.assert_not_called()


def test_late_floor_upload_uses_its_no_vendor_intent_without_paid_receipt_or_call(
    setup, monkeypatch, legacy_dependencies
):
    from config import batch_language_recovery as floor_config

    client, _, binding, artifacts, modulate, soniox, recovery, _ = guarded(
        setup, monkeypatch, legacy_dependencies, speech=0.8
    )
    floor_on(monkeypatch)
    settle = _interrupt_first_floor_settlement(monkeypatch, recovery)
    assert recovery.recover('bad', binding.owner_id) == 'result_held'
    payload = artifacts.persist_recovery_result.call_args.args[1]
    old_token = row(client)['recovery']['token']
    assert row(client)['recovery']['no_vendor_call']['reason'] == 'speech_floor'

    # The first probe misses the uploaded object; a single local-only replacement is prepared.
    recovery.clock = lambda: 1001
    assert recovery.recover('bad', binding.owner_id) == 'held'
    new_marker = row(client)['recovery']
    assert new_marker['token'] != old_token
    history = new_marker['missing_result_history'][0]
    assert history['token'] == old_token
    assert history['no_vendor_call']['reason'] == 'speech_floor'
    assert not history.get('recognizers')

    artifacts.find_recovery_result.side_effect = lambda _item, token: (
        'gs://synthetic/late-floor-result' if token == old_token else None
    )
    artifacts.load_result.return_value = payload
    monkeypatch.setattr(floor_config, 'SPEECH_FLOOR_SECONDS', 0.5)
    monkeypatch.setattr(recovery.protocol, 'settle', settle)
    assert recovery.recover('bad', binding.owner_id) == 'reconciled'
    assert row(client)['recovery_state'] == 'recovered'
    assert row(client)['result']['result_uri'] == 'gs://synthetic/late-floor-result'
    assert artifacts.persist_recovery_result.call_count == 1
    modulate.assert_not_called()
    soniox.assert_not_called()
