"""Behavioral regression coverage for the extracted listen runtime."""

import asyncio
import json
import struct
from collections import deque
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from models.transcript_segment import CombineSegmentsResult
from routers.listen.contracts import ListenRequest
from routers.listen.conversations import resolve_onboarding_provenance_marker
from routers.listen.conversations import LiveConversationController
from routers.listen import conversations as conversation_module
from routers.listen.runtime import ListenSessionRuntime
from routers.listen.transcripts import TranscriptProcessor
from utils.async_tasks import WebSocketTaskSupervisor
from models.users import PlanType
from utils.listen_session_bootstrap import ListenConnectBase
from utils.listen_pusher_session import ListenPusherSession, ListenPusherSessionConfig, ListenPusherSessionDeps
from utils.sync.live_cap_hold import LiveHeldAudio
from utils.metrics import OMI_LISTEN_STT_UNAVAILABLE_TOTAL
from utils.stt.live_failure import terminate_live_stt_backoff
from utils.onboarding import ONBOARDING_QUESTIONS, OnboardingHandler
from utils.stt.streaming import STTService
from starlette.websockets import WebSocketState
from fastapi.websockets import WebSocketDisconnect
from routers import pusher
from tests.unit.test_audio_durable_outbox import inline_session, remote
from tests.unit.utils.test_listen_pusher_session import make_session


@pytest.fixture
def anyio_backend():
    return 'asyncio'


@pytest.fixture(autouse=True)
def _policy_storage_boundary(monkeypatch):
    # These partial runtimes exercise onboarding/selection rather than storage.
    # Full policy startup and Redis faults have their own runtime-boundary suite.
    from config.policy.listen import resolve_listen_policy

    monkeypatch.setattr(
        'routers.listen.runtime.initialize_session_policy',
        AsyncMock(return_value=resolve_listen_policy('runtime-regression', flags={})),
    )


def _capture_product_event_inputs(monkeypatch, module):
    events = []
    emit_product_event = module.emit_product_event

    def capture_source_event(**event):
        events.append(event)
        return emit_product_event(**event)

    monkeypatch.setattr(module, 'emit_product_event', capture_source_event)
    return events


class _Persistence:
    async def call(self, fn, *args, **kwargs):
        return fn(*args, **kwargs)


def _deletion_teardown_runtime(request, persistence_call):
    runtime = object.__new__(ListenSessionRuntime)
    runtime.request = request
    runtime.state = SimpleNamespace(
        shutdown_event=asyncio.Event(),
        active=True,
        stt_terminal_failure=False,
        close_code=1001,
        current_conversation_id='conversation-1',
    )
    runtime.task_supervisor = SimpleNamespace(end_session=MagicMock(), drain_all=AsyncMock())
    runtime._finish_live_transcription = MagicMock()
    runtime.transcripts = SimpleNamespace(
        flush_translations=AsyncMock(),
        flush_speaker_assignments=AsyncMock(),
        clear=MagicMock(),
    )
    runtime.receiver = SimpleNamespace(finish=MagicMock(), flush_multi_channel_tail=AsyncMock(), clear=MagicMock())
    runtime._flush_usage = AsyncMock()
    runtime.persistence = SimpleNamespace(call=persistence_call)
    runtime.conversations = SimpleNamespace(process_conversation=AsyncMock())
    runtime.is_multi_channel = False
    runtime.language_observations = None
    runtime.pusher_close = None
    runtime.onboarding_handler = None
    runtime.parity_capture = SimpleNamespace(persist=MagicMock())
    runtime.speakers = SimpleNamespace(clear=MagicMock())
    return runtime


def _assert_deletion_teardown_skipped_owner_writes(runtime):
    runtime.task_supervisor.drain_all.assert_awaited_once_with(timeout=5.0, cancel=True)
    runtime.transcripts.flush_translations.assert_not_awaited()
    runtime.transcripts.flush_speaker_assignments.assert_not_awaited()
    runtime.receiver.flush_multi_channel_tail.assert_not_awaited()
    runtime._flush_usage.assert_not_awaited()
    runtime.conversations.process_conversation.assert_not_awaited()
    runtime.parity_capture.persist.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize(
    'answer_prepare,prepared_before_disconnect', [(True, False), (False, False), (True, True), (False, True)]
)
async def test_negotiated_disconnect_uses_socket_end_proof_without_stranding_prepare(
    inline_session, monkeypatch, caplog, answer_prepare, prepared_before_disconnect
):
    """Real teardown/controller, relay parser, receipts and seal; no repair runner."""
    monkeypatch.setenv('PUSHER_RECORD_CLOSE_NOTIFY_ENABLED', 'true')
    monkeypatch.setenv('PUSHER_RECORD_CLOSE_NOTIFY_ENABLED_SERVE_PERCENT', '100')
    client, path, _, _ = inline_session
    row = client.rows[path]
    row.update(
        id='conversation',
        source='omi',
        status='completed',
        server_batch_only=True,
        has_content=True,
        server_batch_audio_start=100,
        server_batch_audio_end=101,
    )
    incoming, replies = asyncio.Queue(), asyncio.Queue()
    close_controls, proven_pcm, finalizations, prepare_replies = [], [], [], []
    read = pusher.read_pcm

    def readback(*args):
        pcm = read(*args)
        proven_pcm.append(pcm)
        return pcm

    monkeypatch.setattr(pusher, 'read_pcm', readback)

    class Server:
        client_state = WebSocketState.CONNECTED

        async def accept(self):
            pass

        async def send_bytes(self, data):
            if struct.unpack('<I', data[:4])[0] == 206 and json.loads(data[4:])['phase'] == 'prepare':
                prepare_replies.append(json.loads(data[4:]))
            if not answer_prepare and struct.unpack('<I', data[:4])[0] == 206:
                if json.loads(data[4:])['phase'] == 'prepare':
                    return  # Also model a prepare ACK lost just before disconnect.
            replies.put_nowait(data)

        async def receive_bytes(self):
            data = await incoming.get()
            if data is None:
                raise WebSocketDisconnect(1000)
            return data

        async def close(self, **kwargs):
            self.client_state = WebSocketState.DISCONNECTED

    class Relay:
        async def send(self, data):
            if struct.unpack('<I', data[:4])[0] == 104:
                close_controls.append(json.loads(data[4:]))
            incoming.put_nowait(data)

        async def recv(self):
            return await replies.get()

        async def close(self, code=1000):
            incoming.put_nowait(None)

    async def persist(fn, *args, **kwargs):
        if fn.__name__ == '_account_deletion_blocks_owner_persistence':
            return False
        if fn is conversation_module.conversations_db.get_conversation:
            return dict(row)
        if fn is conversation_module.lifecycle_service.request_finalization:
            finalizations.append(args[1])
            return {'route': 'cloud_tasks'}
        return None

    request = ListenRequest(websocket=SimpleNamespace(client_state=WebSocketState.DISCONNECTED), uid='owner')
    runtime = _deletion_teardown_runtime(request, persist)
    runtime.state.current_conversation_id = 'conversation'
    runtime.client_kind = 'ios'
    runtime._record_session_transcript_outcome = MagicMock()
    runtime.conversation_creation_timeout = 120
    runtime.conversations = LiveConversationController(runtime)
    runtime.conversations.on_conversation_processing_started = MagicMock()
    monkeypatch.setattr(conversation_module, 'close_batch_archive', AsyncMock(return_value=dict(row)))
    monkeypatch.setattr(conversation_module, 'get_byok_keys', lambda: None)
    session = make_session(
        ws=Relay(),
        current_conversation_id='conversation',
        config_overrides={'uid': 'owner', 'sample_rate': 16000},
        deps_overrides={
            'is_active': lambda: runtime.state.active,
            'finish_recording_audio': AsyncMock(return_value=True),
        },
    )
    runtime.request_recording_close = session.request_recording_close
    runtime.request_conversation_processing = session.request_conversation_processing
    runtime.pusher_close = session.close
    handler = asyncio.create_task(
        pusher._websocket_util_trigger(Server(), 'owner', 16000, audio_custody=1, record_close_protocol=3)
    )
    await session.connect()
    # A long-lived session reads the capability while an earlier finalization
    # is pending; an entirely idle receiver deliberately does not poll recv().
    session.pending_conversation_requests['earlier-finalization'] = {'sent_at': session.deps.now(), 'retries': 0}
    receiver = asyncio.create_task(session.pusher_receive())
    try:
        async with asyncio.timeout(5):
            while not session.record_close_supported:
                await asyncio.sleep(0.001)
        session.pending_conversation_requests.clear()
        session.audio_bytes_send(b'\x01\x00', 100)
        await session._audio_bytes_flush()
        if prepared_before_disconnect:
            # Cloud Tasks finalization on a live stream can prepare before the
            # next relay tick commits; losing that socket must retain its fence.
            assert await runtime.conversations.schedule_finalization('conversation')
            async with asyncio.timeout(5):
                while not prepare_replies:
                    await asyncio.sleep(0.001)
                assert prepare_replies[-1]['status'] == 'prepared', prepare_replies
                if answer_prepare:
                    while not session.pending_record_closes['conversation'].prepared:
                        await asyncio.sleep(0.001)
        session.audio_bytes_send(b'\x02\x00', 101)  # Accepted tail is still in listen at disconnect.
        assert not receiver.done()
        receiver.cancel()  # Real supervisor drains the receive/tick tasks before teardown.
        await asyncio.gather(receiver, return_exceptions=True)
        await asyncio.wait_for(runtime._teardown_components(), 5)
        await asyncio.wait_for(handler, 5)
        assert finalizations == ['conversation'] * (2 if prepared_before_disconnect else 1)
        if prepared_before_disconnect:
            assert [control['phase'] for control in close_controls] == ['prepare']
            assert row['record_upload_sessions'] and not row['record_audio_closed']
            assert 'event=record_close_uncommitted_disconnect records=1' in caplog.text
            assert 'to=proof_based_repair reason=client_disconnect outcome=degraded' in caplog.text
            _assert_prepared_disconnect_selected_by_repair(row)
        else:
            assert not close_controls and not session.pending_record_closes
            assert row['record_audio_closed'] and row['record_upload_sessions'] == {}
        assert b''.join(proven_pcm) == b'\x01\x00\x02\x00'
        assert not session.audio_runs and not session.audio_total_size
    finally:
        receiver.cancel()
        await asyncio.gather(receiver, return_exceptions=True)
        if not handler.done():
            incoming.put_nowait(None)
        await asyncio.wait_for(handler, 5)


def _assert_prepared_disconnect_selected_by_repair(row):
    from config.record_audio import record_identity
    from utils.batch_pipeline import record_seal_cluster_repair as repair
    from utils.batch_pipeline.record_seal_budget import SweepBudget
    from tests.unit.test_record_seal_cluster_repair import OrderedJobsClient
    import time

    content, segment = record_identity('owner', 'conversation')
    job = dict(
        state='record_pending',
        owner_id='owner',
        conversation_id='conversation',
        record_content_id=content,
        enqueued_at=time.time() - 120,
    )
    document = SimpleNamespace(
        id=segment, reference=SimpleNamespace(path=f'batch_pipeline_prod_jobs/{segment}'), to_dict=lambda: job
    )
    selected, _, _ = repair.discover_jobs(OrderedJobsClient([document]), budget=SweepBudget(10), fresh=True)
    assert [path for path, _ in selected] == ['users/owner/conversations/conversation']
    assert repair.pending_blocker(row) == 'producer_pending_tokens'


@pytest.mark.anyio
@pytest.mark.parametrize('cap_enforcement', [False, True])
async def test_uncapped_desktop_close_sends_104_before_pusher_close(monkeypatch, cap_enforcement):
    """Exercise the real teardown -> controller -> binary handoff with an empty cap sink."""
    order = []
    frames = []
    conversation = {'id': 'conversation-1', 'source': 'desktop', 'transcript_segments': [{'text': 'fixture'}]}

    async def persist(fn, *args, **kwargs):
        if fn.__name__ == '_account_deletion_blocks_owner_persistence':
            return False
        if fn is conversation_module.conversations_db.get_conversation:
            return conversation
        if fn is conversation_module.lifecycle_service.request_finalization:
            return fn(*args, **kwargs)
        return None

    request = ListenRequest(websocket=SimpleNamespace(client_state=WebSocketState.DISCONNECTED), uid='synthetic')
    runtime = _deletion_teardown_runtime(request, persist)
    runtime.state.close_code = 1000
    runtime.client_kind = 'desktop_unknown_os'
    runtime._record_session_transcript_outcome = MagicMock()
    runtime.transcripts.flush_speaker_assignments.side_effect = lambda *_: order.append('speakers')
    runtime.receiver.flush_multi_channel_tail.side_effect = lambda: order.append('tail')

    async def send(frame):
        frames.append(bytes(frame))
        order.append(struct.unpack('I', frame[:4])[0])

    async def close():
        order.append('pusher_close')

    session = ListenPusherSession(
        ListenPusherSessionConfig('synthetic', 'session', 16000, False, 'en', False, 8, 8, 8, 8),
        ListenPusherSessionDeps(
            get_current_conversation_id=lambda: 'conversation-1',
            is_active=lambda: runtime.state.active,
            shutdown_event=runtime.state.shutdown_event,
            get_byok_keys=lambda: None,
            on_conversation_processed=lambda _: None,
            wait_for_event=AsyncMock(return_value=True),
        ),
    )
    session.pusher_ws = SimpleNamespace(send=send)
    session.pusher_connected = True
    runtime.request_conversation_processing = session.request_conversation_processing
    runtime.pusher_close = close
    runtime.conversations = LiveConversationController(runtime)
    runtime.conversations.on_conversation_processing_started = MagicMock()
    monkeypatch.setattr(conversation_module, 'get_byok_keys', lambda: None)
    monkeypatch.setattr(
        conversation_module.lifecycle_service,
        'request_finalization',
        lambda *args, **kwargs: {'route': 'pusher', 'job_id': 'job-1', 'dispatch_generation': 1},
    )

    async def finish_session():
        if cap_enforcement:
            # Enforcement can be enabled without this account ever holding audio.
            # Its empty sink must not perform storage IO or delay finalization.
            await LiveHeldAudio(runtime).finish_updates(None, asyncio.Event())
        await runtime._teardown_components()

    await asyncio.wait_for(finish_session(), timeout=1)
    assert order == ['speakers', 104, 'tail', 'pusher_close']
    assert len(frames) == 1
    payload = json.loads(frames[0][4:])
    assert payload['conversation_id'] == 'conversation-1'
    assert payload['finalization_job_id'] == 'job-1'
    assert payload['dispatch_generation'] == 1


@pytest.mark.anyio
async def test_deletion_fence_teardown_cancels_tasks_without_owner_persistence():
    request = ListenRequest(
        websocket=SimpleNamespace(client_state=WebSocketState.DISCONNECTED),
        uid='deleted-owner',
    )
    request.owner_persistence_blocked.set()
    persistence_call = AsyncMock()
    runtime = _deletion_teardown_runtime(request, persistence_call)

    await runtime._teardown()

    persistence_call.assert_not_awaited()
    _assert_deletion_teardown_skipped_owner_writes(runtime)


@pytest.mark.anyio
async def test_teardown_rechecks_deletion_authority_before_owner_persistence():
    request = ListenRequest(
        websocket=SimpleNamespace(client_state=WebSocketState.DISCONNECTED),
        uid='newly-deleted-owner',
    )
    authority_reads = []

    async def persistence_call(function, *args):
        authority_reads.append((function, args))
        return True

    runtime = _deletion_teardown_runtime(request, persistence_call)

    await runtime._teardown()

    assert len(authority_reads) == 1
    assert authority_reads[0][0].__name__ == '_account_deletion_blocks_owner_persistence'
    assert authority_reads[0][1] == ('newly-deleted-owner',)
    assert request.owner_persistence_blocked.is_set()
    _assert_deletion_teardown_skipped_owner_writes(runtime)


def _runtime_for_periodic_usage(*, tracking, exhausted):
    runtime = object.__new__(ListenSessionRuntime)
    runtime.request = SimpleNamespace(uid='fair-use-user')
    runtime.session_id = 'fair-use-session'
    runtime.use_custom_stt = False
    runtime.persistence = _Persistence()
    runtime.state = SimpleNamespace(
        active=True,
        fair_use_last_check_ts=0.0,
        fair_use_track_dg_usage=tracking,
        fair_use_dg_budget_exhausted=exhausted,
        fair_use_plan=None,
    )

    async def wait(_seconds):
        runtime.state.active = False
        return False

    async def flush_usage(*, final):
        assert final is False
        return 0

    async def refresh_credits(*, transcription_seconds):
        assert transcription_seconds == 0

    runtime.wait = wait
    runtime._flush_usage = flush_usage
    runtime._refresh_credits = refresh_credits
    return runtime


@pytest.mark.anyio
@pytest.mark.parametrize(
    ('caps', 'initial_tracking', 'initial_exhausted', 'expected_tracking', 'expected_exhausted'),
    [
        (['daily'], False, False, True, False),
        ([], True, True, False, False),
    ],
)
async def test_periodic_fair_use_check_preserves_proactive_tracking_and_clears_stale_restriction(
    monkeypatch, caps, initial_tracking, initial_exhausted, expected_tracking, expected_exhausted
):
    import routers.listen.runtime as runtime_module

    runtime = _runtime_for_periodic_usage(tracking=initial_tracking, exhausted=initial_exhausted)
    started_classifier_tasks = []

    async def classifier(*_args):
        return None

    def start_background(coro, *, name):
        started_classifier_tasks.append(name)
        coro.close()

    monkeypatch.setattr(runtime_module, 'FAIR_USE_ENABLED', True)
    monkeypatch.setattr(runtime_module, 'FAIR_USE_RESTRICT_DAILY_DG_MS', 60_000)
    monkeypatch.setattr(runtime_module, 'get_rolling_speech_ms', lambda _uid: {'daily_ms': 1})
    monkeypatch.setattr(runtime_module, 'check_soft_caps', lambda _uid, *, speech_totals, plan: caps)
    monkeypatch.setattr(runtime_module, 'is_daily_audio_ceiling_exceeded', lambda _uid, *, speech_totals: False)
    monkeypatch.setattr(
        runtime_module.user_db, 'get_user_valid_subscription', lambda _uid: SimpleNamespace(plan='basic')
    )
    monkeypatch.setattr(runtime_module, 'get_enforcement_stage', lambda _uid: 'observe')
    monkeypatch.setattr(runtime_module, 'trigger_classifier_if_needed', classifier)
    monkeypatch.setattr(runtime_module, 'start_background_task', start_background)

    await runtime._record_usage_periodically()

    assert runtime.state.fair_use_track_dg_usage is expected_tracking
    assert runtime.state.fair_use_dg_budget_exhausted is expected_exhausted
    assert started_classifier_tasks == (['fair_use_classifier:fair-use-user:fair-use-session'] if caps else [])


@pytest.mark.anyio
@pytest.mark.parametrize('prior_mode', [None, True, False])
async def test_bootstrap_forces_single_language_before_selecting_stt_for_onboarding(monkeypatch, prior_mode):
    import routers.listen.runtime as runtime_module

    request = ListenRequest(
        websocket=SimpleNamespace(),
        uid='onboarding-user',
        language='es',
        onboarding_mode=True,
    )
    runtime = object.__new__(ListenSessionRuntime)
    runtime.request = request
    runtime.use_custom_stt = False
    runtime.state = SimpleNamespace(speaker_id_enabled=False, audio_ring_buffer=None)
    runtime.task_supervisor = WebSocketTaskSupervisor(uid=request.uid, label='listen')

    stamps = []

    async def bootstrap_persistence_call(fn, *args, **_kwargs):
        if fn is runtime_module.user_db.set_user_custom_stt_usage:
            stamps.append(args)
        return False

    runtime.persistence = SimpleNamespace(call=bootstrap_persistence_call)
    runtime.is_multi_channel = False
    runtime.has_speech_profile = False
    runtime.transcripts = SimpleNamespace(enqueue=lambda _segments: None)
    runtime._build_components = lambda: None

    base = ListenConnectBase(
        user_exists=True,
        user_has_credits=True,
        transcription_prefs={'single_language_mode': False, 'uses_custom_stt': prior_mode},
        fair_use_init_stage=None,
        fair_use_track_dg_usage=False,
        fair_use_dg_budget_exhausted=False,
    )
    selected_multi_language_options = []

    def select_stt(language, *, multi_lang_enabled, preferred_service=None, language_profile=None, window_uid=None):
        selected_multi_language_options.append((language, multi_lang_enabled, preferred_service, window_uid))
        return 'test-stt', 'es', 'test-model'

    monkeypatch.setattr(runtime_module, 'load_listen_connect_base', lambda *_args, **_kwargs: _async_result(base))
    monkeypatch.setattr(runtime_module.user_db, 'ensure_backend_onboarding_admission', lambda _uid: True, raising=False)
    monkeypatch.setattr(runtime_module.user_db, 'get_backend_onboarding_admission', lambda _uid: 'a' * 32)
    monkeypatch.setattr(runtime_module, 'get_stt_service_for_language', select_stt)
    monkeypatch.setattr(runtime_module, 'FAIR_USE_ENABLED', False)
    monkeypatch.setattr(runtime_module, 'should_load_speech_profile', lambda **_kwargs: False)
    monkeypatch.setattr(runtime_module, 'should_enable_speaker_identification', lambda **_kwargs: False)

    async def _noop_question():
        return None

    monkeypatch.setattr(
        runtime_module,
        'OnboardingHandler',
        lambda *_args, **_kwargs: SimpleNamespace(send_current_question=_noop_question),
    )

    assert await runtime._bootstrap() is True
    await runtime.task_supervisor.drain_all(timeout=1.0, cancel=False)
    assert stamps == [(request.uid, False)]
    assert selected_multi_language_options == [('es', False, None, 'onboarding-user')]


@pytest.mark.anyio
async def test_bootstrap_sends_first_onboarding_question_before_any_audio(monkeypatch):
    """An onboarding session's question flow is server-driven: the first question
    must reach the client at connect time, before any segments arrive. Dropping
    this kickoff leaves the speech-profile page frozen at 0% with no question."""
    import routers.listen.runtime as runtime_module

    sent_events = []

    async def send_json(event):
        sent_events.append(event)

    request = ListenRequest(
        websocket=SimpleNamespace(client_state=WebSocketState.CONNECTED, send_json=send_json),
        uid='onboarding-user',
        language='en',
        onboarding_mode=True,
    )
    runtime = object.__new__(ListenSessionRuntime)
    runtime.request = request
    runtime.use_custom_stt = False
    runtime.state = SimpleNamespace(speaker_id_enabled=False, audio_ring_buffer=None, active=True)
    runtime.task_supervisor = WebSocketTaskSupervisor(uid=request.uid, label='listen')

    async def bootstrap_persistence_call(*_args, **_kwargs):
        return False

    runtime.persistence = SimpleNamespace(call=bootstrap_persistence_call)
    runtime.is_multi_channel = False
    runtime.has_speech_profile = False
    enqueued_segments = []
    runtime.transcripts = SimpleNamespace(enqueue=enqueued_segments.extend)
    runtime._build_components = lambda: None

    base = ListenConnectBase(
        user_exists=True,
        user_has_credits=True,
        transcription_prefs={'single_language_mode': False, 'uses_custom_stt': False},
        fair_use_init_stage=None,
        fair_use_track_dg_usage=False,
        fair_use_dg_budget_exhausted=False,
    )
    monkeypatch.setattr(runtime_module, 'load_listen_connect_base', lambda *_args, **_kwargs: _async_result(base))
    monkeypatch.setattr(runtime_module.user_db, 'ensure_backend_onboarding_admission', lambda _uid: True, raising=False)
    monkeypatch.setattr(runtime_module.user_db, 'get_backend_onboarding_admission', lambda _uid: 'a' * 32)
    monkeypatch.setattr(
        runtime_module, 'get_stt_service_for_language', lambda language, **_kwargs: ('test-stt', 'en', 'test-model')
    )
    monkeypatch.setattr(runtime_module, 'FAIR_USE_ENABLED', False)
    monkeypatch.setattr(runtime_module, 'should_load_speech_profile', lambda **_kwargs: False)
    monkeypatch.setattr(runtime_module, 'should_enable_speaker_identification', lambda **_kwargs: False)

    assert await runtime._bootstrap() is True
    await runtime.task_supervisor.drain_all(timeout=2.0, cancel=False)

    assert [event['type'] for event in sent_events] == ['onboarding_question']
    first_question = sent_events[0]
    assert first_question['question'] == ONBOARDING_QUESTIONS[0]['question']
    assert first_question['question_index'] == 0
    assert first_question['total_questions'] == len(ONBOARDING_QUESTIONS)
    assert enqueued_segments and enqueued_segments[0]['speaker_id'] == OnboardingHandler.OMI_SPEAKER_ID
    # Real onboarding must still be tagged: the conversation-tagging seam
    # reads the runtime's own admission id, which here is a real one.
    assert resolve_onboarding_provenance_marker(runtime) == 'a' * 32


@pytest.mark.anyio
@pytest.mark.parametrize('sends_redo_hint', [True, False], ids=['current app', 'app before 1.0.552'])
async def test_bootstrap_admits_speech_profile_redo_despite_completed_onboarding(monkeypatch, sends_redo_hint):
    """Re-recording an existing speech profile from Settings must always work,
    even though the account has already completed onboarding — that account
    state is exactly what the strict onboarding-provenance admission check
    (ensure_backend_onboarding_admission) exists to reject. The client's
    speech_profile_redo flag is only a hint: the runtime must confirm the redo
    from persisted state (an actual stored speech profile) before taking the
    bypass. An app released before the flag gets the same answer once the gate
    refuses it: it waits on a blank question otherwise."""
    import routers.listen.runtime as runtime_module

    sent_events = []

    async def send_json(event):
        sent_events.append(event)

    request = ListenRequest(
        websocket=SimpleNamespace(client_state=WebSocketState.CONNECTED, send_json=send_json),
        uid='redo-user',
        language='en',
        onboarding_mode=True,
        speech_profile_redo=sends_redo_hint,
    )
    runtime = object.__new__(ListenSessionRuntime)
    runtime.request = request
    runtime.use_custom_stt = False
    runtime.state = SimpleNamespace(speaker_id_enabled=False, audio_ring_buffer=None, active=True)
    runtime.task_supervisor = WebSocketTaskSupervisor(uid=request.uid, label='listen')

    async def bootstrap_persistence_call(function, *_args, **_kwargs):
        # This user has a persisted speech profile, which is what proves the
        # redo; every other storage read reports its (empty) result.
        return function is runtime_module.get_user_has_speech_profile

    runtime.persistence = SimpleNamespace(call=bootstrap_persistence_call)
    runtime.is_multi_channel = False
    runtime.has_speech_profile = False
    enqueued_segments = []
    runtime.transcripts = SimpleNamespace(enqueue=enqueued_segments.extend)
    runtime._build_components = lambda: None

    base = ListenConnectBase(
        user_exists=True,
        user_has_credits=True,
        transcription_prefs={'single_language_mode': False, 'uses_custom_stt': False},
        fair_use_init_stage=None,
        fair_use_track_dg_usage=False,
        fair_use_dg_budget_exhausted=False,
    )
    monkeypatch.setattr(runtime_module, 'load_listen_connect_base', lambda *_args, **_kwargs: _async_result(base))

    # The account has already completed onboarding: the strict admission path
    # would refuse it (mirrors ensure_backend_onboarding_admission's real
    # "completed" check). With the hint the redo must skip it outright.
    def refuse_onboarding_provenance(_uid):
        assert not sends_redo_hint, 'speech_profile_redo must not go through the onboarding-provenance admission path'

    monkeypatch.setattr(runtime_module.user_db, 'ensure_backend_onboarding_admission', refuse_onboarding_provenance)
    monkeypatch.setattr(runtime_module.user_db, 'get_backend_onboarding_admission', refuse_onboarding_provenance)
    monkeypatch.setattr(
        runtime_module, 'get_stt_service_for_language', lambda language, **_kwargs: ('test-stt', 'en', 'test-model')
    )
    monkeypatch.setattr(runtime_module, 'FAIR_USE_ENABLED', False)
    monkeypatch.setattr(runtime_module, 'should_load_speech_profile', lambda **_kwargs: False)
    monkeypatch.setattr(runtime_module, 'should_enable_speaker_identification', lambda **_kwargs: False)

    assert await runtime._bootstrap() is True
    await runtime.task_supervisor.drain_all(timeout=2.0, cancel=False)

    assert runtime.onboarding_admitted is True

    assert runtime.onboarding_session_id is None
    # OnboardingHandler still mints its own internal session id when none is
    # supplied (it needs one for its own question/answer bookkeeping) — this
    # asserts that fact so the next line's tagging check can't pass vacuously.
    assert isinstance(runtime.onboarding_handler.session_id, str)
    assert len(runtime.onboarding_handler.session_id) >= 16
    # The conversation-tagging seam must read the runtime's own admission
    # decision, not the handler's minted id, or every redo conversation would
    # be re-tagged as onboarding provenance (see routers/listen/conversations.py).
    assert resolve_onboarding_provenance_marker(runtime) is None
    assert [event['type'] for event in sent_events] == ['onboarding_question']
    assert enqueued_segments and enqueued_segments[0]['speaker_id'] == OnboardingHandler.OMI_SPEAKER_ID


@pytest.mark.anyio
async def test_reconnect_budget_returns_terminal_backoff_before_entitlement_work(monkeypatch):
    import routers.listen.runtime as runtime_module

    websocket = SimpleNamespace(send_json=AsyncMock(), close=AsyncMock())
    request = ListenRequest(websocket=websocket, uid='budget-user')
    runtime = object.__new__(ListenSessionRuntime)
    runtime.request = request
    runtime.state = SimpleNamespace(active=True, stt_terminal_failure=False, close_code=1001)
    monkeypatch.setattr(runtime_module.listen_reconnect_budget, 'admit', lambda *_args: (False, 17))
    paywall = AsyncMock()
    monkeypatch.setattr(runtime_module, 'run_blocking', paywall)
    before = OMI_LISTEN_STT_UNAVAILABLE_TOTAL.labels(reason='reconnect_budget')._value.get()

    assert not await runtime._admit()

    payload = websocket.send_json.await_args.args[0]
    assert payload['type'] == 'service_status'
    assert payload['status'] == 'stt_failed'
    assert payload['reason'] == 'reconnect_budget'
    assert payload['retry_after'] == 17
    assert websocket.close.await_args.kwargs['code'] == 1011
    assert paywall.await_count == 0
    assert OMI_LISTEN_STT_UNAVAILABLE_TOTAL.labels(reason='reconnect_budget')._value.get() == before + 1


@pytest.mark.anyio
async def test_provider_unavailable_uses_terminal_status_with_retry_hint():
    websocket = SimpleNamespace(send_json=AsyncMock(), close=AsyncMock())
    state = SimpleNamespace(active=True, stt_terminal_failure=False, close_code=1001)

    assert await terminate_live_stt_backoff(websocket, state, reason='provider_unavailable', retry_after=45)

    payload = websocket.send_json.await_args.args[0]
    assert payload['status'] == 'stt_failed'
    assert payload['retryable'] is True
    assert payload['reason'] == 'provider_unavailable'
    assert payload['retry_after'] == 45
    assert state.active is False
    assert state.close_code == 1011
    assert websocket.close.await_args.kwargs['reason'] == 'transcription_service_unavailable'


@pytest.mark.anyio
async def test_bootstrap_redo_without_persisted_profile_goes_through_provenance_gate(monkeypatch):
    """A speech_profile_redo claim backed by no persisted speech profile is
    not a redo: the client must not evade the onboarding-provenance admission
    gate with a query parameter, so a completed account is refused exactly as
    if it had never sent the flag."""
    import routers.listen.runtime as runtime_module

    sent_events = []

    async def send_json(event):
        sent_events.append(event)

    request = ListenRequest(
        websocket=SimpleNamespace(client_state=WebSocketState.CONNECTED, send_json=send_json),
        uid='redo-claim-user',
        language='en',
        onboarding_mode=True,
        speech_profile_redo=True,
    )
    runtime = object.__new__(ListenSessionRuntime)
    runtime.request = request
    runtime.use_custom_stt = False
    runtime.state = SimpleNamespace(speaker_id_enabled=False, audio_ring_buffer=None, active=True)
    runtime.task_supervisor = WebSocketTaskSupervisor(uid=request.uid, label='listen')

    async def bootstrap_persistence_call(*_args, **_kwargs):
        # No speech profile persisted for this user: the redo claim cannot be
        # proven from durable state.
        return False

    runtime.persistence = SimpleNamespace(call=bootstrap_persistence_call)
    runtime.is_multi_channel = False
    runtime.has_speech_profile = False
    enqueued_segments = []
    runtime.transcripts = SimpleNamespace(enqueue=enqueued_segments.extend)
    runtime._build_components = lambda: None

    base = ListenConnectBase(
        user_exists=True,
        user_has_credits=True,
        transcription_prefs={'single_language_mode': False, 'uses_custom_stt': False},
        fair_use_init_stage=None,
        fair_use_track_dg_usage=False,
        fair_use_dg_budget_exhausted=False,
    )
    monkeypatch.setattr(runtime_module, 'load_listen_connect_base', lambda *_args, **_kwargs: _async_result(base))

    provenance_gate_calls = []

    def track_provenance_gate(_uid):
        provenance_gate_calls.append(_uid)
        # Simulates the real behavior for a completed account: refused.
        return False

    monkeypatch.setattr(runtime_module.user_db, 'ensure_backend_onboarding_admission', track_provenance_gate)
    monkeypatch.setattr(runtime_module.user_db, 'get_backend_onboarding_admission', lambda _uid: None)
    monkeypatch.setattr(
        runtime_module, 'get_stt_service_for_language', lambda language, **_kwargs: ('test-stt', 'en', 'test-model')
    )
    monkeypatch.setattr(runtime_module, 'FAIR_USE_ENABLED', False)
    monkeypatch.setattr(runtime_module, 'should_load_speech_profile', lambda **_kwargs: False)
    monkeypatch.setattr(runtime_module, 'should_enable_speaker_identification', lambda **_kwargs: False)

    assert await runtime._bootstrap() is True
    await runtime.task_supervisor.drain_all(timeout=2.0, cancel=False)

    # The unprovable redo claim was judged by the provenance gate, not the
    # bypass, and the completed account stayed refused with no question flow.
    assert provenance_gate_calls == ['redo-claim-user']
    assert runtime.onboarding_admitted is False
    # object.__new__ skips __init__, so the handler only exists if the
    # admitted branch built one.
    assert getattr(runtime, 'onboarding_handler', None) is None
    assert sent_events == []
    assert enqueued_segments == []


@pytest.mark.anyio
async def test_bootstrap_still_rejects_completed_account_without_speech_profile_redo(monkeypatch):
    """Regression guard for the actual onboarding-provenance security property:
    without speech_profile_redo, a completed account is still refused
    admission and receives no question at all."""
    import routers.listen.runtime as runtime_module

    sent_events = []

    async def send_json(event):
        sent_events.append(event)

    request = ListenRequest(
        websocket=SimpleNamespace(client_state=WebSocketState.CONNECTED, send_json=send_json),
        uid='completed-user',
        language='en',
        onboarding_mode=True,
        speech_profile_redo=False,
    )
    runtime = object.__new__(ListenSessionRuntime)
    runtime.request = request
    runtime.use_custom_stt = False
    runtime.state = SimpleNamespace(speaker_id_enabled=False, audio_ring_buffer=None, active=True)
    runtime.task_supervisor = WebSocketTaskSupervisor(uid=request.uid, label='listen')

    async def bootstrap_persistence_call(*_args, **_kwargs):
        return False

    runtime.persistence = SimpleNamespace(call=bootstrap_persistence_call)
    runtime.is_multi_channel = False
    runtime.has_speech_profile = False
    enqueued_segments = []
    runtime.transcripts = SimpleNamespace(enqueue=enqueued_segments.extend)
    runtime._build_components = lambda: None

    base = ListenConnectBase(
        user_exists=True,
        user_has_credits=True,
        transcription_prefs={'single_language_mode': False, 'uses_custom_stt': False},
        fair_use_init_stage=None,
        fair_use_track_dg_usage=False,
        fair_use_dg_budget_exhausted=False,
    )
    monkeypatch.setattr(runtime_module, 'load_listen_connect_base', lambda *_args, **_kwargs: _async_result(base))
    # Simulates the real ensure_backend_onboarding_admission behavior for an
    # account with onboarding.completed=True: admission refused.
    monkeypatch.setattr(
        runtime_module.user_db, 'ensure_backend_onboarding_admission', lambda _uid: False, raising=False
    )
    monkeypatch.setattr(runtime_module.user_db, 'get_backend_onboarding_admission', lambda _uid: None)
    monkeypatch.setattr(
        runtime_module, 'get_stt_service_for_language', lambda language, **_kwargs: ('test-stt', 'en', 'test-model')
    )
    monkeypatch.setattr(runtime_module, 'FAIR_USE_ENABLED', False)
    monkeypatch.setattr(runtime_module, 'should_load_speech_profile', lambda **_kwargs: False)
    monkeypatch.setattr(runtime_module, 'should_enable_speaker_identification', lambda **_kwargs: False)

    assert await runtime._bootstrap() is True
    await runtime.task_supervisor.drain_all(timeout=2.0, cancel=False)

    assert runtime.onboarding_admitted is False
    assert sent_events == []
    assert enqueued_segments == []


def test_allocator_sentinel_matches_the_onboarding_handler_reservation():
    # The allocator reserves OMI_SPEAKER_ID_SENTINEL so a long session with
    # many provider transitions can never allocate 99 to a real speaker. That
    # reservation is only meaningful while it equals the value onboarding
    # actually stamps its question segments with, so pin the two together.
    # (This file already owns the heavy utils.onboarding import chain.)
    from utils.stt.speaker_identity import OMI_SPEAKER_ID_SENTINEL

    assert OMI_SPEAKER_ID_SENTINEL == OnboardingHandler.OMI_SPEAKER_ID


@pytest.mark.anyio
async def test_bootstrap_passes_explicit_parakeet_through_capability_aware_selection(monkeypatch):
    import routers.listen.runtime as runtime_module

    request = ListenRequest(
        websocket=SimpleNamespace(),
        uid='language-routing-user',
        language='es',
        stt_service='parakeet',
    )
    runtime = object.__new__(ListenSessionRuntime)
    runtime.request = request
    runtime.use_custom_stt = False
    runtime.state = SimpleNamespace(speaker_id_enabled=False, audio_ring_buffer=None)

    async def bootstrap_persistence_call(*_args, **_kwargs):
        return False

    runtime.persistence = SimpleNamespace(call=bootstrap_persistence_call)
    runtime.is_multi_channel = False
    runtime.has_speech_profile = False
    runtime._build_components = lambda: None

    base = ListenConnectBase(
        user_exists=True,
        user_has_credits=True,
        transcription_prefs={'single_language_mode': False, 'uses_custom_stt': False},
        fair_use_init_stage=None,
        fair_use_track_dg_usage=False,
        fair_use_dg_budget_exhausted=False,
    )

    def select_stt(language, *, multi_lang_enabled, preferred_service=None, language_profile=None, window_uid=None):
        assert (language, multi_lang_enabled, preferred_service) == ('es', True, 'parakeet')
        return STTService.modulate, 'multi', 'velma-2'

    monkeypatch.setenv('HOSTED_PARAKEET_API_URL', 'http://parakeet.test')
    monkeypatch.setattr(runtime_module, 'load_listen_connect_base', lambda *_args, **_kwargs: _async_result(base))
    monkeypatch.setattr(runtime_module, 'get_stt_service_for_language', select_stt)
    monkeypatch.setattr(runtime_module, 'FAIR_USE_ENABLED', False)
    monkeypatch.setattr(runtime_module, 'should_load_speech_profile', lambda **_kwargs: False)
    monkeypatch.setattr(runtime_module, 'should_enable_speaker_identification', lambda **_kwargs: False)

    assert await runtime._bootstrap() is True
    assert (runtime.stt_service, runtime.stt_language, runtime.stt_model) == (
        STTService.modulate,
        'multi',
        'velma-2',
    )


def test_runtime_emits_speaker_suggestion_event(monkeypatch):
    import utils.live_speaker_suggestions as suggestion_module

    runtime = object.__new__(ListenSessionRuntime)
    runtime.request = SimpleNamespace(uid='user-1', speaker_auto_assign_enabled=True)
    runtime.recording_session_id = 'recording-1'
    runtime.state = SimpleNamespace(current_conversation_id='conversation-1')
    emitted_events = []
    product_events = []
    runtime.send_event = emitted_events.append
    monkeypatch.setattr(suggestion_module, 'emit_product_event', lambda **event: product_events.append(event))

    runtime.emit_speaker_suggestion(4, 'person-123', 'Avery', 'segment-123')

    assert emitted_events[0].event_type == 'speaker_label_suggestion'
    assert emitted_events[0].speaker_id == 4
    assert emitted_events[0].person_name == 'Avery'
    assert product_events == [
        {
            'uid': 'user-1',
            'event': 'Speaker Identity Proposed',
            'properties': {
                'recording_id': 'recording-1',
                'conversation_id': 'conversation-1',
                'speaker_id': 4,
                'matched_existing_person': True,
                'auto_assign_enabled': True,
                'proposal_source': 'live_speaker_identification',
            },
        }
    ]

    assert 'retracted' not in emitted_events[0].to_json()
    runtime.emit_speaker_suggestion(4, '', '', 'segment-456', retracted=True)
    assert emitted_events[-1].to_json()['retracted'] is True
    assert emitted_events[-1].person_id == ''
    assert len(product_events) == 1, 'a retraction is not another proposed identity'


class _LiveSTTAttempt:
    instances = []

    def __init__(self, *, provider, platform, **context):
        self.provider = provider
        self.platform = platform
        self.context = context
        self.finished = False
        self.terminals = []
        self.__class__.instances.append(self)

    def finish(self, outcome, *, phase):
        if self.finished:
            return
        self.finished = True
        self.terminals.append((outcome, phase))


def _live_transcription_runtime(*, close_code=1001, stt_terminal_failure=False, live_transcription_failed=False):
    runtime = object.__new__(ListenSessionRuntime)
    runtime.use_custom_stt = False
    runtime.state = SimpleNamespace(
        close_code=close_code,
        stt_terminal_failure=stt_terminal_failure,
        live_transcription_failed=live_transcription_failed,
        live_transcription_attempt=None,
        client_live_transcription_attempt=None,
    )
    runtime.stt_service = STTService.deepgram
    runtime.stt_model = 'nova-3'
    runtime.stt_language = 'en'
    runtime.recording_session_id = 'recording-123'
    runtime.request = SimpleNamespace(uid='user-123', source='phone')
    runtime.state.current_conversation_id = 'conversation-123'
    runtime.client_device_context = SimpleNamespace(platform='ios')
    runtime.client_kind = 'mobile_ios'
    return runtime


def test_live_transcription_journey_starts_once_and_success_wins_over_teardown(monkeypatch):
    import routers.listen.runtime as runtime_module

    _LiveSTTAttempt.instances = []
    client_attempt = MagicMock(finished=False)
    client_attempt.succeed.side_effect = lambda: setattr(client_attempt, 'finished', True)
    client_attempt.fail.side_effect = lambda _issue: setattr(client_attempt, 'finished', True)
    client_attempt.cancel.side_effect = lambda: setattr(client_attempt, 'finished', True)
    monkeypatch.setattr(runtime_module, 'LiveSTTAttempt', _LiveSTTAttempt)
    client_attempt_factory = MagicMock(return_value=client_attempt)
    monkeypatch.setattr(runtime_module, 'ClientJourneyAttempt', client_attempt_factory)
    runtime = _live_transcription_runtime(close_code=1011, stt_terminal_failure=True)

    runtime.start_live_transcription()
    runtime.start_live_transcription()
    runtime.complete_live_transcription()
    runtime._finish_live_transcription()

    assert len(_LiveSTTAttempt.instances) == 1
    assert _LiveSTTAttempt.instances[0].provider == 'deepgram'
    assert _LiveSTTAttempt.instances[0].platform == 'ios'
    assert _LiveSTTAttempt.instances[0].context == {
        'uid': 'user-123',
        'recording_id': 'recording-123',
        'conversation_id': 'conversation-123',
        'source': 'phone',
        'model': 'nova-3',
        'language': 'en',
    }
    assert _LiveSTTAttempt.instances[0].terminals == [('success', 'transcript_delivery')]
    client_attempt_factory.assert_called_once_with('live_transcription', 'mobile_ios')
    client_attempt.succeed.assert_called_once_with()
    client_attempt.fail.assert_not_called()


def test_custom_stt_does_not_create_a_backend_provider_attempt(monkeypatch):
    import routers.listen.runtime as runtime_module

    _LiveSTTAttempt.instances = []
    monkeypatch.setattr(runtime_module, 'LiveSTTAttempt', _LiveSTTAttempt)
    runtime = _live_transcription_runtime()
    runtime.use_custom_stt = True

    runtime.start_live_transcription()
    runtime.complete_live_transcription()
    runtime._finish_live_transcription()

    assert _LiveSTTAttempt.instances == []


@pytest.mark.parametrize(
    ('close_code', 'stt_terminal_failure', 'live_transcription_failed', 'expected'),
    [
        (1000, False, False, 'cancelled'),
        (1011, False, False, 'failure'),
        (1001, True, False, 'failure'),
        (1001, False, True, 'failure'),
    ],
)
def test_live_transcription_teardown_classifies_unsent_attempts_once(
    monkeypatch, close_code, stt_terminal_failure, live_transcription_failed, expected
):
    import routers.listen.runtime as runtime_module

    _LiveSTTAttempt.instances = []
    client_attempt = MagicMock(finished=False)
    client_attempt.succeed.side_effect = lambda: setattr(client_attempt, 'finished', True)
    client_attempt.fail.side_effect = lambda _issue: setattr(client_attempt, 'finished', True)
    client_attempt.cancel.side_effect = lambda: setattr(client_attempt, 'finished', True)
    monkeypatch.setattr(runtime_module, 'LiveSTTAttempt', _LiveSTTAttempt)
    monkeypatch.setattr(runtime_module, 'ClientJourneyAttempt', MagicMock(return_value=client_attempt))
    runtime = _live_transcription_runtime(
        close_code=close_code,
        stt_terminal_failure=stt_terminal_failure,
        live_transcription_failed=live_transcription_failed,
    )

    runtime.start_live_transcription()
    runtime._finish_live_transcription()
    runtime._finish_live_transcription()

    assert _LiveSTTAttempt.instances[0].terminals == [(expected, 'teardown')]
    if expected == 'failure':
        client_attempt.fail.assert_called_once_with('provider_error')
        client_attempt.cancel.assert_not_called()
    else:
        client_attempt.cancel.assert_called_once_with()
        client_attempt.fail.assert_not_called()


@pytest.mark.anyio
async def test_event_delivery_after_close_stops_queueing_events_for_a_gone_socket():
    """A post-close RuntimeError means the client is gone, same as a disconnect."""
    attempts = []

    async def send_json(payload):
        attempts.append(payload)
        raise RuntimeError("Unexpected ASGI message 'websocket.send', after sending 'websocket.close'.")

    runtime = object.__new__(ListenSessionRuntime)
    runtime.state = SimpleNamespace(active=True)
    runtime.request = SimpleNamespace(websocket=SimpleNamespace(send_json=send_json))

    event = SimpleNamespace(to_json=lambda: {'type': 'ping'})
    assert await runtime.asend_event(event) is False
    assert runtime.state.active is False

    # Now inactive, so the next event is not even attempted.
    assert await runtime.asend_event(event) is False
    assert attempts == [{'type': 'ping'}]


def _transcript_processor_for_delivery(monkeypatch, websocket):
    """One buffered segment ready to deliver, with the loop ending after that pass."""
    import routers.listen.transcripts as transcripts_module

    class Segment:
        def __init__(self, **data):
            self.id = data['id']
            self.text = data['text']
            self.start = data['start']
            self.end = data['end']
            self.speech_profile_processed = data['speech_profile_processed']
            self.is_user = False
            self.speaker_id = data.get('speaker_id')

        def model_dump(self):
            return {'id': self.id, 'text': self.text}

        @staticmethod
        def combine_segments(_existing, new_segments):
            return CombineSegmentsResult(segments=new_segments, joined=[], removed_ids=[], absorbed_into={})

    state = SimpleNamespace(
        active=True,
        first_audio_byte_timestamp=100.0,
        last_transcript_time=None,
        words_transcribed_since_last_record=0,
        current_conversation_id='conversation-1',
        speaker_id_done=asyncio.Event(),
    )
    state.speaker_id_done.set()
    delivered = []
    flushed = []

    async def wait(_seconds):
        state.active = False
        return False

    async def cache_get(_conversation_id):
        return {'transcript_segments': []}

    async def update(_conversation, segments, _photos, _finished_at, _started_at):
        return SimpleNamespace(id='conversation-1'), segments, []

    async def no_op(*_args, **_kwargs):
        return None

    async def flush_speaker_assignments(conversation_id):
        flushed.append(conversation_id)

    host = SimpleNamespace(
        state=state,
        wait=wait,
        request=SimpleNamespace(uid='user-1', onboarding_mode=False, websocket=websocket),
        transcript_send=None,
        user_has_credits=True,
        pusher_enabled=True,
        onboarding_handler=None,
        send_event=lambda _event: None,
        speakers=SimpleNamespace(drain=no_op, tasks=set()),
        complete_live_transcription=lambda: delivered.append(True),
    )
    processor = object.__new__(TranscriptProcessor)
    processor.host = host
    processor.segment_buffer = deque([{'id': 'segment-1', 'text': 'Hello', 'start': 0.0, 'end': 0.5}])
    processor._v2_legacy_fallback = deque()
    processor._v2_legacy_fallback_ids = set()
    processor.photo_buffer = deque()
    processor.cache = SimpleNamespace(get=cache_get)
    processor.current_session_segments = {}
    processor.speaker_id_allocator = SimpleNamespace(
        hydrate=lambda _segments: None, hydrate_receipt=MagicMock(), assign=lambda _segment: None
    )
    processor._update_live_conversation = update
    processor._translate = no_op
    processor._speaker_detection = no_op
    processor.flush_speaker_assignments = flush_speaker_assignments
    processor._flush_failures = 0
    processor._flush_backoff_until = 0.0

    monkeypatch.setattr(transcripts_module, 'TranscriptSegment', Segment)
    monkeypatch.setattr(transcripts_module, 'deserialize_conversation', lambda _data: SimpleNamespace())

    return processor, delivered, flushed


@pytest.mark.anyio
async def test_teardown_with_empty_profiles_and_no_tasks_does_not_wait_on_speaker_id_done():
    host = SimpleNamespace(
        limits=SimpleNamespace(max_segment_buffer_size=8, max_photo_buffer_size=8),
        translation_language=None,
        state=SimpleNamespace(
            active=False,
            speaker_id_done=asyncio.Event(),
            current_conversation_id='c',
            speaker_map_dirty=False,
        ),
        speakers=SimpleNamespace(tasks=set(), drain=AsyncMock(), person_embeddings={}),
        request=SimpleNamespace(uid='u'),
    )
    processor = TranscriptProcessor(host)
    processor.flush_speaker_assignments = AsyncMock()
    await asyncio.wait_for(processor.process_loop(), timeout=1.0)
    host.speakers.drain.assert_awaited()
    processor.flush_speaker_assignments.assert_awaited()
    assert not host.state.speaker_id_done.is_set()


def test_phone_call_processor_preserves_realtime_interpreter_admission():
    host = SimpleNamespace(
        limits=SimpleNamespace(max_segment_buffer_size=8, max_photo_buffer_size=8),
        translation_language='en',
        language_profile=SimpleNamespace(expected=('en',)),
        request=SimpleNamespace(source='phone_call'),
    )
    coordinator = TranscriptProcessor(host).translation_coordinator
    assert coordinator is not None
    assert coordinator.expected_languages == ('en',)
    assert coordinator.realtime_interpreter


class _ProductTelemetryClient:
    def __init__(self):
        self.events = []

    def capture(self, **event):
        self.events.append(event)


@pytest.mark.anyio
async def test_transcript_delivery_marks_live_transcription_success_only_after_a_nonempty_client_send(monkeypatch):
    class WebSocket:
        def __init__(self):
            self.sent = []

        async def send_json(self, payload):
            self.sent.append(payload)

    websocket = WebSocket()
    processor, delivered, flushed = _transcript_processor_for_delivery(monkeypatch, websocket)

    await processor.process_loop()

    assert websocket.sent == [[{'id': 'segment-1', 'text': 'Hello'}]]
    assert delivered == [True]
    assert flushed == ['conversation-1']


@pytest.mark.anyio
async def test_transcript_delivery_survives_a_non_string_started_at_on_a_resumed_conversation(monkeypatch):
    """A resumed row with a float/None `started_at` must not crash process_loop with an AttributeError."""

    class WebSocket:
        def __init__(self):
            self.sent = []

        async def send_json(self, payload):
            self.sent.append(payload)

    async def cache_get(_conversation_id):
        return {'transcript_segments': ['existing'], 'started_at': 100.0}

    websocket = WebSocket()
    processor, delivered, flushed = _transcript_processor_for_delivery(monkeypatch, websocket)
    processor.cache = SimpleNamespace(get=cache_get)

    await processor.process_loop()

    assert websocket.sent == [[{'id': 'segment-1', 'text': 'Hello'}]]
    assert delivered == [True]
    assert flushed == ['conversation-1']


@pytest.mark.anyio
async def test_transcript_delivery_does_not_read_a_boolean_started_at_as_a_1970_offset(monkeypatch):
    """`bool` is an `int` subclass, so `started_at=True` must not be coerced to a numeric
    timestamp (1.0s past epoch): it must fail closed to the first_audio_byte_timestamp
    fallback, same as an unparseable value, instead of shifting segments by ~decades."""

    class WebSocket:
        def __init__(self):
            self.sent = []

        async def send_json(self, payload):
            self.sent.append(payload)

    captured_segments = []

    async def cache_get(_conversation_id):
        return {'transcript_segments': ['existing'], 'started_at': True}

    async def update(_conversation, segments, _photos, _finished_at, _started_at):
        captured_segments.extend(segments)
        return SimpleNamespace(id='conversation-1'), segments, []

    websocket = WebSocket()
    processor, delivered, flushed = _transcript_processor_for_delivery(monkeypatch, websocket)
    processor.cache = SimpleNamespace(get=cache_get)
    processor._update_live_conversation = update

    await processor.process_loop()

    assert captured_segments[0].start == 0.0
    assert captured_segments[0].end == 0.5
    assert delivered == [True]
    assert flushed == ['conversation-1']


@pytest.mark.anyio
async def test_process_loop_dispatches_v2_batches_before_the_first_audio_guard():
    """Pre-audio segments/photos must reach `_process_v2_batches`, which has its own
    re-queue and photo-only-drain handling, instead of being silently dropped by the
    legacy `first_audio_byte_timestamp` guard running first."""
    calls = []

    async def fake_process_v2_batches(segments, photos, _diarized):
        calls.append((list(segments), list(photos)))

    call_count = 0

    async def wait(_seconds):
        nonlocal call_count
        call_count += 1
        if call_count >= 2:
            state.active = False
        return False

    async def no_op(*_args, **_kwargs):
        return None

    state = SimpleNamespace(
        active=True,
        capture_timeline_v2=True,
        first_audio_byte_timestamp=None,
        speaker_map_dirty=False,
        current_conversation_id='conversation-1',
    )
    host = SimpleNamespace(
        state=state,
        wait=wait,
        request=SimpleNamespace(uid='user-1'),
        speakers=SimpleNamespace(tasks=set(), drain=no_op),
    )
    processor = object.__new__(TranscriptProcessor)
    processor.host = host
    processor.segment_buffer = deque([{'id': 'segment-1', 'text': 'Hello', 'start': 0.0, 'end': 0.5}])
    processor.photo_buffer = deque(['photo-1'])
    processor._v2_retry_counts = {}
    processor._v2_legacy_fallback = deque()
    processor._v2_legacy_fallback_ids = set()
    processor._v2_retry_until = 0.0
    processor._v2_committed_ids = set()
    processor._v2_photos_committed = False
    processor._v2_photos_requeued = False
    processor._v2_photo_failures = 0
    processor._process_v2_batches = fake_process_v2_batches
    processor.flush_speaker_assignments = AsyncMock()

    await asyncio.wait_for(processor.process_loop(), timeout=1.0)

    assert calls == [([{'id': 'segment-1', 'text': 'Hello', 'start': 0.0, 'end': 0.5}], ['photo-1'])]


@pytest.mark.anyio
async def test_transcript_loop_still_flushes_speaker_assignments_when_the_client_socket_is_closed(monkeypatch):
    """A send after close must not kill the loop before its final speaker flush.

    Starlette answers a send on a closed socket with RuntimeError. That escaped the
    lifetime task, so the tail of `process_loop` never ran and the session's
    speaker -> person assignments were never written to the conversation.
    """

    class ClosedWebSocket:
        def __init__(self):
            self.attempts = 0

        async def send_json(self, _payload):
            self.attempts += 1
            raise RuntimeError(
                "Unexpected ASGI message 'websocket.send', after sending 'websocket.close' "
                'or response already completed.'
            )

    websocket = ClosedWebSocket()
    processor, delivered, flushed = _transcript_processor_for_delivery(monkeypatch, websocket)

    await processor.process_loop()

    assert websocket.attempts == 1
    assert flushed == ['conversation-1']
    # Nothing reached the client, so the live-transcription attempt is not a success.
    assert delivered == []
    assert processor.host.state.active is False


@pytest.mark.anyio
async def test_transcript_loop_emits_diarization_completion_after_terminal_flush(monkeypatch):
    import routers.listen.transcripts as transcripts_module
    from utils.product_telemetry import set_product_telemetry_client_for_tests

    websocket = SimpleNamespace(send_json=lambda _payload: _async_result(None))
    processor, _delivered, flushed = _transcript_processor_for_delivery(monkeypatch, websocket)
    processor.segment_buffer[0]['speaker_id'] = 2
    processor.host.recording_session_id = 'recording-1'
    telemetry = _ProductTelemetryClient()
    set_product_telemetry_client_for_tests(telemetry)
    source_events = _capture_product_event_inputs(monkeypatch, transcripts_module)

    await processor.process_loop()

    assert flushed == ['conversation-1']
    assert telemetry.events[0]['event'] == 'Diarization Completed'
    assert telemetry.events[0]['properties']['speaker_count'] == 1
    assert source_events[0]['properties']['recording_id'] == 'recording-1'
    assert source_events[0]['properties']['conversation_id'] == 'conversation-1'
    assert not {'recording_id', 'conversation_id'} & telemetry.events[0]['properties'].keys()


@pytest.mark.anyio
async def test_transcript_loop_attributes_diarization_completion_to_each_conversation(monkeypatch):
    import routers.listen.transcripts as transcripts_module
    from utils.product_telemetry import set_product_telemetry_client_for_tests

    websocket = SimpleNamespace(send_json=lambda _payload: _async_result(None))
    processor, _delivered, _flushed = _transcript_processor_for_delivery(monkeypatch, websocket)
    processor.host.recording_session_id = 'recording-1'
    telemetry = _ProductTelemetryClient()
    set_product_telemetry_client_for_tests(telemetry)
    source_events = _capture_product_event_inputs(monkeypatch, transcripts_module)
    processor.segment_buffer[0]['speaker_id'] = 2
    waits = 0
    updates = 0

    async def wait(_seconds):
        nonlocal waits
        waits += 1
        if waits == 2:
            processor.host.state.active = False
        return False

    async def update(_conversation, segments, _photos, _finished_at, _started_at):
        nonlocal updates
        updates += 1
        if updates == 1:
            processor.host.state.current_conversation_id = 'conversation-2'
            processor.segment_buffer.append(
                {'id': 'segment-2', 'text': 'World', 'start': 1.0, 'end': 1.5, 'speaker_id': 3}
            )
        return SimpleNamespace(id=f'conversation-{updates}'), segments, []

    processor.host.wait = wait
    processor._update_live_conversation = update

    await processor.process_loop()

    assert [
        event['properties']['conversation_id']
        for event in source_events
        if event.get('event') == 'Diarization Completed'
    ] == [
        'conversation-1',
        'conversation-2',
    ]
    assert [event['properties']['speaker_count'] for event in telemetry.events] == [1, 1]
    assert all(not {'recording_id', 'conversation_id'} & event['properties'].keys() for event in telemetry.events)


async def _async_result(value):
    return value


@pytest.mark.anyio
async def test_custom_stt_flush_meters_speech_in_isolated_lane(monkeypatch):
    """#7690: a custom-STT session's speech reaches the fair-use meter under
    the custom_stt lane and speech_seconds accounting — never transcription
    billing, and never a realtime-lane write that live enforcement would read."""
    import routers.listen.runtime as runtime_module

    recorded = []
    usage_calls = []
    monkeypatch.setattr(runtime_module, 'FAIR_USE_ENABLED', True)
    monkeypatch.setattr(
        runtime_module, 'record_speech_ms', lambda uid, ms, source='realtime': recorded.append((uid, ms, source))
    )

    def _record_usage(uid, **kwargs):
        if kwargs.get('transcription_seconds', 0):
            raise AssertionError('billed custom STT')
        assert kwargs.pop('idempotency_key') and kwargs.pop('recorded_at')
        usage_calls.append((uid, kwargs))

    monkeypatch.setattr(runtime_module, 'record_usage', _record_usage)

    runtime = object.__new__(ListenSessionRuntime)
    runtime.request = SimpleNamespace(uid='custom-stt-user')
    runtime.use_custom_stt = True
    runtime.persistence = _Persistence()
    runtime.state = SimpleNamespace(
        fair_use_track_dg_usage=False,
        dg_usage_ms_pending=0,
        last_usage_record_timestamp=123.0,
        words_transcribed_since_last_record=7,
        last_audio_received_time=124.0,
    )
    runtime.receiver = SimpleNamespace(vad_gate=SimpleNamespace(consume_speech_ms_delta=lambda: 4200))

    assert await runtime._flush_usage(final=False) == 0
    assert recorded == [('custom-stt-user', 4200, 'custom_stt')]
    assert usage_calls == [
        (
            'custom-stt-user',
            {
                'speech_seconds': 4,
                'usage_metadata': {'funding': 'custom', 'provider': 'unknown', 'source': 'listen'},
            },
        )
    ]

    # No speech delta → no meter write either.
    runtime.receiver = SimpleNamespace(vad_gate=SimpleNamespace(consume_speech_ms_delta=lambda: 0))
    assert await runtime._flush_usage(final=True) == 0
    assert recorded == [('custom-stt-user', 4200, 'custom_stt')]
    assert usage_calls == [
        (
            'custom-stt-user',
            {
                'speech_seconds': 4,
                'usage_metadata': {'funding': 'custom', 'provider': 'unknown', 'source': 'listen'},
            },
        )
    ]


@pytest.mark.anyio
async def test_flush_usage_meters_live_speech_seconds_exactly_once(monkeypatch):
    """BYOK live provider audio minutes come from the VAD speech delta consumed in
    _flush_usage: each flushed millimeter of speech reaches the counter once,
    and a zero delta (the periodic loop's next tick) emits nothing extra."""
    import routers.listen.runtime as runtime_module

    monkeypatch.setattr('utils.byok.get_byok_keys', lambda: {'deepgram': 'test-key'})

    metered = []
    speech_recorded = []
    monkeypatch.setattr(
        runtime_module,
        'record_live_stt_audio_seconds',
        lambda **kwargs: metered.append(kwargs),
    )
    monkeypatch.setattr(runtime_module, 'FAIR_USE_ENABLED', True)
    monkeypatch.setattr(
        runtime_module, 'record_speech_ms', lambda uid, ms, source='realtime': speech_recorded.append((uid, ms))
    )
    monkeypatch.setattr(runtime_module, 'record_usage', lambda *a, **k: None)

    runtime = object.__new__(ListenSessionRuntime)
    runtime.request = SimpleNamespace(uid='listen-user')
    runtime.use_custom_stt = False
    runtime.persistence = _Persistence()
    runtime.stt_service = STTService.soniox
    runtime.client_device_context = SimpleNamespace(platform='android')
    runtime.state = SimpleNamespace(
        fair_use_track_dg_usage=False,
        dg_usage_ms_pending=0,
        last_usage_record_timestamp=123.0,
        words_transcribed_since_last_record=0,
        last_audio_received_time=124.0,
    )
    deltas = iter([4200, 0])
    runtime.receiver = SimpleNamespace(vad_gate=SimpleNamespace(consume_speech_ms_delta=lambda: next(deltas)))

    await runtime._flush_usage(final=False)
    await runtime._flush_usage(final=True)

    assert metered == [
        {'provider': 'soniox', 'platform': 'android', 'seconds': 4.2},
    ]
    # Same single flush feeds the fair-use meter; the zero-delta final flush
    # writes neither metric nor fair-use speech.
    assert speech_recorded == [('listen-user', 4200)]


def _heartbeat_runtime(send_text):
    from starlette.websockets import WebSocketState

    runtime = object.__new__(ListenSessionRuntime)
    runtime.request = SimpleNamespace(
        websocket=SimpleNamespace(client_state=WebSocketState.CONNECTED, send_text=send_text)
    )
    runtime.state = SimpleNamespace(active=True, last_activity_time=None)
    return runtime


@pytest.mark.anyio
async def test_heartbeat_treats_gone_peer_as_disconnect_not_crash():
    """A client that vanishes between the state read and the keepalive write ends the
    session as a disconnect; the heartbeat must not raise out of its supervised task."""
    from fastapi.websockets import WebSocketDisconnect

    async def send_text(_payload):
        raise WebSocketDisconnect()

    runtime = _heartbeat_runtime(send_text)
    await runtime._heartbeat()

    assert runtime.state.active is False


@pytest.mark.anyio
async def test_heartbeat_stops_after_close_message_instead_of_crashing():
    """The ASGI server refuses a send once the close frame went out — same disconnect."""

    async def send_text(_payload):
        raise RuntimeError('Cannot call "send" once a close message has been sent.')

    runtime = _heartbeat_runtime(send_text)
    await runtime._heartbeat()

    assert runtime.state.active is False


@pytest.mark.anyio
async def test_quiet_final_billing_window_releases_shadow_hold_without_usage_write(monkeypatch):
    import routers.listen.runtime as runtime_module

    runtime = object.__new__(ListenSessionRuntime)
    runtime.request = SimpleNamespace(uid='synthetic')
    runtime.persistence = _Persistence()
    runtime.use_custom_stt = False
    runtime.state = SimpleNamespace(
        fair_use_track_dg_usage=False,
        dg_usage_ms_pending=0,
        last_usage_record_timestamp=123.0,
        last_audio_received_time=123.0,
        words_transcribed_since_last_record=0,
    )
    runtime.receiver = SimpleNamespace(vad_gate=None)
    runtime.allowance_operation = SimpleNamespace(closed=False, billed=MagicMock())
    monkeypatch.setattr(runtime_module, 'billable_transcription_seconds', lambda *a, **kw: 0)
    monkeypatch.setattr(runtime_module, 'live_usage_metadata', lambda _runtime: {})
    monkeypatch.setattr(runtime_module, 'ladder_enabled', lambda *_: False)
    usage = MagicMock()
    monkeypatch.setattr(runtime_module, 'record_usage', usage)

    assert await runtime._flush_usage(final=True) == 0
    assert runtime.allowance_operation.closed
    runtime.allowance_operation.billed.assert_called_once_with(0)
    usage.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize('route', ['cloud_tasks', 'queued', 'blocked_byok'])
@pytest.mark.parametrize('notify_failure', [False, True])
async def test_durable_finalization_also_notifies_capture_close_without_pusher_finalizer(
    monkeypatch, route, notify_failure
):
    monkeypatch.setenv('PUSHER_RECORD_CLOSE_NOTIFY_ENABLED', 'true')
    monkeypatch.setenv('PUSHER_RECORD_CLOSE_NOTIFY_ENABLED_SERVE_PERCENT', '100')
    fallback = MagicMock()
    monkeypatch.setattr(conversation_module, 'record_fallback', fallback)
    host = SimpleNamespace(
        request=SimpleNamespace(uid='synthetic'),
        client_kind='omi',
        request_conversation_processing=AsyncMock(),
        request_recording_close=AsyncMock(side_effect=OSError('private path') if notify_failure else None),
        persistence=SimpleNamespace(call=AsyncMock(return_value={'route': route})),
    )
    monkeypatch.setattr(conversation_module, 'get_byok_keys', lambda: None)
    controller = LiveConversationController(host)
    controller.on_conversation_processing_started = MagicMock()
    assert await controller.schedule_finalization('conversation-1')
    host.request_recording_close.assert_awaited_once_with('conversation-1')
    host.request_conversation_processing.assert_not_awaited()
    assert fallback.call_count == int(notify_failure)
    if notify_failure:
        assert fallback.call_args.kwargs['reason'] == 'unavailable'


@pytest.mark.anyio
@pytest.mark.parametrize(
    'usage,told',
    [
        ({'transcription_seconds': 10**9}, True),  # used up
        (ConnectionError('unreadable'), False),
        ({'transcription_seconds': -5}, False),  # not a balance anyone can trust
        ({'transcription_seconds': 0}, False),
    ],
)
async def test_connect_says_the_minutes_are_gone_only_when_the_balance_was_read(monkeypatch, usage, told):
    """Released macOS apps stop recording on this event, whatever it says is left."""
    import routers.listen.runtime as runtime_module
    import utils.listen_session_bootstrap as bootstrap_module
    import utils.subscription as subscription_module

    sent_events, notified = [], []
    plus = SimpleNamespace(plan=PlanType.plus, status='active')

    async def send_json(event):
        sent_events.append(event)

    async def notify(uid):
        notified.append(uid)

    async def persistence_call(function, *args, **_kwargs):
        return plus if function is runtime_module.user_db.get_user_valid_subscription else False

    def read_usage(*_args, **_kwargs):
        if isinstance(usage, Exception):
            raise usage
        return usage

    runtime = object.__new__(ListenSessionRuntime)
    runtime.request = ListenRequest(
        websocket=SimpleNamespace(client_state=WebSocketState.CONNECTED, send_json=send_json),
        uid='plus-user',
        language='en',
        source='desktop',
    )
    runtime.use_custom_stt = False
    runtime.state = SimpleNamespace(
        speaker_id_enabled=False, audio_ring_buffer=None, active=True, freemium_threshold_sent=False
    )
    runtime.persistence = SimpleNamespace(call=persistence_call)
    runtime.is_multi_channel = False
    runtime.has_speech_profile = False
    runtime._build_components = lambda: None

    monkeypatch.setattr(subscription_module, 'is_marketplace_reviewer', lambda _uid: False)
    monkeypatch.setattr(subscription_module, 'cloud_admission_enabled', lambda _uid: False)
    monkeypatch.setattr(subscription_module.credits, 'enabled', lambda: False)
    monkeypatch.setattr(subscription_module.users_db, 'is_byok_active', lambda _uid: False)
    monkeypatch.setattr(subscription_module.users_db, 'get_user_valid_subscription', lambda _uid, **_kwargs: plus)
    monkeypatch.setattr(subscription_module, 'get_monthly_usage_for_subscription', read_usage)
    monkeypatch.setattr(bootstrap_module, 'cloud_admission_upload_scope', lambda _uid, _new: None)
    monkeypatch.setattr(bootstrap_module.user_db, 'is_exists_user', lambda _uid: True)
    monkeypatch.setattr(bootstrap_module, 'get_user_transcription_preferences', lambda _uid: {})
    monkeypatch.setattr(bootstrap_module, 'FAIR_USE_ENABLED', False)
    monkeypatch.setattr(runtime_module, 'send_credit_limit_notification', notify)
    monkeypatch.setattr(
        runtime_module, 'get_stt_service_for_language', lambda _language, **_kwargs: ('test-stt', 'en', 'test-model')
    )
    monkeypatch.setattr(runtime_module, 'FAIR_USE_ENABLED', False)
    monkeypatch.setattr(runtime_module, 'should_load_speech_profile', lambda **_kwargs: False)
    monkeypatch.setattr(runtime_module, 'should_enable_speaker_identification', lambda **_kwargs: False)

    assert await runtime._bootstrap() is True

    assert [event['type'] for event in sent_events] == (['freemium_threshold_reached'] if told else [])
    assert notified == (['plus-user'] if told else [])
    # Not known is still not funded: only the claim that nothing is left is withheld.
    assert runtime.user_has_credits is (usage == {'transcription_seconds': 0})
    assert runtime.state.freemium_threshold_sent is told


@pytest.mark.parametrize('stored,current', [(None, False), (False, True), (True, False), (True, True), (False, False)])
def test_stamp_compares_persisted_mode_not_cached_startup(monkeypatch, stored, current):
    from database import users

    user = MagicMock()
    prefs = {} if stored is None else {'uses_custom_stt': stored}
    user.get.return_value.to_dict.return_value = {'transcription_preferences': prefs}
    db = MagicMock()
    db.collection.return_value.document.return_value = user
    monkeypatch.setattr(users, 'db', db)
    monkeypatch.setattr(users, 'invalidate', MagicMock())
    monkeypatch.setattr(users, 'get_or_fetch', MagicMock(side_effect=AssertionError('cached read')))
    users.set_user_custom_stt_usage('fixture', current)
    user.get.assert_called_once_with(field_paths=['transcription_preferences.uses_custom_stt'], retry=None, timeout=3)
    if stored is current:
        user.update.assert_not_called()
    else:
        data = user.update.call_args.args[0]
        assert data['transcription_preferences.uses_custom_stt'] is current
        assert (data['transcription_preferences.custom_stt_since'] is not None) is current


@pytest.mark.parametrize('exists', [True, False])
def test_public_preferences_keep_mobile_default(monkeypatch, exists):
    from database import users

    db = MagicMock()
    snapshot = db.collection.return_value.document.return_value.get.return_value
    snapshot.exists = exists
    snapshot.to_dict.return_value = {}
    monkeypatch.setattr(users, 'db', db)
    monkeypatch.setattr(users, 'get_or_fetch', lambda policy, uid, fetch: fetch())
    assert users.get_user_transcription_preferences('fixture')['uses_custom_stt'] is False
