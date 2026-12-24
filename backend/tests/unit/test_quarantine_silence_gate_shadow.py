"""The stricter near-silence gate is only counted: recovery makes the same call and settles the same way."""

import logging

from prometheus_client import REGISTRY
import pytest

from tests.unit.test_batch_language_recovery import guarded, worker_receipt
from tests.unit.test_batch_pipeline_quarantine_recovery import setup, legacy_dependencies, row  # noqa: F401
from utils.batch_pipeline import silence_gate_shadow as shadow
from utils.batch_pipeline.contracts import vad_receipt

SWITCH = 'QUARANTINE_RECOVERY_SILENCE_GATE_SHADOW_ENABLED'
WORDS = [{'text': 'Synthetic.', 'timestamp': [0, 0.5], 'speaker': '0'}]


def counts():
    return {
        outcome: REGISTRY.get_sample_value('omi_batch_pipeline_quarantine_silence_shadow_total', {'outcome': outcome})
        for outcome in shadow.OUTCOMES
    }


@pytest.fixture
def recorded(monkeypatch):
    monkeypatch.delenv(SWITCH, raising=False)
    before = counts()
    return lambda: {key: value - before[key] for key, value in counts().items() if value != before[key]}


def unit(gpu, seconds=61):
    job = {'duration_seconds': seconds, 'audio_uri': 'gs://synthetic/audio'}
    if gpu is not None:
        job['worker_vad_receipt'] = vad_receipt(job['audio_uri'], seconds * 16000, gpu)
    return job


@pytest.mark.parametrize(
    'cpu, gpu, outcome',
    [
        (0.80, 2.73, 'would_close'),
        (0.03, 5.37, 'keep_gpu'),  # The 61 s unit with 183 real words.
        (0.0, 0.0, 'would_close'),  # A measured zero is a measurement.
        (1.20, 2.00, 'keep_cpu'),
        (1.0, 2.0, 'keep_cpu'),
        (0.5, 3.0, 'keep_gpu'),
        (0.5, None, 'missing_signal'),
        (None, 2.0, 'missing_signal'),
        (float('nan'), 2.0, 'missing_signal'),
        (-0.1, 2.0, 'missing_signal'),
    ],
)
def test_gate_outcome(recorded, cpu, gpu, outcome):
    shadow.observe_silence_gate(unit(gpu), cpu)
    assert recorded() == {outcome: 1}


def test_a_receipt_for_other_audio_is_a_missing_signal(recorded):
    job = unit(2.0)
    job['worker_vad_receipt']['input_uri_sha256'] = '0' * 64
    shadow.observe_silence_gate(job, 0.5)
    assert recorded() == {'missing_signal': 1}


def test_switch_off_counts_and_logs_nothing(recorded, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    monkeypatch.setenv(SWITCH, 'false')
    shadow.observe_silence_gate(unit(2.73), 0.8)
    assert recorded() == {} and not caplog.records


def test_log_line_holds_seconds_and_no_identifiers(recorded, caplog):
    caplog.set_level(logging.INFO)
    shadow.observe_silence_gate({**unit(2.73), 'owner_id': 'synthetic-owner', 'segment_id': 'bad'}, 0.8)
    assert [r.getMessage() for r in caplog.records] == [
        'event=quarantine_silence_gate_shadow outcome=would_close cpu_vad_s=0.80 gpu_vad_s=2.73 audio_s=61.0'
    ]


@pytest.mark.parametrize('mode', ['on', 'off', 'broken'])
@pytest.mark.parametrize(
    'speech, gpu, outcome', [(0.8, 2.73, 'would_close'), (1.2, 2.0, 'keep_cpu'), (0.8, None, 'missing_signal')]
)
def test_recovery_calls_and_settles_the_same_way(
    setup, monkeypatch, legacy_dependencies, recorded, mode, speech, gpu, outcome  # noqa: F811
):
    client, _, binding, artifacts, modulate, soniox, recovery, _ = guarded(
        setup, monkeypatch, legacy_dependencies, speech=speech
    )
    if gpu is not None:
        worker_receipt(client, gpu)
    if mode == 'off':
        monkeypatch.setenv(SWITCH, 'false')
    elif mode == 'broken':
        monkeypatch.setattr(shadow, 'SHADOW', None)
    modulate.return_value = (WORDS, 'ja')
    assert recovery.recover('bad', binding.owner_id) == 'recovered'
    modulate.assert_called_once()
    soniox.assert_not_called()
    payload = artifacts.persist_recovery_result.call_args.args[1]
    assert [word['word'] for word in payload['words']] == ['Synthetic.']
    job = row(client)
    assert job['recovery_state'] == 'recovered' and job['result']['outcome'] == 'success'
    assert job['measured_held_vad_speech_seconds'] == pytest.approx(max(speech, gpu or 0))
    assert recorded() == ({outcome: 1} if mode == 'on' else {})


def test_a_unit_the_live_floor_closes_is_not_counted(setup, monkeypatch, legacy_dependencies, recorded):  # noqa: F811
    _, _, binding, _, modulate, _, recovery, _ = guarded(setup, monkeypatch, legacy_dependencies, speech=0.6)
    monkeypatch.setenv('OMI_RELIABILITY_EXPERIMENTS', 'speech_first_lid')
    assert recovery.recover('bad', binding.owner_id) == 'recovered'
    modulate.assert_not_called()
    assert recorded() == {}
