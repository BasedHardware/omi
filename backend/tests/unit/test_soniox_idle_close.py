"""Deterministic paid-transport lifecycle using real gate and Soniox loops."""

import asyncio
import json
from collections import deque
from types import SimpleNamespace

import pytest
from prometheus_client import REGISTRY

from config import soniox_idle as idle_config
from config.soniox_idle import idle_close_seconds, idle_max_closes_per_hour, idle_rearm_seconds
from utils.stt import soniox, soniox_idle, vad_gate, live_metrics, live_session, replay_delivery
from utils.stt.streaming import STTService
from utils.stt.soniox import SafeSonioxSocket
from utils.stt.soniox_idle import IdleSonioxSocket, SonioxIdleBudget
from utils.stt.vad_gate import GatedSTTSocket, VADStreamingGate
from utils.stt.live_failure import send_live_stt_audio
from utils.stt.language_policy import LiveLanguageObservations, LiveLanguageProfile, observe_live_segments


class Peer:
    def __init__(self):
        self.sent = []
        self.frames = asyncio.Queue()
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        frame = await self.frames.get()
        if frame is None:
            raise StopAsyncIteration
        return json.dumps(frame)

    async def send(self, data):
        self.sent.append(data)
        if data == '':
            self.frames.put_nowait({'finished': True})
        elif data == '{"type": "finalize"}':
            self.frames.put_nowait({'tokens': [{'text': '<fin>', 'is_final': True}]})

    async def close(self):
        self.closed = True
        self.frames.put_nowait(None)


def build(monkeypatch, seconds=2, fail=False, peer=None, budget=None):
    tick = [100.0]
    monkeypatch.setattr(soniox_idle.time, 'monotonic', lambda: tick[0])
    monkeypatch.setattr(vad_gate, '_get_ort_session', lambda: None)
    monkeypatch.setattr(VADStreamingGate, '_run_vad', lambda self, data: data[0] == 1)
    peers = [peer or Peer()]
    seen = []
    raw = SafeSonioxSocket(peers[0], seen.extend, asyncio.get_running_loop())

    async def connect(callback):
        if fail:
            raise RuntimeError('dial failed')
        peer = Peer()
        peers.append(peer)
        return SafeSonioxSocket(peer, callback, asyncio.get_running_loop())

    idle = IdleSonioxSocket(raw, connect, seen.extend, 16000, seconds, idle_budget=budget)
    gate = VADStreamingGate(sample_rate=16000, mode='active', hangover_ms=0)
    return GatedSTTSocket(idle, gate), idle, gate, peers, seen, tick


async def settle():
    # No wall sleeps or ONNX work: deterministic event-loop scheduling only.
    for _ in range(12):
        await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_idle_reopen_uses_final_word_majority_and_forgets_rotated_conversation(monkeypatch):
    monkeypatch.setenv('SONIOX_API_KEY', 'fake')
    monkeypatch.setattr(soniox, 'idle_close_seconds', lambda: 20)
    monkeypatch.setenv('SONIOX_IDLE_NO_FRAMES_SECONDS', '20')
    peers = []

    async def dial(*args, **kwargs):
        peers.append(Peer())
        return peers[-1]

    monkeypatch.setattr(soniox.websockets, 'connect', dial)
    host = SimpleNamespace(current='first', spawn=None)
    profile = LiveLanguageProfile.create('ja', multi=True, uid='u', current_conversation_id=lambda: host.current)
    host.language_observations = LiveLanguageObservations(profile)
    seen = []

    def receive(segments):
        for segment in segments:
            segment['_conversation_id'] = 'first'
        observe_live_segments(host, segments, 'soniox')
        seen.extend(segments)

    socket = await soniox.process_audio_soniox(receive, 16000, 'multi', profile=profile)
    assert isinstance(socket, IdleSonioxSocket)
    try:
        assert json.loads(peers[0].sent[0])['language_hints'] == ['ja', 'en']
        codes = ['ja', 'ja', 'ar', 'ja', 'ja', 'ja']
        peers[0].frames.put_nowait(
            {
                'tokens': [
                    dict(
                        text='こんにちは ' if code == 'ja' else 'مرحبا ',
                        language=code,
                        is_final=True,
                        start_ms=i * 100,
                        end_ms=i * 100 + 90,
                    )
                    for i, code in enumerate(codes)
                ]
            }
        )
        await settle()
        assert len(seen) == 6 and seen[2]['text'] == 'مرحبا'
        assert all('_provider_language' not in segment for segment in seen)
        assert host.language_observations.out_codes == {'ar': 1}
        now = soniox_idle.time.monotonic()
        for owner, expected in [('first', ['ja']), ('second', ['ja', 'en'])]:
            host.current = owner
            now += 120
            assert socket.check_no_frames(now) is None
            assert socket.send(b'\x01\x00')
            assert await socket.complete_send()
            config = json.loads(peers[-1].sent[0])
            assert config['language_hints'] == expected
            assert config['enable_language_identification'] and not config.get('language_hints_strict')
        votes = profile.conversation
        assert votes and (votes.majority_opens, votes.isolated_switches, votes.labelled_triples) == (1, 1, 4)
    finally:
        await socket.drain_and_close()


@pytest.mark.parametrize('value', ['0', 'off'])
@pytest.mark.parametrize('warm', [False, True])
def test_off_returns_original_adapter_and_no_idle_series(monkeypatch, value, warm):
    monkeypatch.setenv('SONIOX_API_KEY', 'fake')
    monkeypatch.setenv('SONIOX_IDLE_CLOSE_SECONDS', value)
    if warm:
        live_metrics.soniox_idle_metrics()

    # Prior enabled tests may have registered idle collectors already. Compare
    # their actual registry values without replacing the registry. Provider
    # constructors can also emit unrelated allowance/executor telemetry; its
    # lazy series are outside this idle-off contract (and a whole-registry
    # assertion can spend minutes formatting thousands of unrelated samples).
    def snapshot():
        return {
            (sample.name, tuple(sorted(sample.labels.items()))): sample.value
            for family in REGISTRY.collect()
            for sample in family.samples
            if sample.name.startswith('omi_soniox_idle')
        }

    before = snapshot()
    monkeypatch.setattr(live_metrics, 'Counter', lambda *a, **kw: pytest.fail('off registered metric'))
    monkeypatch.setattr(live_metrics, 'Histogram', lambda *a, **kw: pytest.fail('off registered histogram'))
    monkeypatch.setattr(soniox_idle, 'soniox_idle_metrics', lambda: pytest.fail('off requested idle metrics'))
    peers = []

    async def dial(*args, **kwargs):
        peer = Peer()
        peers.append(peer)
        return peer

    monkeypatch.setattr(soniox.websockets, 'connect', dial)

    async def run():
        socket = await soniox.process_audio_soniox(lambda _: None, 16000, 'en')
        assert type(socket) is SafeSonioxSocket
        socket.send(b'\x01\x00')
        socket.finalize()
        await socket.drain_and_close()
        assert peers[0].sent[1:] == [b'\x01\x00', '{"type": "finalize"}', '']

    asyncio.run(run())
    after = snapshot()
    assert after == before


@pytest.mark.parametrize('recovery', ['false', 'true'])
def test_silence_close_onset_exact_and_timestamp_continuity(monkeypatch, recovery):
    monkeypatch.setenv('STT_FAILOVER_RECOVERY_ENABLED', recovery)

    async def run():
        socket, idle, gate, peers, seen, tick = build(monkeypatch)
        speech = b'\x01\x00' * 1600
        silence = b'\x00\x00' * 1600
        assert socket.send(speech, wall_time=100, start_sample=0)
        idle._transport._handle_tokens([{'text': 'first ', 'is_final': True, 'start_ms': 0, 'end_ms': 100}])
        socket.send(silence, wall_time=100.1, start_sample=1600)
        tick[0] += 3
        socket.send(silence, wall_time=103.1, start_sample=49600)
        await idle._close_task
        assert peers[0].closed
        assert not socket.is_connection_dead
        assert socket.death_reason is None
        assert socket.typed_death_reason is None
        assert peers[0].sent[-2:] == ['{"type": "finalize"}', '']
        # The gate already holds the last silence PCM. Onset includes it once,
        # before the new speech frame, without decoder/resampler edits.
        pre_roll = b''.join(data for data, _ in gate._pre_roll)
        tick[0] += 20
        assert socket.send(speech, wall_time=123.1, start_sample=369600)
        assert len(peers) == 1
        assert await socket.complete_send()
        await settle()
        assert [x for x in peers[1].sent if isinstance(x, bytes)] == [pre_roll + speech]
        idle._transport._handle_tokens([{'text': 'next ', 'is_final': True, 'start_ms': 0, 'end_ms': 100}])
        gate.remap_segments(seen)
        assert seen[1]['start'] >= seen[0]['end']
        assert seen[1]['start'] > 20
        await idle.drain_and_close()
        assert not socket.is_connection_dead

    asyncio.run(run())


def test_failed_reopen_uses_normal_send_failover_boundary(monkeypatch):
    async def run():
        socket, idle, _, peers, _, tick = build(monkeypatch, fail=True)
        silence = b'\x00\x00' * 1600
        socket.send(silence, wall_time=100)
        tick[0] += 3
        socket.send(silence, wall_time=103)
        await idle._close_task
        fallback = []

        async def failover():
            fallback.append(True)
            return True

        state = SimpleNamespace(active=True, stt_terminal_failure=False)
        sent = await send_live_stt_audio(
            None,
            state,
            stt_socket=socket,
            audio=b'\x01\x00' * 1600,
            provider='soniox',
            platform='desktop',
            attempt_failover=failover,
        )
        assert not sent
        assert fallback == [True]
        assert idle.is_connection_dead
        assert not state.stt_terminal_failure
        assert len(peers) == 1
        await idle.drain_and_close()

    asyncio.run(run())


def test_end_while_idle_closed_never_reopens(monkeypatch):
    async def run():
        socket, idle, _, peers, _, tick = build(monkeypatch)
        socket.send(b'\x00\x00' * 1600, wall_time=100)
        tick[0] += 3
        socket.send(b'\x00\x00' * 1600, wall_time=103)
        await idle._close_task
        socket.finalize()
        socket.finish()
        await idle.drain_and_close()
        assert len(peers) == 1
        assert peers[0].closed
        assert not idle.is_connection_dead

    asyncio.run(run())


@pytest.mark.parametrize('value', ['0', '-1', 'inf', 'off', 'OFF', 'false'])
def test_off_values_are_inert(monkeypatch, value):
    monkeypatch.setenv('SONIOX_IDLE_CLOSE_SECONDS', value)
    assert idle_close_seconds() == 0


@pytest.mark.parametrize('value', [None, '', ' ', 'nan', 'invalid'])
def test_unset_or_unreadable_threshold_keeps_the_default_on(monkeypatch, value):
    # Kill switch semantics: only an explicit off value disables the close.
    if value is None:
        monkeypatch.delenv('SONIOX_IDLE_CLOSE_SECONDS', raising=False)
    else:
        monkeypatch.setenv('SONIOX_IDLE_CLOSE_SECONDS', value)
    assert idle_close_seconds() == idle_config.DEFAULT_IDLE_CLOSE_SECONDS == 45


def test_threshold_floor_logs_once_and_reads_current_env(monkeypatch, caplog):
    idle_config._warn_threshold_floor.cache_clear()
    try:
        for value in ['0.001', '1', '19.99', '1']:
            monkeypatch.setenv('SONIOX_IDLE_CLOSE_SECONDS', value)
            assert idle_close_seconds() == 20
        assert len([record for record in caplog.records if 'below safety floor' in record.message]) == 1
        for value in ['20', '45', '90']:
            monkeypatch.setenv('SONIOX_IDLE_CLOSE_SECONDS', value)
            assert idle_close_seconds() == float(value)
    finally:
        idle_config._warn_threshold_floor.cache_clear()


@pytest.mark.parametrize(
    'value,expected',
    [(None, 60), ('1', 5), ('0', 5), ('-1', 5), ('7', 7), ('120', 120), ('nan', 60), ('inf', 60), ('bad', 60)],
)
def test_rearm_config_has_a_safe_floor(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv('SONIOX_IDLE_REARM_SECONDS', raising=False)
        assert idle_rearm_seconds() == expected
        return
    monkeypatch.setenv('SONIOX_IDLE_REARM_SECONDS', value)
    assert idle_rearm_seconds() == expected


@pytest.mark.parametrize(
    'value,expected',
    [(None, 12), ('3', 3), ('240', 240), ('0', 12), ('-1', 12), ('1.5', 12), ('nan', 12), ('bad', 12)],
)
def test_hourly_close_cap_config(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv('SONIOX_IDLE_MAX_CLOSES_PER_HOUR', raising=False)
    else:
        monkeypatch.setenv('SONIOX_IDLE_MAX_CLOSES_PER_HOUR', value)
    assert idle_max_closes_per_hour() == expected


@pytest.mark.parametrize('recovery', ['false', 'true'])
@pytest.mark.parametrize('cap', [None, 3])
def test_threshold_flapping_bounds_paid_dials(monkeypatch, recovery, cap):
    monkeypatch.setenv('STT_FAILOVER_RECOVERY_ENABLED', recovery)
    monkeypatch.setenv('SONIOX_IDLE_CLOSE_SECONDS', '20')
    monkeypatch.delenv('SONIOX_IDLE_REARM_SECONDS', raising=False)
    if cap is None:
        monkeypatch.delenv('SONIOX_IDLE_MAX_CLOSES_PER_HOUR', raising=False)
    else:
        monkeypatch.setenv('SONIOX_IDLE_MAX_CLOSES_PER_HOUR', str(cap))
    limit = cap or 12
    rearm = idle_rearm_seconds()
    assert rearm == 60

    async def run():
        socket, idle, _, peers, _, tick = build(monkeypatch, seconds=idle_close_seconds())
        silence = b'\x00\x00' * 1600
        onset = b'\x01\x00' * 1600
        closed_at = []
        reopened_at = []

        def send(data):
            assert socket.send(data, wall_time=tick[0], start_sample=round((tick[0] - 100) * 16000))

        # More opportunities than the cap inside one rolling hour, with onset
        # immediately after each threshold. Uncapped code dials every iteration.
        for _ in range(limit + 30):
            send(silence)
            tick[0] += 20
            send(silence)
            if idle._idle_since is not None:
                closed_at.append(tick[0])
                await idle._close_task
            tick[0] += 0.01
            send(onset)
            previous = len(peers)
            assert await socket.complete_send()
            if len(peers) > previous:
                reopened_at.append(tick[0])
                await settle()
                assert b''.join(data for data in peers[-1].sent if isinstance(data, bytes)).endswith(onset)
            socket.commit_send()

        assert len(peers) == limit + 1  # initial dial plus capped idle reopens
        assert len(closed_at) == len(reopened_at) == limit
        assert all(close - reopen >= rearm for close, reopen in zip(closed_at[1:], reopened_at))
        assert not peers[-1].closed
        assert not socket.is_connection_dead
        await idle.drain_and_close()

    asyncio.run(run())


def test_cooldown_and_rolling_hour_expire_at_exact_boundaries(monkeypatch):
    monkeypatch.setenv('SONIOX_IDLE_CLOSE_REFUSED_ENABLED', 'false')
    monkeypatch.setenv('SONIOX_IDLE_REARM_SECONDS', '120')
    monkeypatch.setenv('SONIOX_IDLE_MAX_CLOSES_PER_HOUR', '2')

    async def run():
        socket, idle, _, peers, _, tick = build(monkeypatch, seconds=20)
        silence = SimpleNamespace(is_speech=False, audio_to_send=b'')
        idle.observe_vad(silence, 'active')
        tick[0] += 20
        idle.observe_vad(silence, 'active')
        first_close = tick[0]
        await idle._close_task
        assert socket.send(b'\x01\x00' * 1600, wall_time=tick[0])
        assert await socket.complete_send()
        idle.observe_vad(silence, 'active')
        tick[0] += 119.999
        idle.observe_vad(silence, 'active')
        assert idle._idle_since is None
        tick[0] = first_close + 120
        idle.observe_vad(silence, 'active')
        assert idle._idle_since == tick[0]
        await idle._close_task
        assert socket.send(b'\x01\x00' * 1600, wall_time=tick[0])
        assert await socket.complete_send()
        idle.observe_vad(silence, 'active')
        tick[0] = first_close + 3599.999
        idle.observe_vad(silence, 'active')
        assert idle._idle_since is None
        tick[0] = first_close + 3600
        idle.observe_vad(silence, 'active')
        assert idle._idle_since == tick[0]
        assert len(idle._idle_budget.close_times) == 2
        await idle._close_task
        assert len(peers) == 3
        await idle.drain_and_close()

    asyncio.run(run())


def test_session_budget_survives_socket_replacement(monkeypatch):
    monkeypatch.setenv('SONIOX_API_KEY', 'fake')
    monkeypatch.setenv('SONIOX_IDLE_CLOSE_SECONDS', '20')
    monkeypatch.setenv('SONIOX_IDLE_REARM_SECONDS', '120')
    monkeypatch.setenv('SONIOX_IDLE_MAX_CLOSES_PER_HOUR', '1')
    tick = [100.0]
    monkeypatch.setattr(soniox_idle.time, 'monotonic', lambda: tick[0])

    async def dial(*args, **kwargs):
        return Peer()

    monkeypatch.setattr(soniox.websockets, 'connect', dial)

    async def run():
        budget = SonioxIdleBudget()
        first = await soniox.process_audio_soniox(lambda _: None, 16000, 'en', idle_budget=budget)
        silence = SimpleNamespace(is_speech=False, audio_to_send=b'')
        first.observe_vad(silence, 'active')
        tick[0] += 20
        first.observe_vad(silence, 'active')
        await first._close_task
        assert first.send(b'\x01\x00' * 1600)
        assert await first.complete_send()
        await first.drain_and_close()
        # Both legacy and managed connectors pass the receiver's same budget
        # through this serving constructor when replacing a provider leg.
        replacement = await soniox.process_audio_soniox(lambda _: None, 16000, 'en', idle_budget=budget)
        assert replacement._idle_budget is first._idle_budget
        replacement.observe_vad(silence, 'active')
        tick[0] += 120
        replacement.observe_vad(silence, 'active')
        assert replacement._close_task is None  # cooldown elapsed, hourly cap persists
        tick[0] = 3720
        replacement.observe_vad(silence, 'active')
        await replacement._close_task
        await replacement.drain_and_close()

    asyncio.run(run())


def test_shutdown_during_dial_cancels_and_reaps_owned_task(monkeypatch):
    async def run():
        socket, idle, _, peers, _, tick = build(monkeypatch)
        socket.send(b'\x00\x00' * 1600, wall_time=100)
        tick[0] += 3
        socket.send(b'\x00\x00' * 1600, wall_time=103)
        await idle._close_task
        entered = asyncio.Event()
        cancelled = asyncio.Event()

        async def connect(callback):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        idle._connect = connect
        assert socket.send(b'\x01\x00' * 1600, wall_time=104)
        completion = asyncio.create_task(socket.complete_send())
        await entered.wait()
        await idle.drain_and_close()
        await asyncio.gather(completion, return_exceptions=True)
        assert cancelled.is_set()
        assert len(peers) == 1
        assert idle._reopen_task.done()
        assert not [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]

    asyncio.run(run())


def test_failed_dial_preserves_preroll_through_actual_buffer_retry(monkeypatch):
    async def run():
        socket, idle, gate, _, _, tick = build(monkeypatch, fail=True)
        silence = b'\x00\x00' * 1600
        socket.send(silence, wall_time=100, start_sample=0)
        tick[0] += 3
        socket.send(silence, wall_time=103, start_sample=48000)
        await idle._close_task
        prefix = b''.join(data for data, _ in gate._pre_roll)
        delivered = []
        replacement = SimpleNamespace(
            is_connection_dead=False,
            send_admitted_audio=lambda data, spans: delivered.append((data, spans)) or True,
        )

        class Receiver:
            stt_socket = socket

            async def failover(self):
                self.stt_socket = replacement
                return True

        owner = Receiver()
        state = SimpleNamespace(active=True, stt_terminal_failure=False)
        onset = b'\x01\x00' * 1600
        assert not await send_live_stt_audio(
            None,
            state,
            stt_socket=owner.stt_socket,
            audio=onset,
            start_sample=49600,
            provider='soniox',
            platform='desktop',
            attempt_failover=owner.failover,
        )
        assert await send_live_stt_audio(
            None,
            state,
            stt_socket=owner.stt_socket,
            audio=onset,
            start_sample=49600,
            provider='soniox',
            platform='desktop',
            attempt_failover=owner.failover,
        )
        assert delivered[0][0] == prefix + onset
        assert len(delivered) == 1
        assert owner._idle_onset_retry is None
        await idle.drain_and_close()

    asyncio.run(run())


@pytest.mark.parametrize('recovery', ['false', 'true'])
def test_managed_idle_close_does_not_claim_health_or_breaker(monkeypatch, recovery):
    monkeypatch.setenv('STT_FAILOVER_RECOVERY_ENABLED', recovery)
    monkeypatch.setenv('STT_ROUTING_MODE', 'off')

    async def run():
        socket, idle, gate, _, _, tick = build(monkeypatch)
        host = SimpleNamespace(
            language='en', request=SimpleNamespace(uid='idle-unit'), state=SimpleNamespace(active=True)
        )
        owner = SimpleNamespace(host=host, recovery=None, _telemetry_platform=lambda: 'desktop')
        session = live_session.LiveChainSession(owner)
        leg = live_session.LiveLegSocket(idle, gate, session, STTService.soniox, 16000, False, False)
        for method in ('record', 'quarantine', 'quarantine_target'):
            monkeypatch.setattr(live_session.health, method, lambda *a, **kw: pytest.fail('idle health side effect'))
        leg.send(b'\x00\x00' * 1600, start_sample=0)
        tick[0] += 3
        leg.send(b'\x00\x00' * 1600, start_sample=48000)
        await idle._close_task
        assert not leg.is_connection_dead
        assert not leg.leg_outcome.claimed
        assert not leg.leg_outcome.death_observed
        assert not leg._target_death_recorded
        assert not leg._open_gauge_released
        await leg.drain_and_close()
        assert not leg.leg_outcome.claimed

    asyncio.run(run())


def test_replay_tail_pump_completes_idle_reopen(monkeypatch):
    async def run():
        socket, idle, _, peers, _, tick = build(monkeypatch)
        socket.send(b'\x00\x00' * 1600, wall_time=100)
        tick[0] += 3
        socket.send(b'\x00\x00' * 1600, wall_time=103)
        await idle._close_task
        host = SimpleNamespace(
            spawn=lambda coro, **kw: asyncio.create_task(coro),
            state=SimpleNamespace(active=True, stt_terminal_failure=False),
        )
        tail = replay_delivery.ReplayTailSocket(
            socket, replay_delivery.ReplayPacer(16000, 'soniox', socket), deque(), host, source='soniox'
        )
        onset = b'\x01\x00' * 1600
        assert tail.send(onset, start_sample=48000)
        tail.start_tail()
        await tail._task
        await settle()
        assert len(peers) == 2
        assert b''.join(x for x in peers[1].sent if isinstance(x, bytes)).endswith(onset)
        assert not tail.is_connection_dead
        await idle.drain_and_close()

    asyncio.run(run())


@pytest.mark.parametrize(
    'code,error,expected',
    [
        (402, 'organization_balance_exhausted', 'provider_budget_exhausted'),
        (401, 'unauthorized', 'provider_auth_rejected'),
    ],
)
def test_planned_close_preserves_real_provider_rejection(monkeypatch, code, error, expected):
    monkeypatch.setenv('STT_CONNECT_ORDER_FROM_CONFIG', 'true')

    async def run():
        socket, idle, _, peers, _, tick = build(monkeypatch)
        peers[0].frames.put_nowait({'error_code': code, 'error_type': error})
        idle._transport._planned_close = True
        idle._idle_since = tick[0]
        await settle()
        assert socket.is_connection_dead
        assert socket.typed_death_reason == expected
        await idle.drain_and_close()
        await idle._transport.drain_and_close()

    asyncio.run(run())


def test_planned_no_audio_teardown_emits_no_failure_metric(monkeypatch):
    async def run():
        socket, idle, _, peers, _, _ = build(monkeypatch)
        raw = idle._transport
        raw._planned_close = True
        raw.finish()
        monkeypatch.setattr(soniox, 'record_stt_stream_close', lambda **kw: pytest.fail('planned close evidence'))
        peers[0].frames.put_nowait({'error_code': 400, 'error_message': 'No audio received'})
        await settle()
        assert not socket.is_connection_dead
        await raw.drain_and_close()

    asyncio.run(run())


def test_immediately_dead_reopen_retains_onset_for_failover(monkeypatch):
    async def run():
        socket, idle, gate, _, _, tick = build(monkeypatch)
        socket.send(b'\x00\x00' * 1600, wall_time=100, start_sample=0)
        tick[0] += 3
        socket.send(b'\x00\x00' * 1600, wall_time=103, start_sample=48000)
        await idle._close_task
        prefix = b''.join(data for data, _ in gate._pre_roll)
        complete = socket.complete_send

        async def complete_then_die():
            assert await complete()
            idle._transport._mark_dead('ws recv error: reset', typed_reason='connection_lost')
            idle._transport._done_event.set()
            idle._transport._send_task.cancel()
            return True

        socket.complete_send = complete_then_die

        class Receiver:
            async def failover(self):
                return True

        owner = Receiver()
        onset = b'\x01\x00' * 1600
        state = SimpleNamespace(active=True, stt_terminal_failure=False)
        assert not await send_live_stt_audio(
            None,
            state,
            stt_socket=socket,
            audio=onset,
            start_sample=49600,
            provider='soniox',
            platform='desktop',
            attempt_failover=owner.failover,
        )
        assert owner._idle_onset_retry[0] == prefix + onset
        await idle.drain_and_close()

    asyncio.run(run())


def test_admitted_onset_stays_behind_existing_replay_tail(monkeypatch):
    async def run():
        delivered = []
        connection = SimpleNamespace(
            is_connection_dead=False,
            send=lambda data, **kw: delivered.append(('prior', data, kw)) or True,
            send_admitted_audio=lambda data, spans: delivered.append(('onset', data, spans)) or True,
        )
        host = SimpleNamespace(
            spawn=lambda coro, **kw: asyncio.create_task(coro),
            state=SimpleNamespace(active=True, stt_terminal_failure=False),
        )
        pacer = replay_delivery.ReplayPacer(16000, 'soniox', connection)
        # Pacing is tested elsewhere: keep this queue-order regression CPU-only.
        monkeypatch.setattr(replay_delivery, '_next_audio_slot', lambda *a: 0)
        tail = replay_delivery.ReplayTailSocket(
            connection, pacer, deque([replay_delivery.TailPacket(0, b'old!', replay_delivery.clock())]), host
        )
        assert tail.send_admitted_audio(b'nextword', ((20, 2), (40, 2)))
        assert delivered == []
        tail.start_tail()
        await tail._task
        assert [(kind, data) for kind, data, _ in delivered] == [
            ('prior', b'old!'),
            ('onset', b'next'),
            ('onset', b'word'),
        ]
        assert [item[2] for item in delivered[1:]] == [((20, 2),), ((40, 2),)]

    asyncio.run(run())


def test_replayed_preroll_is_not_delivered_twice(monkeypatch):
    from utils.audio_timeline import CaptureTimeline, ProviderEpochTranslator

    tracker = ProviderEpochTranslator(CaptureTimeline(16000), 16000)
    tracker.note_accepted(20, 2)
    data, spans = soniox_idle.unaccepted_onset(b'pre!word', ((20, 2), (40, 2)), tracker)
    assert data == b'word'
    assert spans == ((40, 2),)


def test_capture_and_wall_continuity_with_socket_reset(monkeypatch):
    from utils.audio_timeline import CaptureTimeline, ProviderEpochTranslator

    async def run():
        socket, idle, gate, _, seen, tick = build(monkeypatch)
        timeline = CaptureTimeline(16000)
        tracker = ProviderEpochTranslator(timeline, 16000)
        tracker.provider_label = 'soniox'
        socket._send_tracker = tracker
        idle._callback = lambda segments: seen.extend(tracker.translate(segments))
        speech = b'\x01\x00' * 1600
        silence = b'\x00\x00' * 1600
        for i in range(42):
            data = speech if i in (0, 41) else silence
            start, _, _ = timeline.accept(data, 100 + (i + 1) / 10, 100 + (i + 1) / 10)
            tick[0] = 100 + i / 10
            assert socket.send(data, wall_time=tick[0], start_sample=start)
            if i == 0:
                idle._transport._handle_tokens([{'text': 'first ', 'is_final': True, 'start_ms': 0, 'end_ms': 100}])
            if idle._close_task is not None:
                await idle._close_task
        assert await socket.complete_send()
        idle._transport._handle_tokens([{'text': 'next ', 'is_final': True, 'start_ms': 100, 'end_ms': 200}])
        assert len(seen) == 2
        assert seen[1]['start'] >= seen[0]['end']
        assert seen[1]['start'] > 3
        assert seen[1]['_capture_start_sample'] >= 39 * 1600
        assert seen[1]['_capture_end_sample'] <= 42 * 1600
        await idle.drain_and_close()

    asyncio.run(run())


@pytest.mark.parametrize('mode', ['shadow', 'on'])
def test_routed_idle_close_keeps_cost_evidence_and_circuits_unchanged(monkeypatch, mode):
    from config.live_stt_registry import Target

    monkeypatch.setenv('STT_ROUTING_MODE', mode)
    monkeypatch.setenv('STT_ROUTING_ON_PERCENT', '100')

    async def run():
        _, idle, gate, _, _, tick = build(monkeypatch)
        host = SimpleNamespace(
            language='en', request=SimpleNamespace(uid='idle-unit'), state=SimpleNamespace(active=True)
        )
        owner = SimpleNamespace(host=host, recovery=None, _telemetry_platform=lambda: 'desktop')
        session = live_session.LiveChainSession(owner)
        target = Target('soniox-idle-test', 'soniox', 0.12)
        token = live_session.connecting_target.set(target)
        try:
            leg = live_session.LiveLegSocket(idle, gate, session, STTService.soniox, 16000, False, False)
        finally:
            live_session.connecting_target.reset(token)
        for method in ('record', 'record_session', 'quarantine', 'quarantine_target'):
            monkeypatch.setattr(live_session.health, method, lambda *a, **kw: pytest.fail('idle router evidence'))
        monkeypatch.setattr(live_session, 'target_circuit', lambda *a: pytest.fail('idle circuit lookup'))
        leg.send(b'\x00\x00' * 1600, start_sample=0)
        tick[0] += 3
        leg.send(b'\x00\x00' * 1600, start_sample=48000)
        await idle._close_task
        assert not leg.is_connection_dead
        assert not leg.leg_outcome.claimed
        assert not leg._target_death_recorded
        assert leg._routing_target_entry == target
        await leg.drain_and_close()

    asyncio.run(run())


@pytest.mark.parametrize(
    'error,reason',
    [
        (TimeoutError('dial'), 'timeout'),
        (RuntimeError('dial'), 'provider_5xx'),
        (soniox.SonioxRateLimitError('dial'), 'provider_429'),
    ],
)
def test_failed_reopen_has_normal_connect_reason(monkeypatch, error, reason):
    async def run():
        socket, idle, _, _, _, tick = build(monkeypatch)
        socket.send(b'\x00\x00' * 1600, wall_time=100)
        tick[0] += 3
        socket.send(b'\x00\x00' * 1600, wall_time=103)
        await idle._close_task

        async def connect(callback):
            raise error

        idle._connect = connect
        assert socket.send(b'\x01\x00' * 1600, wall_time=104)
        assert not await socket.complete_send()
        assert idle.typed_death_reason == reason
        assert idle.idle_reopen_failed
        await idle.drain_and_close()

    asyncio.run(run())


def test_tail_rejects_onset_without_capture_spans():
    async def run():
        connection = SimpleNamespace(is_connection_dead=False)
        host = SimpleNamespace(state=SimpleNamespace(active=True, stt_terminal_failure=False))
        tail = replay_delivery.ReplayTailSocket(
            connection, replay_delivery.ReplayPacer(16000, 'soniox', connection), deque(), host
        )
        assert not tail.send_admitted_audio(b'onset!', ())
        assert tail._tail_bytes == 0
        assert not tail.tail

    asyncio.run(run())


# --- Aggressive idle close (2026-10-19): defaults, no-frames close, cap, re-arm, resume, meter ---


def test_code_defaults_are_on_and_aggressive(monkeypatch):
    for name in (
        'SONIOX_IDLE_CLOSE_SECONDS',
        'SONIOX_IDLE_NO_FRAMES_SECONDS',
        'SONIOX_IDLE_REARM_SECONDS',
        'SONIOX_IDLE_MAX_CLOSES_PER_HOUR',
    ):
        monkeypatch.delenv(name, raising=False)
    # VAD policy stays at the prod values; only the no-frames trigger is new.
    assert idle_close_seconds() == 45
    assert idle_config.idle_no_frames_seconds() == 10
    assert idle_rearm_seconds() == 60
    assert idle_max_closes_per_hour() == 12


def test_hangover_mirror_matches_the_gate():
    assert idle_config.VAD_HANGOVER_SECONDS * 1000 == vad_gate.VAD_GATE_HANGOVER_MS


@pytest.mark.parametrize(
    'value,expected',
    [(None, 10), ('', 10), ('bad', 10), ('20', 20), ('0', 0), ('off', 0), ('-5', 0), ('3', 10), ('60', 60)],
)
def test_no_frames_config(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv('SONIOX_IDLE_NO_FRAMES_SECONDS', raising=False)
    else:
        monkeypatch.setenv('SONIOX_IDLE_NO_FRAMES_SECONDS', value)
    assert idle_config.idle_no_frames_seconds() == expected


def test_default_on_wraps_the_serving_adapter(monkeypatch):
    monkeypatch.setenv('SONIOX_API_KEY', 'fake')
    monkeypatch.delenv('SONIOX_IDLE_CLOSE_SECONDS', raising=False)

    async def dial(*args, **kwargs):
        return Peer()

    monkeypatch.setattr(soniox.websockets, 'connect', dial)

    async def run():
        socket = await soniox.process_audio_soniox(lambda _: None, 16000, 'en')
        assert type(socket) is IdleSonioxSocket
        assert socket._seconds == 45
        assert socket._watchdog is not None and not socket._watchdog.done()
        await socket.drain_and_close()
        assert socket._watchdog.done()

    asyncio.run(run())


def _bytes(peer):
    return b''.join(data for data in peer.sent if isinstance(data, bytes))


@pytest.mark.parametrize('interval', [10, 20])
def test_no_frames_close_then_resume_delivers_every_byte_once(monkeypatch, interval):
    """Client stops sending mid-session: close on wall time, reopen on the next frame."""
    if interval == 10:
        monkeypatch.delenv('SONIOX_IDLE_NO_FRAMES_SECONDS', raising=False)
    else:
        monkeypatch.setenv('SONIOX_IDLE_NO_FRAMES_SECONDS', '20')

    async def run():
        socket, idle, gate, peers, seen, tick = build(monkeypatch, seconds=20)
        speech = b'\x01\x00' * 1600
        assert socket.send(speech, wall_time=100, start_sample=0)
        await settle()
        idle._transport._handle_tokens([{'text': 'before ', 'is_final': True, 'start_ms': 0, 'end_ms': 100}])
        # Frames stop. VAD sees nothing, so only the wall-clock watchdog can act.
        # The last frame was speech, so the VAD hangover elapses first.
        before = REGISTRY.get_sample_value('omi_soniox_idle_closes_by_trigger_total', {'trigger': 'no_frames'}) or 0
        tick[0] += interval
        assert idle.check_no_frames() == pytest.approx(4)
        tick[0] += 3.999
        assert idle.check_no_frames() == pytest.approx(0.001)
        assert idle._close_task is None
        tick[0] += 0.001
        assert idle.check_no_frames() is None
        assert idle._idle_since == tick[0]
        await idle._close_task
        after = REGISTRY.get_sample_value('omi_soniox_idle_closes_by_trigger_total', {'trigger': 'no_frames'})
        assert after == before + 1
        assert peers[0].closed
        assert peers[0].sent[-2:] == ['{"type": "finalize"}', '']
        assert not socket.is_connection_dead and socket.death_reason is None
        assert idle.check_no_frames() is None  # already closed: nothing left to guard
        # The client comes back speaking. VAD hands over pre-roll + onset once.
        pre_roll = b''.join(data for data, _ in gate._pre_roll)
        tick[0] += 300
        assert socket.send(speech, wall_time=tick[0], start_sample=1600)
        assert len(peers) == 1
        assert await socket.complete_send()
        socket.commit_send()
        await settle()
        assert len(peers) == 2
        assert _bytes(peers[0]) == speech
        assert _bytes(peers[1]) == pre_roll + speech
        idle._transport._handle_tokens([{'text': 'after ', 'is_final': True, 'start_ms': 0, 'end_ms': 100}])
        gate.remap_segments(seen)
        assert [segment['text'] for segment in seen] == ['before', 'after']
        assert seen[1]['start'] >= seen[0]['end']
        # The reopened socket is guarded again.
        assert idle._watchdog is not None and not idle._watchdog.done()
        await idle.drain_and_close()
        assert not socket.is_connection_dead

    asyncio.run(run())


def test_no_frames_watchdog_runs_without_any_caller(monkeypatch):
    monkeypatch.setenv('SONIOX_IDLE_NO_FRAMES_SECONDS', '20')
    sleeps = []

    async def run():
        tick_ref = []

        async def fake_sleep(delay):
            sleeps.append(delay)
            tick_ref[0][0] += delay
            await asyncio.sleep(0)

        monkeypatch.setattr(soniox_idle, '_sleep', fake_sleep)
        # The watchdog's first wake reads the clock that build() installs.
        socket, idle, _, peers, _, tick = build(monkeypatch, seconds=20)
        tick_ref.append(tick)
        await settle()
        assert idle._close_task is not None
        await idle._close_task
        assert peers[0].closed
        assert idle._watchdog.done()
        assert sleeps == [20]
        assert not socket.is_connection_dead
        await idle.drain_and_close()

    asyncio.run(run())


def test_frames_without_speech_do_not_trigger_the_no_frames_close(monkeypatch):
    """Silent frames are VAD's job; the wall-clock close only covers absent frames."""
    monkeypatch.setenv('SONIOX_IDLE_CLOSE_SECONDS', '45')
    monkeypatch.delenv('SONIOX_IDLE_NO_FRAMES_SECONDS', raising=False)

    async def run():
        socket, idle, _, _, _, tick = build(monkeypatch, seconds=45)
        silence = b'\x00\x00' * 1600
        idle._last_speech_at = tick[0] - 100  # heard speech long ago: the 45 s VAD wait applies
        for _ in range(40):
            tick[0] += 1
            socket.send(silence, wall_time=tick[0])
            assert idle.check_no_frames() == pytest.approx(10)
        assert idle._close_task is None
        await idle.drain_and_close()

    asyncio.run(run())


def test_no_frames_disabled_leaves_vad_close_and_no_watchdog(monkeypatch):
    monkeypatch.setenv('SONIOX_IDLE_NO_FRAMES_SECONDS', '0')

    async def run():
        socket, idle, _, _, _, tick = build(monkeypatch)
        assert idle._watchdog is None
        tick[0] += 10_000
        assert idle.check_no_frames() is None
        assert idle._close_task is None
        socket.send(b'\x00\x00' * 1600, wall_time=tick[0])
        tick[0] += 3
        socket.send(b'\x00\x00' * 1600, wall_time=tick[0])
        await idle._close_task  # the VAD trigger still works
        await idle.drain_and_close()

    asyncio.run(run())


def test_no_frames_close_shares_the_hourly_cap_and_rearm(monkeypatch):
    monkeypatch.setenv('SONIOX_IDLE_CLOSE_REFUSED_ENABLED', 'false')
    monkeypatch.setenv('SONIOX_IDLE_MAX_CLOSES_PER_HOUR', '1')
    monkeypatch.setenv('SONIOX_IDLE_REARM_SECONDS', '30')
    monkeypatch.setenv('SONIOX_IDLE_NO_FRAMES_SECONDS', '20')

    async def run():
        socket, idle, _, peers, _, tick = build(monkeypatch, seconds=20)
        silence = SimpleNamespace(is_speech=False, audio_to_send=b'')
        idle.observe_vad(silence, 'active')
        first_close = tick[0] + 20
        tick[0] = first_close
        idle.observe_vad(silence, 'active')
        await idle._close_task  # spends the only hourly slot
        assert socket.send(b'\x01\x00' * 1600, wall_time=tick[0])
        assert await socket.complete_send()
        reopened = tick[0]
        idle._close_task = None
        # Frames stop well past the no-frames interval, but the slot is spent:
        # the watchdog waits for the rolling hour instead of churning a scope.
        idle._last_frame_at = reopened
        idle._last_speech_at = reopened - 10  # hangover already settled
        tick[0] = reopened + 20
        assert idle.check_no_frames() == pytest.approx(first_close + 3600 - tick[0])  # cap binds
        # With the slot free again, only the re-arm floor can hold a close.
        idle._idle_budget.close_times.clear()
        assert idle.check_no_frames() == pytest.approx(10)
        idle._idle_budget.close_times.append(first_close)
        assert idle._close_task is None
        tick[0] = first_close + 3600
        assert idle.check_no_frames() is None
        await idle._close_task
        assert len(idle._idle_budget.close_times) == 1
        assert len(peers) == 2 and peers[1].closed
        await idle.drain_and_close()

    asyncio.run(run())


def test_no_frames_close_waits_out_the_hangover_after_speech(monkeypatch):
    monkeypatch.setenv('SONIOX_IDLE_NO_FRAMES_SECONDS', '20')

    async def run():
        _, idle, _, _, _, tick = build(monkeypatch, seconds=45)
        # The gate is mid-hangover (audio still flowing) when the client stalls.
        idle.observe_vad(SimpleNamespace(is_speech=False, audio_to_send=b'\x00\x00' * 160), 'active')
        tick[0] += 20
        assert idle.check_no_frames() == pytest.approx(4)
        assert idle._close_task is None
        tick[0] += 4
        assert idle.check_no_frames() is None
        await idle._close_task
        await idle.drain_and_close()

    asyncio.run(run())


def test_no_frames_close_in_passthrough_mode_resumes_exact_bytes(monkeypatch):
    """Without an active gate every frame goes through send(); nothing is lost or repeated."""
    monkeypatch.setenv('SONIOX_IDLE_NO_FRAMES_SECONDS', '20')

    async def run():
        _, idle, _, peers, _, tick = build(monkeypatch)
        first, second, third = b'\x01\x00' * 800, b'\x02\x00' * 800, b'\x03\x00' * 800
        assert idle.send(first)
        await settle()
        tick[0] += 20
        assert idle.check_no_frames() == pytest.approx(4)  # ungated audio waits out the hangover
        tick[0] += 4
        assert idle.check_no_frames() is None
        await idle._close_task
        assert idle.send(second)
        assert await idle.complete_send()
        idle.commit_send()
        assert idle.send(third)
        await settle()
        assert _bytes(peers[0]) == first
        assert _bytes(peers[1]) == second + third
        # Provider time on the new socket is rebased onto admitted audio.
        assert idle._socket_epoch == 1
        await idle.drain_and_close()

    asyncio.run(run())


def test_dead_transport_is_left_to_failover_not_idle(monkeypatch):
    async def run():
        socket, idle, _, _, _, tick = build(monkeypatch)
        idle._transport._mark_dead('ws recv error: reset', typed_reason='connection_lost')
        tick[0] += 100
        assert idle.check_no_frames() is None
        assert idle._close_task is None
        assert socket.typed_death_reason == 'connection_lost'
        await idle.drain_and_close()

    asyncio.run(run())


def test_vad_close_waits_for_hangover_audio_to_drain(monkeypatch):
    """A long silence run never closes while the gate is still releasing hangover audio."""

    async def run():
        _, idle, _, _, _, tick = build(monkeypatch, seconds=20)
        hangover = SimpleNamespace(is_speech=False, audio_to_send=b'\x00\x00' * 160)
        idle.observe_vad(hangover, 'active')
        tick[0] += 60
        idle.observe_vad(hangover, 'active')
        assert idle._close_task is None
        idle.observe_vad(SimpleNamespace(is_speech=False, audio_to_send=b''), 'active')
        assert idle._close_task is not None
        await idle._close_task
        await idle.drain_and_close()

    asyncio.run(run())


def test_default_rearm_holds_a_reopened_socket_for_sixty_seconds(monkeypatch):
    monkeypatch.setenv('SONIOX_IDLE_CLOSE_REFUSED_ENABLED', 'false')
    monkeypatch.delenv('SONIOX_IDLE_REARM_SECONDS', raising=False)

    async def run():
        socket, idle, _, _, _, tick = build(monkeypatch, seconds=20)
        silence = SimpleNamespace(is_speech=False, audio_to_send=b'')
        idle.observe_vad(silence, 'active')
        tick[0] += 20
        # No speech yet on this leg: the silent start closes under the pre_speech trigger.
        before = REGISTRY.get_sample_value('omi_soniox_idle_closes_by_trigger_total', {'trigger': 'pre_speech'}) or 0
        idle.observe_vad(silence, 'active')
        await idle._close_task
        assert (
            REGISTRY.get_sample_value('omi_soniox_idle_closes_by_trigger_total', {'trigger': 'pre_speech'})
            == before + 1
        )
        assert socket.send(b'\x01\x00' * 1600, wall_time=tick[0])
        assert await socket.complete_send()
        reopened = tick[0]
        idle._close_task = None
        # Silence began before the reopen; only the re-arm floor holds the close.
        idle._silent_since = reopened - 30
        tick[0] = reopened + 59.999
        idle.observe_vad(silence, 'active')
        assert idle._close_task is None
        tick[0] = reopened + 60
        idle.observe_vad(silence, 'active')
        assert idle._close_task is not None
        await idle._close_task
        await idle.drain_and_close()

    asyncio.run(run())


def _connected_seconds_total(*, origin=None):
    """Sum the connected-seconds children in one registry pass.

    ``REGISTRY.get_sample_value`` re-collects every metric on every call, so
    summing this metric's 48 visibility/fallback children that way spends the
    whole fast-unit CPU budget on the registry instead of on the meter.
    """
    return sum(
        sample.value
        for family in REGISTRY.collect()
        for sample in family.samples
        if sample.name == 'omi_soniox_connected_seconds_total'
        and sample.labels.get('provider') == 'soniox'
        and sample.labels.get('demand_cohort') == 'ineligible'
        and (origin is None or sample.labels.get('origin') == origin)
    )


def test_connected_seconds_counts_open_wall_time_once(monkeypatch):
    from utils.observability import demand_cohort

    def value():
        return _connected_seconds_total(origin='initial')

    clock = [1000.0]
    monkeypatch.setattr(demand_cohort, 'monotonic', lambda: clock[0])

    async def run():
        before = value()
        peer = Peer()
        raw = SafeSonioxSocket(peer, lambda _: None, asyncio.get_running_loop())
        await settle()
        clock[0] += 3  # below the flush step: nothing recorded yet
        raw._connected_meter.flush()
        assert value() == before
        clock[0] += 4
        raw._connected_meter.flush()
        assert value() == pytest.approx(before + 7)
        clock[0] += 5
        assert raw.send(b'\x01\x00' * 160)
        await raw.drain_and_close()
        assert value() == pytest.approx(before + 12)
        clock[0] += 100  # closed: later flushes add nothing
        raw._connected_meter.flush(close=True)
        raw._connected_meter.flush()
        assert value() == pytest.approx(before + 12)

    asyncio.run(run())


def test_connected_seconds_stop_while_idle_closed(monkeypatch):
    from utils.observability import demand_cohort

    def value():
        return _connected_seconds_total()

    async def run():
        socket, idle, _, peers, _, tick = build(monkeypatch, seconds=20)
        monkeypatch.setattr(demand_cohort, 'monotonic', lambda: tick[0])
        idle._transport._connected_meter.accounted_at = tick[0]
        before = value()
        silence = b'\x00\x00' * 1600
        socket.send(silence, wall_time=tick[0])
        tick[0] += 20
        socket.send(silence, wall_time=tick[0])
        await idle._close_task
        assert value() == pytest.approx(before + 20)
        tick[0] += 600  # closed: Soniox bills nothing and neither does the meter
        assert socket.send(b'\x01\x00' * 1600, wall_time=tick[0])
        assert await socket.complete_send()
        tick[0] += 6
        await idle.drain_and_close()
        assert value() == pytest.approx(before + 26)
        assert len(peers) == 2

    asyncio.run(run())


def test_failed_reopen_latches_a_typed_death_reason(monkeypatch):
    """P59: an unclassifiable reopen failure must never latch the `other`
    metric bucket — this reason rides the leg into every later failover hop
    (2026-10-22: from=soniox to=soniox reason=other became the largest
    Soniox death family on the live-tail catch-up train)."""

    async def run():
        from utils.stt.live_reason import LIVE_STT_REASONS

        socket, idle, _, peers, _, tick = build(monkeypatch, fail=True)
        silence = b'\x00\x00' * 1600
        socket.send(silence, wall_time=100)
        tick[0] += 3
        socket.send(silence, wall_time=103)
        await idle._close_task
        assert socket.send(b'\x01\x00' * 1600, wall_time=104)
        assert not await socket.complete_send()

        assert idle.is_connection_dead
        assert idle.typed_death_reason in LIVE_STT_REASONS
        assert idle.typed_death_reason != 'other'
        assert idle.idle_reopen_failed
        await idle.drain_and_close()

    asyncio.run(run())


# --- Idle-close drain cap and refusal accounting (2026-11-01) ---


class SlowFinishPeer(Peer):
    """Soniox answers finalize and end-of-audio after a real delay, as in prod."""

    def __init__(self, delay):
        super().__init__()
        self.delay = delay

    async def send(self, data):
        self.sent.append(data)
        loop = asyncio.get_running_loop()
        if data == '{"type": "finalize"}':
            final = {'tokens': [{'text': 'late ', 'is_final': True, 'start_ms': 0, 'end_ms': 100}]}
            loop.call_later(self.delay, self.frames.put_nowait, final)
        elif data == '':
            loop.call_later(self.delay * 1.5, self.frames.put_nowait, {'finished': True})


def _drains(outcome):
    return REGISTRY.get_sample_value('omi_soniox_idle_drains_total', {'outcome': outcome}) or 0


def test_drain_cap_is_longer_than_two_seconds_and_inside_the_onset_buffer():
    # 20 s covers 99.5% of measured session-end finalizes; resuming speech must still fit the buffer.
    assert 20.0 <= soniox_idle.IDLE_DRAIN_SECONDS < soniox_idle.ONSET_BUFFER_SECONDS


@pytest.mark.parametrize('cap,outcome,kept', [(0.01, 'timeout', False), (1.0, 'drained', True)])
def test_idle_close_keeps_finals_that_arrive_inside_the_drain_cap(monkeypatch, cap, outcome, kept):
    """The last utterance's finals arrive after finalize; the cap decides whether they are kept.

    Real loop time on purpose: ``build`` freezes ``time.monotonic``, which would
    also freeze the drain timeout and the peer's delayed replies.
    """
    monkeypatch.setattr(soniox_idle, 'IDLE_DRAIN_SECONDS', cap)

    async def run():
        peer = SlowFinishPeer(0.05)
        seen = []
        raw = SafeSonioxSocket(peer, seen.extend, asyncio.get_running_loop())

        async def connect(callback):
            raise AssertionError('no reopen in this test')

        idle = IdleSonioxSocket(raw, connect, seen.extend, 16000, 20)
        before = _drains(outcome)
        assert idle.send(b'\x01\x00' * 1600)
        await settle()
        idle._begin_idle_close(soniox_idle.time.monotonic(), 'vad')
        await idle._close_task
        await asyncio.sleep(0.1)  # any late final has arrived by now
        assert _drains(outcome) == before + 1
        assert '{"type": "finalize"}' in peer.sent  # a timed-out drain may abort before end-of-audio
        assert any('late' in segment['text'] for segment in seen) is kept
        assert not idle.is_connection_dead
        await idle.drain_and_close()

    asyncio.run(run())


def _refusals(reason):
    return REGISTRY.get_sample_value('omi_soniox_idle_close_refusals_total', {'reason': reason}) or 0


def test_refused_close_is_counted_once_per_idle_episode(monkeypatch):
    monkeypatch.setenv('SONIOX_IDLE_CLOSE_REFUSED_ENABLED', 'false')
    monkeypatch.setenv('SONIOX_IDLE_REARM_SECONDS', '30')
    monkeypatch.setenv('SONIOX_IDLE_MAX_CLOSES_PER_HOUR', '2')

    async def run():
        socket, idle, _, _, _, tick = build(monkeypatch, seconds=20)
        silence = SimpleNamespace(is_speech=False, audio_to_send=b'')
        speech = SimpleNamespace(is_speech=True, audio_to_send=b'\x01\x00')
        idle._idle_budget.rearm_at = tick[0] + 200  # a reopen just happened
        rearm, cap = _refusals('rearm'), _refusals('cap')
        idle.observe_vad(silence, 'active')
        for _ in range(5):  # silence past the threshold, frame after frame
            tick[0] += 21
            idle.observe_vad(silence, 'active')
        assert idle._close_task is None
        assert (_refusals('rearm'), _refusals('cap')) == (rearm + 1, cap)
        # Speech ends the episode; the next refused episode counts again.
        idle.observe_vad(speech, 'active')
        idle._idle_budget.rearm_at = 0.0
        idle._idle_budget.close_times.extend([tick[0], tick[0]])  # hourly cap spent
        idle.observe_vad(silence, 'active')
        tick[0] += 21
        idle.observe_vad(silence, 'active')
        tick[0] += 21
        idle.observe_vad(silence, 'active')
        assert (_refusals('rearm'), _refusals('cap')) == (rearm + 1, cap + 1)
        await idle.drain_and_close()

    asyncio.run(run())


def test_no_frames_refusal_is_counted_once_across_watchdog_retries(monkeypatch):
    monkeypatch.setenv('SONIOX_IDLE_CLOSE_REFUSED_ENABLED', 'false')
    monkeypatch.setenv('SONIOX_IDLE_NO_FRAMES_SECONDS', '20')

    async def run():
        _, idle, _, _, _, tick = build(monkeypatch, seconds=45)
        idle._idle_budget.rearm_at = tick[0] + 100
        before = _refusals('rearm')
        tick[0] += 25
        assert idle.check_no_frames() == pytest.approx(75)
        tick[0] += 10
        assert idle.check_no_frames() == pytest.approx(65)
        assert _refusals('rearm') == before + 1
        tick[0] += 65
        assert idle.check_no_frames() is None
        await idle._close_task
        await idle.drain_and_close()

    asyncio.run(run())


def _closes(trigger):
    return REGISTRY.get_sample_value('omi_soniox_idle_closes_by_trigger_total', {'trigger': trigger}) or 0


def test_silent_session_start_closes_at_the_floor_and_reopens_on_first_speech(monkeypatch):
    async def run():
        socket, idle, gate, peers, _, tick = build(monkeypatch, seconds=45)
        silence = b'\x00\x00' * 1600
        before = _closes('pre_speech')
        socket.send(silence, wall_time=tick[0])
        tick[0] += 19.9
        socket.send(silence, wall_time=tick[0])
        assert idle._close_task is None
        tick[0] += 0.1
        socket.send(silence, wall_time=tick[0])
        await idle._close_task
        assert _closes('pre_speech') == before + 1
        assert peers[0].closed and not socket.is_connection_dead
        assert _bytes(peers[0]) == b''  # nothing was paid for but silence
        speech = b'\x01\x00' * 1600
        tick[0] += 5
        assert socket.send(speech, wall_time=tick[0])
        assert len(peers) == 1
        assert await socket.complete_send()
        socket.commit_send()
        await settle()
        assert len(peers) == 2
        assert _bytes(peers[1]).endswith(speech)  # the onset (pre-roll + speech) reaches the reopened socket
        await idle.drain_and_close()

    asyncio.run(run())


def test_after_speech_the_full_vad_wait_applies(monkeypatch):
    async def run():
        socket, idle, _, _, _, tick = build(monkeypatch, seconds=45)
        before = _closes('vad')
        socket.send(b'\x01\x00' * 1600, wall_time=tick[0])
        socket.send(b'\x00\x00' * 1600, wall_time=tick[0])
        tick[0] += 44
        socket.send(b'\x00\x00' * 1600, wall_time=tick[0])
        assert idle._close_task is None
        tick[0] += 1
        socket.send(b'\x00\x00' * 1600, wall_time=tick[0])
        await idle._close_task
        assert _closes('vad') == before + 1
        await idle.drain_and_close()

    asyncio.run(run())


def test_speech_outside_active_vad_ends_a_refused_episode(monkeypatch):
    """Shadow-mode speech still ends the episode, so the next refused no-frames close counts."""
    monkeypatch.setenv('SONIOX_IDLE_CLOSE_REFUSED_ENABLED', 'false')
    monkeypatch.setenv('SONIOX_IDLE_NO_FRAMES_SECONDS', '20')

    async def run():
        _, idle, _, _, _, tick = build(monkeypatch, seconds=45)
        idle._idle_budget.rearm_at = tick[0] + 1000
        before = _refusals('rearm')
        tick[0] += 25
        assert idle.check_no_frames() is not None  # refused by the re-arm floor
        assert _refusals('rearm') == before + 1
        idle.observe_vad(SimpleNamespace(is_speech=True, audio_to_send=b''), 'shadow')
        tick[0] += 30
        assert idle.check_no_frames() is not None  # a new episode, refused again
        assert _refusals('rearm') == before + 2
        await idle.drain_and_close()

    asyncio.run(run())


def _gap(stat):
    return REGISTRY.get_sample_value(f'omi_soniox_idle_silence_gap_seconds_{stat}') or 0


def test_silence_gaps_are_observed_on_the_close_clock_whether_open_or_closed(monkeypatch):
    async def run():
        socket, idle, _, _, _, tick = build(monkeypatch, seconds=20)
        count, total = _gap('count'), _gap('sum')
        speech, silence = b'\x01\x00' * 1600, b'\x00\x00' * 1600
        socket.send(speech, wall_time=tick[0])
        socket.send(silence, wall_time=tick[0])  # the gap clock starts on the first silent frame
        tick[0] += 3
        socket.send(speech, wall_time=tick[0])  # a 3 s pause the socket stayed open through
        assert idle._close_task is None
        assert (_gap('count'), _gap('sum')) == (count + 1, pytest.approx(total + 3))
        socket.send(silence, wall_time=tick[0])
        tick[0] += 20
        socket.send(silence, wall_time=tick[0])
        await idle._close_task
        idle._close_task = None
        tick[0] += 15
        assert socket.send(speech, wall_time=tick[0])  # a 35 s pause that idle-closed
        assert await socket.complete_send()
        socket.commit_send()
        assert (_gap('count'), _gap('sum')) == (count + 2, pytest.approx(total + 38))
        # A pause the session ends in is never observed: no next speech, no gap.
        socket.send(silence, wall_time=tick[0])
        await idle.drain_and_close()
        assert _gap('count') == count + 2

    asyncio.run(run())


@pytest.mark.parametrize('trigger', ['vad', 'no_frames'])
@pytest.mark.parametrize('reason', ['rearm', 'cap'])
def test_sustained_refusal_drains_and_reopens_exactly_once(monkeypatch, trigger, reason):
    monkeypatch.delenv('SONIOX_IDLE_CLOSE_REFUSED_ENABLED', raising=False)
    monkeypatch.setenv('SONIOX_IDLE_MAX_CLOSES_PER_HOUR', '1')
    monkeypatch.setenv('SONIOX_IDLE_NO_FRAMES_SECONDS', '20')

    async def run():
        _, idle, _, peers, _, tick = build(monkeypatch, seconds=20)
        silence = SimpleNamespace(is_speech=False, audio_to_send=b'')
        if reason == 'cap':
            idle._idle_budget.close_times.append(tick[0])
        else:
            idle._idle_budget.rearm_at = tick[0] + 60
        before = _refusals(reason)
        if trigger == 'vad':
            idle.observe_vad(silence, 'active')
        tick[0] += 20
        if trigger == 'vad':
            idle.observe_vad(silence, 'active')
        else:
            assert idle.check_no_frames() == pytest.approx(10)
        assert idle._close_task is None
        tick[0] += 10
        if trigger == 'vad':
            idle.observe_vad(silence, 'active')
        else:
            assert idle.check_no_frames() is None
        assert _refusals(reason) == before + 1
        assert idle._close_task is not None
        assert idle.check_no_frames() is None
        onset = b'\x01\x00' * 1600
        assert idle.send(onset)  # arriving during the old transport drain
        assert await idle.complete_send()
        idle.commit_send()
        await settle()
        assert len(peers) == 2 and peers[0].closed and _bytes(peers[1]) == onset
        assert len(idle._idle_budget.close_times) == 1
        assert not idle.is_connection_dead
        await idle.drain_and_close()

    asyncio.run(run())


def test_capped_refusal_respects_reopen_floor_and_fresh_audio(monkeypatch):
    monkeypatch.setenv('SONIOX_IDLE_MAX_CLOSES_PER_HOUR', '1')
    monkeypatch.setenv('SONIOX_IDLE_NO_FRAMES_SECONDS', '10')

    async def run():
        _, idle, _, peers, _, tick = build(monkeypatch)
        idle._idle_budget.close_times.append(tick[0])
        idle._idle_budget.rearm_at = tick[0] + 60
        tick[0] += 10
        assert idle.check_no_frames() == pytest.approx(50)
        tick[0] += 49
        assert idle.send(b'\x01\x00' * 160)
        tick[0] += 1
        assert idle.check_no_frames() == pytest.approx(13)
        tick[0] += 13
        assert idle.check_no_frames() == pytest.approx(10)
        assert not peers[0].closed and idle._close_task is None
        tick[0] += 10
        assert idle.check_no_frames() is None
        await idle._close_task
        assert peers[0].closed
        await idle.drain_and_close()

    asyncio.run(run())
