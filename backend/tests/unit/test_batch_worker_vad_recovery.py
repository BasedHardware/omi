"""Ordinary worker failures retain the same acoustic evidence as language guards."""

import pytest
import io
import wave

from tests.unit.test_batch_pipeline_quarantine_recovery import setup, legacy_dependencies, row  # noqa: F401
from tests.unit.test_batch_language_recovery import guarded, worker_receipt, WORDS, assert_worker_vad_result


def ordinary(setup, monkeypatch, legacy_dependencies, *, automatic=True):
    values = guarded(setup, monkeypatch, legacy_dependencies, speech=0, automatic=automatic)
    row(values[0])['worker_failure'] = {'stage': 'assemble_words', 'reason': 'no_owned_words'}
    return values


@pytest.mark.parametrize('seconds', [1.5, 4.384])
def test_ordinary_worker_speech_survives_zero_cpu_vad(setup, monkeypatch, legacy_dependencies, seconds):
    client, _, binding, artifacts, modulate, soniox, recovery, _ = ordinary(setup, monkeypatch, legacy_dependencies)
    worker_receipt(client, seconds)
    modulate.return_value = (WORDS, 'vi')
    assert recovery.recover('bad', binding.owner_id) == 'recovered'
    assert_worker_vad_result(client, artifacts.persist_recovery_result.call_args.args[1], seconds)
    assert row(client)['recovery']['recognizers']['modulate']['outcome'] == 'words'
    modulate.assert_called_once()
    soniox.assert_not_called()


@pytest.mark.parametrize(
    'duration,speech,reason',
    [
        (20.00025, 2.008125, 'no_owned_words'),
        (6.4294375, 1.0828125, 'empty_asr'),
        (10, 1.38375, 'no_owned_words'),
        (30.4655625, 2.87775, 'no_owned_words'),
        (10.66, 4.62375, 'empty_asr'),
    ],
)
def test_observed_held_geometry_recovers_without_erasing_acoustic_speech(
    setup, monkeypatch, legacy_dependencies, duration, speech, reason
):
    from utils.batch_pipeline.contracts import projection_speech_spans

    client, _, binding, artifacts, modulate, soniox, recovery, _ = ordinary(setup, monkeypatch, legacy_dependencies)
    job = row(client)
    job['duration_seconds'] = duration
    job['worker_failure']['reason'] = reason
    worker_receipt(client, speech)
    audio = io.BytesIO()
    with wave.open(audio, 'wb') as handle:
        handle.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        handle.writeframes(b'\0' * (round(duration * 16000) * 2))
    artifacts.fetch_audio.return_value = audio.getvalue()
    modulate.return_value = (WORDS, 'vi')
    assert recovery.recover('bad', binding.owner_id) == 'recovered'
    payload = artifacts.persist_recovery_result.call_args.args[1]
    assert payload['audio_seconds'] == pytest.approx(duration, abs=1 / 16000)
    assert payload['speech_seconds'] == pytest.approx(speech, abs=1 / 16000)
    assert sum(s['end'] - s['start'] for s in projection_speech_spans(payload, duration)) == pytest.approx(speech)
    assert row(client)['measured_held_vad_speech_seconds'] == pytest.approx(speech)
    modulate.assert_called_once()
    soniox.assert_not_called()
    assert recovery.recover('bad', binding.owner_id) == 'held'
    modulate.assert_called_once()


@pytest.mark.parametrize('seconds', [0.032, 0.725625, 0.945])
def test_ordinary_worker_speech_under_the_floor_closes_without_a_vendor_call(
    setup, monkeypatch, legacy_dependencies, seconds
):
    client, _, binding, artifacts, modulate, soniox, recovery, _ = ordinary(setup, monkeypatch, legacy_dependencies)
    worker_receipt(client, seconds)
    assert recovery.recover('bad', binding.owner_id) == 'recovered'
    payload = artifacts.persist_recovery_result.call_args.args[1]
    assert payload['outcome'] == 'no_recoverable_speech'
    assert payload['words'] == []
    assert payload['worker_vad_speech_seconds'] == pytest.approx(seconds)
    modulate.assert_not_called()
    soniox.assert_not_called()


@pytest.mark.parametrize('proof', ['missing', 'wrong_input', 'subframe'])
def test_ordinary_zero_cpu_vad_needs_bound_worker_proof(setup, monkeypatch, legacy_dependencies, proof):
    client, _, binding, artifacts, modulate, soniox, recovery, _ = ordinary(setup, monkeypatch, legacy_dependencies)
    receipt = worker_receipt(client, 0.016 if proof == 'subframe' else 1.5)
    if proof == 'missing':
        row(client).pop('worker_vad_receipt')
    elif proof == 'wrong_input':
        receipt['input_uri_sha256'] = '0' * 64
    assert recovery.recover('bad', binding.owner_id) == 'failed_held'
    assert row(client)['measured_held_vad_speech_seconds'] == (0.016 if proof == 'subframe' else 1.5)
    assert not row(client).get('result')
    artifacts.persist_recovery_result.assert_not_called()
    modulate.assert_not_called()
    soniox.assert_not_called()


def test_ordinary_bound_worker_vad_does_not_bypass_funding(setup, monkeypatch, legacy_dependencies):
    client, _, binding, artifacts, modulate, soniox, recovery, _ = ordinary(setup, monkeypatch, legacy_dependencies)
    worker_receipt(client, 1.5)
    monkeypatch.setattr('utils.batch_pipeline.quarantine_recovery.sync_allowed', lambda *a, **kw: False)
    assert recovery.recover('bad', binding.owner_id) == 'held'
    assert row(client)['measured_held_vad_speech_seconds'] == 1.5
    assert not row(client)['recovery'].get('recognizers')
    artifacts.persist_recovery_result.assert_not_called()
    modulate.assert_not_called()
    soniox.assert_not_called()


def test_ordinary_empty_response_keeps_worker_speech_and_spends_each_provider_once(
    setup, monkeypatch, legacy_dependencies
):
    client, _, binding, artifacts, modulate, soniox, recovery, _ = ordinary(setup, monkeypatch, legacy_dependencies)
    worker_receipt(client, 1.5)
    modulate.return_value = ([], 'vi')
    assert recovery.recover('bad', binding.owner_id) == 'failed_held'
    assert row(client)['recovery']['failure'] == {'stage': 'response_validation', 'reason': 'empty_asr'}
    assert row(client)['measured_held_vad_speech_seconds'] == 1.5
    assert row(client)['recovery']['recognizers']['modulate']['outcome'] == 'empty'
    assert recovery.recover('bad', binding.owner_id) == 'held'
    artifacts.persist_recovery_result.assert_not_called()
    modulate.assert_called_once()
    soniox.assert_called_once()
    assert row(client)['recovery']['recognizers']['soniox']['outcome'] == 'empty'


@pytest.mark.parametrize('outcome', ['words', 'error', 'error_words', 'error_error', 'privacy', 'privacy_after_error'])
def test_ordinary_serving_async_preserves_receipts_and_privacy(
    setup, monkeypatch, legacy_dependencies, caplog, outcome
):
    import asyncio

    client, _, binding, artifacts, modulate, soniox, recovery, _ = ordinary(setup, monkeypatch, legacy_dependencies)
    worker_receipt(client, 1.5)
    if outcome.startswith('error'):
        modulate.side_effect = RuntimeError('SYNTHETIC_PRIVATE_SENTINEL')
        if outcome == 'error_words':
            soniox.return_value = (WORDS, 'vi')
        elif outcome == 'error_error':
            soniox.side_effect = RuntimeError('SYNTHETIC_PRIVATE_SENTINEL')
    elif outcome == 'privacy_after_error':
        from database.batch_pipeline_privacy import privacy_owner_key

        def revoke(*args, **kwargs):
            client.rows[('batch_pipeline_privacy', privacy_owner_key(binding.owner_id))] = {'generation': 1}
            raise RuntimeError('SYNTHETIC_PRIVATE_SENTINEL')

        modulate.side_effect = revoke
    elif outcome == 'privacy':
        client.rows[('users', binding.owner_id)]['migration_status'] = 'pending'
    else:
        modulate.return_value = (WORDS, 'vi')
    expected = {
        'words': 'recovered',
        'error': 'failed_held',
        'error_words': 'recovered',
        'error_error': 'failed_held',
        'privacy': 'cancelled',
        'privacy_after_error': 'cancelled',
    }[outcome]
    assert asyncio.run(recovery.recover_async('bad', binding.owner_id)) == expected
    if outcome == 'privacy':
        modulate.assert_not_called()
    elif outcome == 'privacy_after_error':
        # Revocation fences receipt writes as well as the next provider call.
        modulate.assert_called_once()
        assert not row(client)['recovery'].get('recognizers')
    else:
        assert row(client)['recovery']['recognizers']['modulate']['outcome'] == (
            'words' if outcome == 'words' else 'error'
        )
        modulate.assert_called_once()
    if expected != 'recovered':
        artifacts.persist_recovery_result.assert_not_called()
    if outcome.startswith('error'):
        # Provider failures intentionally use the same fenced independent path
        # as empty answers, but the failed first call is never empty evidence.
        soniox.assert_called_once()
        receipts = row(client)['recovery']['recognizers']
        assert receipts['modulate']['word_count'] is None
        assert (
            receipts['soniox']['outcome'] == {'error': 'empty', 'error_words': 'words', 'error_error': 'error'}[outcome]
        )
        if expected == 'failed_held':
            assert row(client)['recovery']['failure'] == {'stage': 'provider', 'reason': 'provider_failed'}
            assert row(client)['measured_held_vad_speech_seconds'] == 1.5
        else:
            assert_worker_vad_result(client, artifacts.persist_recovery_result.call_args.args[1], 1.5)
        assert row(client)['audio_uri'] == 'gs://synthetic/audio'
        assert asyncio.run(recovery.recover_async('bad', binding.owner_id)) == 'held'
        modulate.assert_called_once()
        soniox.assert_called_once()
    else:
        soniox.assert_not_called()
    assert 'SYNTHETIC_PRIVATE_SENTINEL' not in caplog.text
    assert 'SYNTHETIC_PRIVATE_SENTINEL' not in repr(row(client))
