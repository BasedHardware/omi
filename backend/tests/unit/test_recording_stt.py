import asyncio
import json
import re
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
import yaml

from models.transcript_segment import TranscriptSegment
from routers.listen import legacy_recovery, receiver as receiver_module
from routers.listen.transcripts import TranscriptProcessor
from tests.unit.test_listen_parity_runtime import (
    _FakePersistence,
    _FakeTranscripts,
    _install_runtime_fakes,
    runtime_session,
)
from tests.unit.test_live_routing_health import _leg
from tests.unit.test_stt_session_failover import _receiver_with_dead_socket
from utils.manual_speaker_assignments import LiveTranscriptMerge
from utils.stt import vad_gate
from utils.stt.speech_clock import SpeechClock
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
    tracker.audio(160000)
    tracker.score(32000, speech)
    if words:
        tracker.committed('recording', [NS(text='private words')])
    host.state.words_transcribed_since_last_record = 0
    tracker.score(128000, False)
    tracker.finish()
    tracker.finish()
    (row,) = events
    assert (row['outcome'], row['words'], row['audio_ms'], row['speech_ms']) == (
        outcome,
        words,
        10000,
        2000 if speech else 0,
    )
    assert row['recording_correlation_id'] == sha256(b'recording').hexdigest()[:16]
    assert 'private' not in json.dumps(row)
    assert not host.persistence.mock_calls


@pytest.mark.parametrize('flag,reason', [('server_batch_only', 'batch'), ('use_custom_stt', 'own_speech_engine')])
def test_unattached(events, flag, reason):
    host = session()
    setattr(host, flag, True)
    host.recording_stt.audio(512)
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
    tracker.connected('parakeet')
    tracker.audio(160000)
    tracker.score(32000, True)
    harness.now += timedelta(minutes=3)
    await controller._rotate_recording(first)
    assert controller.host.state.current_conversation_id == first and not events
    controller._persist_policy_and_arm_quiet_check = arm
    controller._rotation_retry_at = None
    harness.now += timedelta(seconds=61)
    await controller._rotate_recording(first)
    tracker.finish()
    assert [row['outcome'] for row in events] == ['uncertain', 'no_audio']
    assert [row['speech_ms'] for row in events] == [2000, None]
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
    assert len(evidence.RECORDINGS._metrics) == 6 * 4 * 8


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
    host.receiver._replay_tail_bytes = 32
    tracker.leave('first')
    host.receiver._replay_tail_bytes = 0
    tracker.leave('second')
    tracker.finish()
    assert [row['rollover_uncertain'] for row in events] == [True, True, False]


def test_terminal_provider_failure_without_connection(events):
    host = session()
    host.state.stt_terminal_failure = True
    host.recording_stt.finish()
    assert events[0]['reason'] == 'provider_error' and events[0]['provider_error']


@pytest.mark.asyncio
async def test_run_single_channel_gate_and_commit(monkeypatch, runtime_session, events):
    runtime = runtime_session
    runtime.persistence = _FakePersistence(fail_usage=False)
    _install_runtime_fakes(monkeypatch, runtime, [], [])
    monkeypatch.setattr(receiver_module, 'managed_chain_enabled', lambda host: False)
    monkeypatch.setattr(receiver_module, 'should_initialize_vad_gate', lambda **kw: True)
    monkeypatch.setattr(receiver_module, 'vad_gate_mode', lambda **kw: 'shadow')
    monkeypatch.setattr(vad_gate, '_get_ort_session', lambda: None)
    monkeypatch.setattr(vad_gate.VADStreamingGate, '_run_vad', lambda self, pcm: True)
    runtime.state.current_conversation_id = 'recording'

    async def flush(processor):
        segments = [TranscriptSegment(**{'is_user': False, **raw}) for raw in processor.inbound]
        runtime.speakers.segment_assignments = {}
        runtime.speakers.speaker_to_person = {}
        runtime.speakers.segment_identity_status = {}
        saved = LiveTranscriptMerge([s.model_dump() for s in segments], {s.id for s in segments}, [], {})
        call = runtime.persistence.call
        runtime.persistence.call = AsyncMock(return_value=saved)
        now = datetime.now(timezone.utc)
        try:
            await TranscriptProcessor(runtime)._update_live_conversation(
                NS(id='recording', transcript_segments=[]), segments, [], now, now, update_finished_at=False
            )
        finally:
            runtime.persistence.call = call

    monkeypatch.setattr(_FakeTranscripts, 'flush_translations', flush)
    await runtime.run()
    (row,) = events
    assert (row['audio_ms'], row['speech_ms'], row['words'], row['outcome']) == (30, 30, 3, 'words')
    assert row['provider'] == 'parakeet'


def test_batch_clock_counts_only_new_positive_windows(events):
    host = session()
    clock = host.receiver.speech_clock = SpeechClock(16000, opened_at=0)
    host.server_batch_only = True
    for cid, probabilities in [('a', (0.9, 0.9, 0.1)), ('b', (0.1, 0.8))]:
        host.recording_stt.audio(512 * len(probabilities))
        clock.accept_windows(probabilities, 1)
        host.recording_stt.leave(cid)
    assert [(r['speech_ms'], r['outcome']) for r in events] == [(64, 'not_attached'), (32, 'not_attached')]


@pytest.mark.parametrize('audio,speech', [(159999, 32000), (160000, 512), (160000, 31999)])
def test_short_audio_or_speech(events, audio, speech):
    tracker = session().recording_stt
    tracker.connected('parakeet')
    tracker.audio(audio)
    tracker.score(speech, True)
    tracker.finish()
    assert events[0]['outcome'] == 'short'


@pytest.mark.parametrize('queue', ['segment_buffer', 'unsaved_segments', '_v2_legacy_fallback'])
def test_clear_distinguishes_storage_loss(runtime_session, queue, events):
    runtime_session.state.current_conversation_id = 'recording'
    tracker = runtime_session.recording_stt
    tracker.connected('parakeet')
    tracker.audio(160000)
    tracker.score(32000, True)
    processor = TranscriptProcessor(runtime_session)
    if queue == 'unsaved_segments':
        processor.unsaved_segments = [{}]
    else:
        getattr(processor, queue).append({})
    processor.clear()
    tracker.finish()
    assert events[0]['outcome'] == 'words_unsaved'


def test_unsaved_words_count_for_their_own_recording(events):
    tracker = session().recording_stt
    tracker.unsaved('previous')
    assert not tracker.lost
    tracker.unsaved('recording')
    assert tracker.lost


@pytest.mark.parametrize('speech,outcome', [(0, 'uncertain'), (16000, 'uncertain'), (32000, 'speech_no_words')])
def test_lost_gate_cannot_prove_silence(events, speech, outcome):
    host = session()
    tracker = host.recording_stt
    tracker.connected('soniox')
    tracker.audio(320000)
    tracker.score(16000, False)
    tracker.score(speech, True)
    tracker.pending_since = None
    tracker.gate_lost()
    tracker.finish()
    assert events[0]['outcome'] == outcome
    assert (events[0]['speech_ms'] is None) == (outcome == 'uncertain')


@pytest.mark.parametrize('managed', [True, False])
def test_failing_gate_reports_the_loss(monkeypatch, managed):
    monkeypatch.setattr(vad_gate, '_get_ort_session', lambda: None)
    monkeypatch.setattr(vad_gate.VADStreamingGate, '_run_vad', Mock(side_effect=RuntimeError()))
    gate = vad_gate.VADStreamingGate(sample_rate=16000, channels=1, mode='shadow')
    if managed:
        leg = _leg(gate)
        tracker = attach(leg.session.receiver.host)
        assert leg.send(bytes(960))
    else:
        tracker = gate.recording_stt = session().recording_stt
        raw = Mock(is_connection_dead=False, idle_close_enabled=False)
        vad_gate.GatedSTTSocket(raw, gate=gate).send(bytes(960))
    assert tracker.unscored and not tracker.scored


def test_saved_words_win_over_unsaved(events):
    tracker = session().recording_stt
    tracker.committed('recording', [NS(text='two words')])
    tracker.unsaved()
    tracker.finish()
    assert events[0]['outcome'] == 'words'


@pytest.mark.parametrize(
    'age,words,expected', [(11, False, 'uncertain'), (12, False, 'speech_no_words'), (1, True, 'words')]
)
def test_stalled_provider_at_rollover(monkeypatch, events, age, words, expected):
    host = session()
    host.receiver.stt_socket = NS(has_untranscribed_speech=Mock(return_value=True))
    tracker = host.recording_stt
    tracker.connected('parakeet')
    tracker.audio(320000)
    if words:
        tracker.committed('recording', [NS(text='saved')])
    monkeypatch.setattr(evidence, 'monotonic', lambda: 0)
    tracker.score(32000, True)
    monkeypatch.setattr(evidence, 'monotonic', lambda: age)
    tracker.score(512, True)
    tracker.leave('recording')
    assert events[0]['outcome'] == expected
    host.receiver.stt_socket.has_untranscribed_speech.assert_not_called()


def test_broken_buffer_probe_still_emits_and_resets(events):
    host = session()
    host.receiver.live_hold = MagicMock()
    host.receiver.live_hold.paused.__bool__.side_effect = RuntimeError()
    host.recording_stt.audio(16000)
    host.recording_stt.leave('first')
    host.recording_stt.finish()
    assert [(r['audio_ms'], r['rollover_uncertain']) for r in events] == [(1000, True), (0, True)]


def test_managed_leg_scores_live_audio_only(monkeypatch):
    monkeypatch.setattr(vad_gate, '_get_ort_session', lambda: None)
    monkeypatch.setattr(vad_gate.VADStreamingGate, '_run_vad', lambda self, pcm: True)
    leg = _leg(vad_gate.VADStreamingGate(sample_rate=16000, channels=1, mode='shadow'))
    tracker = attach(leg.session.receiver.host)
    assert leg.send(bytes(960))
    leg._replaying = True
    assert leg.send(bytes(960))
    assert tracker.speech_samples == 480


@pytest.mark.asyncio
async def test_legacy_failure(monkeypatch):
    receiver = _receiver_with_dead_socket(monkeypatch, replacement=None)
    tracker = attach(receiver.host)
    receiver._rebuild_stt_socket_locked = AsyncMock(return_value=False)
    assert not await legacy_recovery.failover_stt_socket(receiver)
    assert tracker.error


@pytest.mark.asyncio
async def test_multichannel_failure(monkeypatch):
    receiver = _make_receiver(None)
    tracker = attach(receiver.host)
    receiver.host.use_custom_stt = False
    receiver.host.state.fair_use_dg_budget_exhausted = receiver.host.state.fair_use_track_dg_usage = False
    receiver.host.client_device_context = NS(platform='desktop')
    receiver.stt_sockets_multi[0] = object()
    receiver._serving_provider = lambda: 'soniox'
    receiver.live_hold = None
    monkeypatch.setattr(receiver_module, 'send_live_stt_audio', AsyncMock(return_value=False))
    await _feed(receiver, [(0, bytes(320))])
    assert tracker.error


@pytest.mark.anyio
async def test_resume_different_row_leaves_previous(monkeypatch, events):
    harness = _harness(monkeypatch)
    harness.rows['original'] = harness.row('original', text='In progress')
    resumed, _ = _connect(harness)
    tracker = attach(resumed.host)
    resumed.host.state.current_conversation_id = 'previous'
    tracker.audio(16000)
    await resumed.prepare()
    assert resumed.host.state.current_conversation_id == 'original'
    assert [r['audio_ms'] for r in events] == [1000]
