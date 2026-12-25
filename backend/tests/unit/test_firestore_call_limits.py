"""A Firestore call given a limit ends at that limit (database/firestore_retry.py).

The client is the real SDK, pointed at a local TCP server that accepts and never answers.
"""

import asyncio
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from google.api_core import exceptions
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from starlette.websockets import WebSocketState

from database import _client, conversation_merge_jobs, omi_flags, rpc_deadline
from database.firestore_retry import FIRESTORE_NO_RETRY, within
from routers.listen import persistence, runtime as runtime_module
from routers.listen.contracts import ListenRequest
from tests.unit.test_listen_runtime_regressions import _deletion_teardown_runtime
from tests.unit.utils.test_listen_pusher_session import make_session
from utils import executors
from utils.sync import live_cap_staging

LIMIT = 0.4
SLACK = 1.5


@pytest.fixture
def silent_firestore(monkeypatch):
    server = socket.create_server(('127.0.0.1', 0))
    accepted = []

    def accept():
        while True:
            try:
                accepted.append(server.accept()[0])
            except OSError:
                return

    threading.Thread(target=accept, daemon=True).start()
    monkeypatch.setenv('FIRESTORE_EMULATOR_HOST', '127.0.0.1:%d' % server.getsockname()[1])
    client = firestore.Client(project='synthetic', credentials=AnonymousCredentials())
    try:
        yield client
    finally:
        client.close()
        server.close()
        for connection in accepted:
            connection.close()


def ends_in_time(call):
    """Run ``call`` in a thread so a regression fails here instead of hanging for five minutes."""
    outcome = []

    def run():
        try:
            outcome.append(call())
        except Exception as error:
            outcome.append(error)

    worker = threading.Thread(target=run, daemon=True)
    started = time.monotonic()
    worker.start()
    worker.join(LIMIT + SLACK)
    assert outcome, 'still retrying after its limit'
    assert isinstance(outcome[0], (exceptions.GoogleAPIError, TimeoutError))
    return time.monotonic() - started


@pytest.mark.parametrize('method', ['get', 'get_all', 'stream', 'count', 'set'])
def test_within_ends_every_kind_of_call(silent_firestore, method):
    client, rows = silent_firestore, silent_firestore.collection('rows')
    ends_in_time(
        {
            'get': lambda: rows.document('one').get(**within(LIMIT)),
            'get_all': lambda: list(client.get_all([rows.document('one')], **within(LIMIT))),
            'stream': lambda: list(rows.limit(1).stream(**within(LIMIT))),
            'count': lambda: rows.count().get(**within(LIMIT)),
            'set': lambda: rows.document('one').set({'a': 1}, **within(LIMIT, write=True)),
        }[method]
    )


def test_the_sdk_default_keeps_retrying_after_the_timeout(silent_firestore):
    """The behaviour the helper exists for."""
    finished = threading.Event()

    def read():
        try:
            silent_firestore.collection('rows').document('one').get(timeout=LIMIT)
        except Exception:
            pass
        finished.set()

    threading.Thread(target=read, daemon=True).start()
    assert not finished.wait(LIMIT * 5)


def test_late_audio_waits_no_longer_than_its_limit(silent_firestore, monkeypatch):
    """The reads that held a late piece of audio: a merged source, a held fragment, the flag store."""
    short = lambda seconds, **options: within(min(seconds, LIMIT), **options)
    for module in (conversation_merge_jobs, live_cap_staging, omi_flags):
        monkeypatch.setattr(module, 'within', short)
    ends_in_time(lambda: conversation_merge_jobs.merged_away('uid', 'one', firestore_client=silent_firestore))
    ends_in_time(lambda: live_cap_staging.cleanup('uid', silent_firestore.collection('holds').document('one')))
    ends_in_time(lambda: omi_flags.read_version(silent_firestore))


def _scripted(outcomes):
    """The SDK's own GAPIC wrapper (timeout and retry handling) around a scripted RPC."""
    from google.api_core import gapic_v1

    seen = []

    def rpc(request, timeout=None, **_):
        seen.append(timeout)
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    return gapic_v1.method.wrap_method(rpc), seen


def test_a_brief_failure_still_recovers_inside_the_limit():
    call, seen = _scripted([exceptions.ServiceUnavailable('blip'), 'row'])
    assert call(None, **within(5)) == 'row'
    assert len(seen) == 2 and 0 < seen[1] < seen[0] <= 5


def test_a_write_that_may_have_landed_is_not_sent_again():
    call, seen = _scripted([exceptions.DeadlineExceeded('unknown outcome'), 'ok'])
    with pytest.raises(exceptions.DeadlineExceeded):
        call(None, **within(5, write=True))
    assert len(seen) == 1


def test_a_closing_scope_limits_calls_without_a_timeout_and_keeps_their_retries():
    seen = []
    api = SimpleNamespace(get_document=lambda **kwargs: seen.append(kwargs))
    rpc_deadline.bind_firestore_client(SimpleNamespace(_firestore_api=api))
    with rpc_deadline.rpc_deadline(rpc_deadline.now() + 5, retry=True):
        api.get_document()
        api.get_document(timeout=1)
        api.get_document(retry=FIRESTORE_NO_RETRY)
        with rpc_deadline.rpc_deadline(rpc_deadline.now() + 60):
            api.get_document()  # A strict scope inside stays strict, and cannot extend the limit.
    assert seen[0]['timeout'] <= 5 and seen[0]['retry']._predicate(exceptions.ServiceUnavailable('blip'))
    assert seen[1]['timeout'] == seen[1]['retry'].timeout == 1
    assert seen[2]['retry'] is FIRESTORE_NO_RETRY and seen[2]['timeout'] <= 5
    assert seen[3]['retry'] is None and seen[3]['timeout'] <= 5


class HealthyPusher:
    def __init__(self):
        self.frames = []

    async def send(self, frame):
        self.frames.append(bytes(frame))

    async def close(self, code=1000):
        self.frames.append(code)


def closing_runtime(monkeypatch, pusher_ws, firestore_client=None):
    """The real teardown, storage boundary and pusher session. Firestore answers unless a client is given."""
    monkeypatch.setattr(persistence, 'CLOSING_STORAGE_SECONDS', LIMIT)
    monkeypatch.setattr(runtime_module.user_db, 'get_user_deletion_wipe_status', lambda uid: None)
    row = {'id': 'conv-1', 'source': 'desktop', 'transcript_segments': [{'text': 'stored'}]}

    def get_conversation(uid, conversation_id, **_):
        if firestore_client is not None:
            return firestore_client.collection('conversations').document(conversation_id).get().to_dict()
        return row

    monkeypatch.setattr(runtime_module.conversations_db, 'get_conversation', get_conversation)
    monkeypatch.setattr(runtime_module.redis_db, 'get_in_progress_conversation_id', lambda uid: None)
    if firestore_client is not None:
        monkeypatch.setattr(_client, '_firestore_client', firestore_client)
    request = ListenRequest(websocket=SimpleNamespace(client_state=WebSocketState.DISCONNECTED), uid='synthetic')
    runtime = _deletion_teardown_runtime(request, None)
    runtime.persistence = persistence.ListenPersistence()
    runtime.state.close_code = 1000
    runtime._record_session_transcript_outcome = lambda: None
    session = make_session(
        ws=pusher_ws,
        active_ref={'active': True},
        config_overrides={'max_audio_buffer_size': 1 << 20, 'max_segment_buffer_size': 100},
    )
    runtime.pusher_close = session.close
    runtime.conversations.process_conversation = AsyncMock(side_effect=session.request_conversation_processing)
    return runtime, session


@pytest.mark.asyncio
@pytest.mark.parametrize('firestore_silent', [False, True])
async def test_ending_a_live_session_is_bounded_when_firestore_goes_silent(
    firestore_silent, silent_firestore, monkeypatch
):
    pusher = HealthyPusher()
    runtime, session = closing_runtime(monkeypatch, pusher, silent_firestore if firestore_silent else None)
    await session.connect()
    session.audio_bytes_send(b'\1\0' * 100, received_at=1.0)
    started = time.monotonic()
    await asyncio.wait_for(runtime._teardown(), 20)
    assert time.monotonic() - started < 3
    # The conversation is asked for whenever Firestore answers; the pusher always gets its audio and its close.
    assert runtime.conversations.process_conversation.await_count == (0 if firestore_silent else 1)
    assert pusher.frames[-1] == 1000 and any(b'\1\0' * 100 in frame for frame in pusher.frames[:-1])


@pytest.fixture
def busy_workers(monkeypatch):
    """Both pools used while a session ends have one worker, and it is busy until ``release``."""
    release = threading.Event()
    pools = {name: ThreadPoolExecutor(max_workers=1) for name in ('db_executor', 'storage_executor')}
    monkeypatch.setattr(persistence, 'db_executor', pools['db_executor'])
    monkeypatch.setattr(runtime_module, 'storage_executor', pools['storage_executor'])
    for pool in pools.values():
        pool.submit(release.wait)
    yield SimpleNamespace(release=release, **pools)
    release.set()
    for pool in pools.values():
        pool.shutdown(wait=True)


@pytest.mark.asyncio
@pytest.mark.parametrize('busy', [('db_executor',), ('storage_executor',), ('db_executor', 'storage_executor')])
async def test_ending_a_live_session_is_bounded_when_every_worker_is_busy(busy, busy_workers, monkeypatch):
    if 'db_executor' not in busy:
        monkeypatch.setattr(persistence, 'db_executor', executors.db_executor)
    if 'storage_executor' not in busy:
        monkeypatch.setattr(runtime_module, 'storage_executor', executors.storage_executor)
    pusher = HealthyPusher()
    runtime, session = closing_runtime(monkeypatch, pusher)
    fence = Mock(return_value=None)
    monkeypatch.setattr(runtime_module.user_db, 'get_user_deletion_wipe_status', fence)
    await session.connect()
    started = time.monotonic()
    await asyncio.wait_for(runtime._teardown(), 10)
    assert time.monotonic() - started < LIMIT + SLACK
    assert pusher.frames[-1] == 1000
    # An unanswered deletion check blocks every write for the owner, also once the workers are free again.
    checked = 'db_executor' not in busy
    assert runtime.request.owner_persistence_blocked.is_set() is not checked
    assert runtime.conversations.process_conversation.await_count == int(checked)
    assert runtime._flush_usage.await_count == int(checked)
    busy_workers.release.set()
    for pool in (busy_workers.db_executor, busy_workers.storage_executor):
        await asyncio.wrap_future(pool.submit(lambda: None))
    assert fence.call_count == int(checked)
    runtime.parity_capture.persist.assert_not_called()


@pytest.mark.asyncio
async def test_a_step_waiting_for_a_worker_never_runs_after_its_limit(busy_workers, monkeypatch):
    monkeypatch.setattr(persistence, 'CLOSING_STORAGE_SECONDS', 0.2)
    ran = Mock(__name__='write')
    persistence.limit_closing_storage()
    store = persistence.ListenPersistence()
    started = time.monotonic()
    with pytest.raises(rpc_deadline.RpcDeadlineExceeded):
        await store.call(ran)
    with pytest.raises(rpc_deadline.RpcDeadlineExceeded):
        await store.call(ran)  # The first wait spent the shared limit.
    assert time.monotonic() - started < 1
    busy_workers.release.set()
    await asyncio.wrap_future(busy_workers.db_executor.submit(lambda: None))
    ran.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('cancelled', [False, True])
async def test_a_write_that_already_runs_is_not_cut_short(cancelled, monkeypatch):
    monkeypatch.setattr(persistence, 'CLOSING_STORAGE_SECONDS', 0.1)
    running, written = threading.Event(), threading.Event()

    def write():
        running.set()
        time.sleep(0.4)
        written.set()
        return 'stored'

    persistence.limit_closing_storage()
    call = asyncio.create_task(persistence.ListenPersistence().call(write))
    await asyncio.to_thread(running.wait, 5)
    if cancelled:
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call
        assert await asyncio.to_thread(written.wait, 5)
    else:
        assert await asyncio.wait_for(call, 5) == 'stored' and written.is_set()


@pytest.mark.asyncio
async def test_steps_running_together_spend_the_limit_once(monkeypatch):
    monkeypatch.setattr(persistence, 'CLOSING_STORAGE_SECONDS', 1.0)
    persistence.limit_closing_storage()
    store = persistence.ListenPersistence()
    await asyncio.gather(*(store.call(time.sleep, 0.3) for _ in range(4)))
    assert 0.3 < await store.call(rpc_deadline.remaining) <= 0.7


@pytest.mark.asyncio
async def test_closing_steps_share_one_limit_and_leave_the_transcript_loop_alone(monkeypatch):
    """Words still being saved while the session ends must not be given up on sooner."""
    monkeypatch.setattr(persistence, 'CLOSING_STORAGE_SECONDS', 0.3)
    store, closing = persistence.ListenPersistence(), asyncio.Event()

    async def transcript_loop():
        await closing.wait()
        return await store.call(rpc_deadline.remaining)

    loop_task = asyncio.create_task(transcript_loop())
    await asyncio.sleep(0)
    persistence.limit_closing_storage()
    closing.set()
    assert await loop_task is None
    first = await store.call(rpc_deadline.remaining)
    await store.call(time.sleep, 0.2)
    assert 0.2 < first <= 0.3 and await store.call(rpc_deadline.remaining) <= 0.1
    await store.call(time.sleep, 0.15)
    with pytest.raises(rpc_deadline.RpcDeadlineExceeded):
        await store.call(rpc_deadline.remaining)


@pytest.mark.asyncio
async def test_a_failed_usage_write_does_not_skip_the_rest_of_the_close():
    request = ListenRequest(websocket=SimpleNamespace(client_state=WebSocketState.DISCONNECTED), uid='synthetic')

    async def call(function, *args, **kwargs):
        return False if function.__name__ == '_account_deletion_blocks_owner_persistence' else None

    runtime = _deletion_teardown_runtime(request, call)
    runtime._record_session_transcript_outcome = lambda: None
    runtime._flush_usage.side_effect = exceptions.RetryError('Timeout exceeded', None)
    runtime.pusher_close = AsyncMock()
    await runtime._teardown()
    runtime.pusher_close.assert_awaited_once()
    runtime.receiver.clear.assert_called_once()
