"""A Firestore call given a limit ends at that limit (database/firestore_retry.py).

The client is the real SDK, pointed at a local TCP server that accepts and never answers.
"""

import ast
import asyncio
import re
import socket
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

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
from tests.unit.test_quiet_peer_limits import _pusher_session, _supplier, fill, silent_peer
from utils import listen_pusher_session
from utils.stt import soniox
from utils.sync import live_cap_staging

BACKEND = Path(__file__).resolve().parents[2]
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


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'silent',
    [{'supplier'}, {'pusher'}, {'firestore'}, {'supplier', 'pusher', 'firestore'}],
    ids=lambda peers: '+'.join(sorted(peers)),
)
async def test_ending_a_live_session_is_bounded_when_peers_go_silent(silent, silent_firestore, monkeypatch):
    """The supplier's tail drain, then the real runtime teardown, storage boundary and pusher session."""
    monkeypatch.setattr(soniox, 'PROVIDER_SEND_DRAIN_SECONDS', LIMIT)
    monkeypatch.setattr(soniox, 'PROVIDER_CLOSE_SECONDS', LIMIT)
    monkeypatch.setattr(listen_pusher_session, 'PUSHER_SEND_SECONDS', LIMIT)
    monkeypatch.setattr(listen_pusher_session, 'PUSHER_CLOSE_SECONDS', LIMIT)
    monkeypatch.setattr(persistence, 'CLOSING_STORAGE_SECONDS', LIMIT)
    monkeypatch.setattr(_client, '_firestore_client', silent_firestore)
    monkeypatch.setattr(runtime_module.user_db, 'get_user_deletion_wipe_status', lambda uid: None)
    row = {'id': 'conv-1', 'source': 'desktop', 'transcript_segments': [{'text': 'stored'}]}

    def get_conversation(uid, conversation_id, **_):
        if 'firestore' in silent:
            return silent_firestore.collection('conversations').document(conversation_id).get().to_dict()
        return row

    monkeypatch.setattr(runtime_module.conversations_db, 'get_conversation', get_conversation)
    monkeypatch.setattr(runtime_module.redis_db, 'get_in_progress_conversation_id', lambda uid: None)

    async with silent_peer() as connect:
        request = ListenRequest(websocket=SimpleNamespace(client_state=WebSocketState.DISCONNECTED), uid='synthetic')
        runtime = _deletion_teardown_runtime(request, None)
        runtime.persistence = persistence.ListenPersistence()
        runtime.state.close_code = 1000
        runtime._record_session_transcript_outcome = lambda: None
        relayed = []

        class Healthy:
            async def send(self, frame):
                relayed.append(bytes(frame))

            async def close(self, code=1000):
                relayed.append(code)

        pusher_ws = await connect() if 'pusher' in silent else Healthy()
        session = _pusher_session(pusher_ws, {'active': True})
        await session.connect()
        if 'pusher' in silent:
            await fill(pusher_ws)
        session.audio_bytes_send(b'\1\0' * 100, received_at=1.0)
        runtime.pusher_close = session.close
        runtime.conversations.process_conversation = AsyncMock(side_effect=session.request_conversation_processing)

        async def end_session():
            if 'supplier' in silent:
                supplier_ws = await connect()
                await fill(supplier_ws)
                supplier = _supplier('soniox', supplier_ws, [])
                supplier.send(b'\1\0' * 1600)
                await asyncio.sleep(0)
                await supplier.drain_and_close()
            await runtime._teardown()

        started = time.monotonic()
        await asyncio.wait_for(end_session(), 20)
        assert time.monotonic() - started < 6
        # The conversation is asked for whenever Firestore answers; the pusher is always released.
        assert runtime.conversations.process_conversation.await_count == (0 if 'firestore' in silent else 1)
        if 'pusher' in silent:
            await asyncio.wait_for(pusher_ws.wait_closed(), 1)
            assert sum(len(run.data) for run in session.audio_runs) == 200
        else:
            assert relayed[-1] == 1000 and any(b'\1\0' * 100 in frame for frame in relayed[:-1])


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
    assert await store.call(rpc_deadline.remaining) <= 0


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


_NOT_FIRESTORE = {
    'utils/observability/sync_phases.py',  # An in-process queue.
    'utils/other/storage.py',  # Cloud Storage.
    'utils/other/list_budget.py',  # A fallback for test fakes; the real call above it passes FIRESTORE_NO_RETRY.
}
_NO_ARGUMENT = {'get', 'stream', 'delete', 'commit'}  # With a positional argument these are HTTP calls (a URL).
_WITH_ARGUMENT = {'get_all', 'set', 'update', 'create'}


def _is_firestore_shaped(call):
    if not isinstance(call.func, ast.Attribute):
        return False
    return call.func.attr in _WITH_ARGUMENT or (
        call.func.attr in _NO_ARGUMENT and (not call.args or 'transaction' in ast.unparse(call.func.value))
    )


def _may_limit_a_call(source):
    """Cheap filter before parsing: a ``timeout=`` directly inside one of the calls above."""
    names = tuple('.' + name for name in _NO_ARGUMENT | _WITH_ARGUMENT)
    for match in re.finditer(r'\btimeout=', source):
        position, depth = match.start(), 1
        while depth and position:
            position -= 1
            depth += {')': 1, '(': -1}.get(source[position], 0)
        if source[max(0, position - 20) : position].endswith(names):
            return True
    return False


# Left out: paging/ ships without database/, and scripts/ are run by hand.
@pytest.mark.parametrize('part', range(4))
@pytest.mark.parametrize(
    'root', ['config', 'database', 'jobs', 'llm_gateway', 'pusher', 'routers', 'services', 'utils']
)
def test_no_firestore_call_has_a_timeout_that_its_retries_can_outlast(root, part):
    outlasting = []
    for path in sorted((BACKEND / root).rglob('*.py'))[part::4]:
        source = path.read_text()
        if str(path.relative_to(BACKEND)) in _NOT_FIRESTORE or not _may_limit_a_call(source):
            continue
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Call) and _is_firestore_shaped(node):
                names = {keyword.arg for keyword in node.keywords}
                if 'timeout' in names and 'retry' not in names:
                    outlasting.append(f'{path.relative_to(BACKEND)}:{node.lineno}')
    assert outlasting == [], 'use **within(seconds) from database.firestore_retry'
