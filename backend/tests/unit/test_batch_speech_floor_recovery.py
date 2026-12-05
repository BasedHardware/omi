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
    assert held_result_allowed(GUARDED, 'no_recoverable_speech', 0.6)
    assert not held_result_allowed(GUARDED, 'no_recoverable_speech', 1.2)
    # Cumulative census: an earlier larger measurement cannot be erased by a later small one.
    assert not held_result_allowed({**GUARDED, 'measured_held_vad_speech_seconds': 2.0}, 'no_recoverable_speech', 0.6)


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
    assert job['recovery']['no_vendor_call'] == {'version': 1, 'reason': 'speech_floor', 'vad_speech_seconds': 0.6}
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
