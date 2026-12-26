import asyncio
import json
import re
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest
import yaml

from tests.unit.test_enrichment_llm_cost_metrics_are_scraped import _kept, _relabels
from tests.unit.test_listen_multichannel_mix_buffer_leak import _feed, _make_receiver
from tests.unit.test_listen_v3_rotation_continuation import _connect, _harness
from utils.observability import recording_stt as evidence
from utils.observability.demand_cohort import telemetry_call
from utils.stt.language_policy import record_live_connection


@pytest.fixture
def events(monkeypatch):
    rows = []
    monkeypatch.setattr(evidence.logger, 'info', lambda line: rows.append(json.loads(line)))
    return rows


def attach(host):
    host.request.sample_rate = 16000
    host.recording_stt = evidence.RecordingSTT(host)
    return host.recording_stt


def session():
    host = NS(
        request=NS(uid='private'),
        client_device_context=NS(platform='ios', app_version='1.2.3+123'),
        state=NS(current_conversation_id='recording'),
        receiver=NS(stt_socket=object()),
        persistence=Mock(),
    )
    attach(host)
    return host


@pytest.mark.parametrize(
    'speech,words,outcome', [(True, 2, 'words'), (True, 0, 'speech_no_words'), (False, 0, 'no_speech')]
)
def test_outcome_survives_billing_reset(events, speech, words, outcome):
    host = session()
    tracker = host.recording_stt
    record_live_connection(host, 'soniox')
    tracker.audio(16000)
    tracker.score(8000, speech)
    if words:
        tracker.committed('recording', [NS(text='private words')])
    host.state.words_transcribed_since_last_record = 0
    tracker.score(8000, False)
    tracker.finish()
    tracker.finish()
    (row,) = events
    assert (row['outcome'], row['words'], row['audio_ms'], row['speech_ms']) == (
        outcome,
        words,
        1000,
        500 if speech else 0,
    )
    assert row['recording_correlation_id'] == sha256(b'recording').hexdigest()[:16]
    assert 'private' not in json.dumps(row)
    assert not host.persistence.mock_calls


@pytest.mark.parametrize('flag,reason', [('server_batch_only', 'batch'), ('use_custom_stt', 'own_speech_engine')])
def test_unattached(events, flag, reason):
    host = session()
    setattr(host, flag, True)
    host.recording_stt.finish()
    assert events[0]['reason'] == reason and events[0]['outcome'] == 'not_attached'


def test_provider_change_and_error_are_local(events):
    host = session()
    record_live_connection(host, 'soniox')
    host.recording_stt.failed()
    record_live_connection(host, 'deepgram')
    host.state.current_conversation_id = 'next'
    host.recording_stt.leave('recording')
    host.recording_stt.finish()
    first, second = events
    assert first['provider_error'] and first['provider_changed']
    assert first['provider'] == second['provider'] == 'deepgram'
    assert not second['provider_error'] and not second['provider_changed']


@pytest.mark.anyio
async def test_failed_rotation_then_buffered_rollover_and_reconnect(monkeypatch, events):
    harness = _harness(monkeypatch)
    controller, _ = _connect(harness)
    tracker = attach(controller.host)
    await controller.prepare()
    first = controller.host.state.current_conversation_id
    arm = controller._persist_policy_and_arm_quiet_check

    async def fail(cid):
        raise RuntimeError('unconfirmed')

    controller._persist_policy_and_arm_quiet_check = fail
    tracker.audio(16000)
    tracker.score(16000, True)
    harness.now += timedelta(minutes=3)
    await controller._rotate_recording(first)
    assert controller.host.state.current_conversation_id == first and not events
    controller._persist_policy_and_arm_quiet_check = arm
    controller._rotation_retry_at = None
    harness.now += timedelta(seconds=61)
    await controller._rotate_recording(first)
    tracker.finish()
    assert [row['outcome'] for row in events] == ['uncertain', 'uncertain']
    assert [row['speech_ms'] for row in events] == [1000, None]
    reconnect, _ = _connect(harness)
    resumed = attach(reconnect.host)
    await reconnect.prepare()
    resumed.finish()
    assert len(events) == 3 and events[1]['recording_correlation_id'] == events[2]['recording_correlation_id']
    assert not events[2]['rollover_uncertain']


def test_multichannel_counts_decoded_channel_audio(events):
    receiver = _make_receiver(None)
    receiver.host.state.current_conversation_id = 'multi'
    tracker = attach(receiver.host)
    asyncio.run(_feed(receiver, [(0, bytes(320)), (1, bytes(320))]))
    tracker.finish()
    assert events[0]['audio_ms'] == 20 and events[0]['speech_ms'] is None


@pytest.mark.parametrize('broken', ['logger', 'counter'])
def test_observation_failure_does_not_escape(monkeypatch, broken):
    host = session()
    host.state.words_transcribed_since_last_record = 7
    logger, counter = Mock(), Mock()
    monkeypatch.setattr(evidence, 'logger', logger)
    monkeypatch.setattr(evidence, 'RECORDINGS', counter)
    (logger.info if broken == 'logger' else counter.labels).side_effect = RuntimeError()
    telemetry_call(host, 'recording_stt', 'finish')
    assert host.state.words_transcribed_since_last_record == 7 and not host.persistence.mock_calls
    logger.info.assert_called_once()
    counter.labels.assert_called_once()


def test_preinitialized_bounded_labels():
    assert len(evidence.RECORDINGS._metrics) == 6 * 4 * 5


def test_listen_scrapes_keep_counter():
    root = Path(__file__).resolve().parents[2]
    name = 'omi_live_recording_transcript_outcome_total'
    for profile in ('sidecar', 'backend_sync', 'sync', 'backend_integration'):
        assert _kept(name, _relabels(root / f'deploy/cloud_run_gmp_{profile}.yaml')), profile
    config = yaml.safe_load((root / 'charts/backend-listen/prod_omi_backend_listen_values.yaml').read_text())
    monitoring = config['podMonitoring']
    assert not re.fullmatch(monitoring['dropMetrics'], name)
    assert not re.fullmatch(monitoring['fastMetrics'], name)
    assert name.removesuffix('_total') not in monitoring['unreadFamilies']


def test_buffered_audio_marks_both_sides_and_then_clears(events):
    host = session()
    tracker = host.recording_stt
    host.receiver._recording_buffer = bytearray(32)
    tracker.leave('first')
    host.receiver._recording_buffer.clear()
    tracker.leave('second')
    tracker.finish()
    assert [row['rollover_uncertain'] for row in events] == [True, True, False]


def test_terminal_provider_failure_without_connection(events):
    host = session()
    host.state.stt_terminal_failure = True
    host.recording_stt.finish()
    assert events[0]['reason'] == 'provider_error' and events[0]['provider_error']
