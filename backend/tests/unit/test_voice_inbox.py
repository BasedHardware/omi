"""Lead Agent selection, the agent-facing voice inbox, and signed webhook delivery."""

import asyncio
import contextlib
import hashlib
import hmac
import io
import json
import os
import pathlib
import socket
import subprocess
import threading
import urllib.error
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import FailedPrecondition, NotFound
from prometheus_client import REGISTRY
from redis.exceptions import TimeoutError as RedisTimeoutError

import database.button_agents as button_agents_db
import database.lead_agent as lead_agent_db
import database.mcp_api_key as mcp_api_key_db
import database.voice_inbox as voice_inbox_db
import dependencies
from database import voice_chat_wake
from routers import api_key_management, voice_inbox as routes
from tests.support.direct_account_writes import direct_account_writes  # noqa: F401
from tests.unit.fixtures.generic_firestore_fake import FakeDocumentReference, FakeFirestore, FakeQuery
from utils import http_client, voice_inbox, webhook_delivery, webhooks
from utils.enrichment import admission
from utils.other import endpoints as auth_endpoints
from utils.voice_inbox_guide import CHAT_LISTENER, HOOK_SCRIPT, LONG_POLL_LISTENER, VOICE_INBOX_GUIDE

UID = 'user-a'
KEY = 'key-1'
OTHER_KEY = 'key-2'
FOREIGN_KEY = 'key-foreign'


class _Document(FakeDocumentReference):
    def get(self, field_paths=None, transaction=None, **_options):
        snapshot = super().get()
        snapshot.update_time = snapshot.to_dict()  # The row itself stands in for its version.
        return snapshot

    def update(self, patch, option=None):
        if self.path not in self._db.docs:
            raise NotFound('missing document')
        if option is not None and option != self._db.docs[self.path]:
            raise FailedPrecondition('document changed since it was read')
        for dotted, value in patch.items():
            *parents, leaf = dotted.split('.')
            target = self._db.docs[self.path]
            for parent in parents:
                target = target.setdefault(parent, {})
            target[leaf] = value


class _Query(FakeQuery):
    """Adds newest-first ordering, projection-tolerant reads and dotted updates."""

    def document(self, document_id):
        return _Document(f'{self._collection_path}/{document_id}', self._db)

    def where(self, *args, **kwargs):
        return self._as_query(super().where(*args, **kwargs))

    def order_by(self, field, direction=None):
        assert (field, direction) == ('created_at', 'DESCENDING')
        return self._as_query(super().order_by(field))

    def limit(self, count):
        return self._as_query(super().limit(count))

    def stream(self, **_options):
        if not self._order_field:
            return super().stream()
        rows = FakeQuery(self._db, self._collection_path, self._filters, None, self._order_field).stream()
        page = rows[::-1][: self._limit_count]
        self._db.rows_read += len(page)
        for snapshot in page:
            snapshot.update_time = snapshot.to_dict()  # The row itself stands in for its version.
        self._db.after_read()
        return page

    def _as_query(self, query):
        return _Query(self._db, query._collection_path, query._filters, query._limit_count, query._order_field)


class _Firestore(FakeFirestore):
    rows_read = 0

    def after_read(self):
        pass

    def write_option(self, *, last_update_time):
        return last_update_time

    def collection(self, path):
        return _Query(self, path)


_Document.collection = lambda self, name: _Query(self._db, f'{self.path}/{name}')


def _key_doc(key_id, uid=UID, name='Hermes (Omi app)'):
    return {
        'id': key_id,
        'user_id': uid,
        'name': name,
        'hashed_key': 'a' * 64,
        'key_prefix': 'omi_mcp_abcd...1234',
        'created_at': datetime(2026, 12, 20, tzinfo=timezone.utc),
        'app_id': 'mcp-api',
    }


@pytest.fixture
def db(monkeypatch, direct_account_writes):  # noqa: F811
    fake = _Firestore(
        {
            f'users/{UID}': {'language': 'en'},
            f'mcp_api_keys/{KEY}': _key_doc(KEY),
            f'mcp_api_keys/{OTHER_KEY}': _key_doc(OTHER_KEY, name='Codex'),
            f'mcp_api_keys/{FOREIGN_KEY}': _key_doc(FOREIGN_KEY, uid='user-b'),
        }
    )
    for module in (button_agents_db, lead_agent_db, voice_inbox_db, mcp_api_key_db):
        monkeypatch.setattr(module, 'get_firestore_client', lambda: fake)
    return fake


def _add_prompt(db, message_id, *, key_id=KEY, age_seconds=10, status='pending', **extra):
    db.docs[f'users/{UID}/messages/{message_id}'] = {
        'id': message_id,
        'text': f'text {message_id}',
        'created_at': datetime.now(timezone.utc) - timedelta(seconds=age_seconds),
        'sender': 'human',
        'routed_to_agent_key_id': key_id,
        'delivery_status': status,
        **extra,
    }


@pytest.fixture
def public_dns(monkeypatch):
    answers = {'agent.example.com': ['93.184.216.34']}

    def getaddrinfo(host, *_args, **_kwargs):
        try:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, 0)) for ip in answers.get(host, [host])]
        except KeyError:
            raise socket.gaierror('unknown host')

    monkeypatch.setattr(http_client.socket, 'getaddrinfo', getaddrinfo)
    return answers


@pytest.fixture
def agent_key():
    return {'key_id': KEY, 'scopes': ['chat.read']}


@pytest.fixture
def client(db, public_dns, agent_key, monkeypatch):
    app = FastAPI()
    app.include_router(routes.router)
    app.include_router(api_key_management.mcp_router)
    app.dependency_overrides[auth_endpoints.get_current_user_uid] = lambda: UID
    app.dependency_overrides[dependencies.get_current_user_id] = lambda: UID

    def verified_auth():
        return dependencies.ApiKeyAuth(UID, agent_key['scopes'], 'mcp-api', agent_key['key_id'])

    app.dependency_overrides[dependencies.get_mcp_api_key_auth] = verified_auth
    monkeypatch.setattr(routes, 'get_mcp_api_key_auth', AsyncMock(side_effect=lambda *_: verified_auth()))
    monkeypatch.setattr(dependencies, '_check_api_key_rate_limit_async', AsyncMock())
    app.state.connected = []
    monkeypatch.setattr(routes, 'agent_connected', lambda *who: app.state.connected.append(who))
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def webhook_server(monkeypatch):
    """Record requests at the transport, below URL checks and address pinning."""
    server = type('Server', (), {'requests': [], 'statuses': []})()

    async def respond(request):
        server.requests.append(request)
        return httpx.Response(server.statuses.pop(0) if server.statuses else 200)

    monkeypatch.setattr(
        voice_inbox, 'get_pinned_delivery_client', lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond))
    )
    monkeypatch.setattr(http_client, '_webhook_circuit_breakers', {})
    return server


def _configure_webhook(client):
    response = client.put(
        '/v1/mcp/voice-inbox/config', json={'mode': 'webhook', 'webhook_url': 'https://agent.example.com/omi'}
    )
    assert response.status_code == 200, response.text
    return response.json()


def _assert_signed(request, secret):
    parts = dict(part.split('=', 1) for part in request.headers['X-Omi-Signature'].split(','))
    assert parts['t'] == request.headers['X-Omi-Timestamp']
    signed = parts['t'].encode() + b'.' + request.content
    assert parts['v1'] == hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()


# --- URL checks and signature ---------------------------------------------------------------------


@pytest.mark.parametrize(
    'url',
    [
        '',
        'http://agent.example.com/omi',
        'ftp://agent.example.com',
        'https://',
        'https://localhost/omi',
        'https://127.0.0.1/omi',
        'https://169.254.169.254/latest/meta-data',
        'https://10.0.0.1',
        'https://[::1]/omi',
        'https://[::ffff:10.0.0.1]/omi',
        'https://0.0.0.0',
        'https://224.0.0.1',
        'https://100.64.0.1',
        'https://user:pass@agent.example.com/omi',
        'https://agent.example.com:notaport/omi',
        'https://split.example.com/omi',
    ],
)
def test_unsafe_webhook_urls_are_rejected(client, db, public_dns, url):
    public_dns['localhost'] = ['127.0.0.1']
    public_dns['split.example.com'] = ['93.184.216.34', '10.0.0.8']
    with pytest.raises(http_client.UnsafeWebhookURLError):
        voice_inbox.assert_webhook_url_allowed(url)
    response = client.put('/v1/mcp/voice-inbox/config', json={'mode': 'webhook', 'webhook_url': url})
    assert response.status_code == 400
    assert '10.0.0' not in response.text
    assert 'voice_inbox' not in db.docs[f'mcp_api_keys/{KEY}']


def test_public_https_url_is_allowed(public_dns):
    voice_inbox.assert_webhook_url_allowed('https://agent.example.com:8443/omi?tenant=1')


def test_signature_matches_a_known_vector():
    assert voice_inbox.sign_webhook('whsec_test', 1700000000, b'{"a":1}') == (
        't=1700000000,v1=' + hmac.new(b'whsec_test', b'1700000000.{"a":1}', hashlib.sha256).hexdigest()
    )


# --- Lead agent selection -------------------------------------------------------------------------


def _lead_id(client):
    return client.get('/v1/users/lead-agent').json()['lead_agent_key_id']


def test_lead_agent_must_be_the_users_own_key(client, db):
    assert _lead_id(client) is None
    for key_id in ('missing', FOREIGN_KEY):
        assert client.put('/v1/users/lead-agent', json={'key_id': key_id}).status_code == 404
    assert 'lead_agent_key_id' not in db.docs[f'users/{UID}']

    assert client.put('/v1/users/lead-agent', json={'key_id': KEY}).json()['lead_agent_key_id'] == KEY
    assert _lead_id(client) == KEY
    assert db.docs[f'users/{UID}']['language'] == 'en'

    assert client.put('/v1/users/lead-agent', json={'key_id': None}).json()['lead_agent_key_id'] is None
    assert _lead_id(client) is None


def test_deleting_a_key_unsets_it_as_lead_agent_only(client, db, monkeypatch):
    monkeypatch.setattr(mcp_api_key_db.redis_db, 'delete_cached_mcp_api_key_strict', lambda _hash: True)
    monkeypatch.setattr(mcp_api_key_db, '_delete_mcp_memory_grant', lambda *_a, **_k: None)
    client.put('/v1/users/lead-agent', json={'key_id': KEY})

    assert client.delete(f'/v1/mcp/keys/{OTHER_KEY}').status_code == 204
    assert db.docs[f'users/{UID}']['lead_agent_key_id'] == KEY
    assert client.delete(f'/v1/mcp/keys/{KEY}').status_code == 204
    assert _lead_id(client) is None


def test_lead_agent_pointing_at_a_deleted_key_reads_as_unset(client, db):
    db.docs[f'users/{UID}']['lead_agent_key_id'] = 'gone'
    assert _lead_id(client) is None
    assert voice_inbox.resolve_lead_agent(UID) is None


def test_an_agent_that_cannot_listen_is_refused_as_lead_agent(client, db):
    db.docs[f'mcp_api_keys/{KEY}']['name'] = 'Instinct (Omi app)'
    refused = client.put('/v1/users/lead-agent', json={'key_id': KEY})
    assert refused.status_code == 400
    assert refused.json()['detail'] == 'This agent does not support pendant voice control yet'
    assert 'lead_agent_key_id' not in db.docs[f'users/{UID}']


@pytest.mark.parametrize(
    'name', ['Hermes (Omi app)', 'OpenClaw (Omi app)', 'Grok Bot (Omi app)', 'My Bot (Omi app)', 'Codex']
)
def test_agents_that_can_listen_are_accepted_as_lead_agent(client, db, name):
    db.docs[f'mcp_api_keys/{KEY}']['name'] = name
    accepted = client.put('/v1/users/lead-agent', json={'key_id': KEY})
    assert accepted.json()['lead_agent_key_id'] == KEY
    assert voice_inbox.resolve_lead_agent(UID).key_id == KEY


def test_a_lead_agent_that_cannot_listen_reads_as_unset(client, db):
    db.docs[f'users/{UID}']['lead_agent_key_id'] = KEY
    db.docs[f'mcp_api_keys/{KEY}']['name'] = 'Instinct (Omi app)'
    assert voice_inbox.resolve_lead_agent(UID) is None
    assert _lead_id(client) is None


def test_resolved_agent_uses_the_display_name(db):
    db.docs[f'users/{UID}']['lead_agent_key_id'] = KEY
    assert voice_inbox.resolve_lead_agent(UID) == voice_inbox.LeadAgent(key_id=KEY, name='Hermes')


# --- Agent endpoints ------------------------------------------------------------------------------


def test_guide_is_public_markdown_with_a_listener_that_compiles(db):
    app = FastAPI()
    app.include_router(routes.router)
    response = TestClient(app).get('/v1/mcp/voice-inbox/guide')
    assert response.status_code == 200
    assert response.headers['content-type'] == 'text/markdown; charset=utf-8'
    assert LONG_POLL_LISTENER in response.text
    compile(LONG_POLL_LISTENER, 'omi_listener.py', 'exec')


def test_guide_asks_for_a_reply_that_quotes_the_received_test():
    test_section = VOICE_INBOX_GUIDE.split('## 4. Test it')[1].split('## Security')[0]
    assert 'curl -X POST https://api.omi.me/v1/mcp/voice-inbox/test' in test_section
    assert 'Use `POST`, not `GET`' in test_section
    assert '`"ok": true` only means Omi sent the test' in test_section
    assert 'reply to the user in your own chat and quote what it received' in test_section
    assert '`"is_lead_agent": false` and a `next_step`' in test_section
    lead_section = VOICE_INBOX_GUIDE.split('## 3. ')[1].split('## 4. ')[0]
    assert 'do not say setup is done before `is_lead_agent` is `true`' in lead_section


def test_example_listener_passes_the_self_test_to_its_handler(monkeypatch):
    class Stop(BaseException):
        pass

    commands = []

    def run(command, check):
        commands.append(command)
        raise Stop

    monkeypatch.setenv('OMI_API_KEY', 'omi_mcp_test')
    wake = json.dumps({'cursor': '1-0', 'message_ids': ['test_123']}).encode()
    monkeypatch.setattr('urllib.request.urlopen', lambda *_a, **_k: io.BytesIO(wake))
    monkeypatch.setattr('subprocess.run', run)
    with pytest.raises(Stop):
        exec(compile(LONG_POLL_LISTENER, 'omi_listener.py', 'exec'), {})
    assert 'test_123' in commands[0][-1]
    wake = json.dumps({'cursor': '2-0', 'message_ids': [], 'conversation_ids': ['conv-1']}).encode()
    with pytest.raises(Stop):
        exec(compile(LONG_POLL_LISTENER, 'omi_listener.py', 'exec'), {})
    assert 'conv-1' in commands[1][-1]


def test_example_listener_gives_a_failing_agent_a_minute(monkeypatch):
    """An agent at its usage limit would otherwise be started again every five seconds."""

    class Stop(BaseException):
        pass

    pauses = []

    def run(command, check):
        raise subprocess.CalledProcessError(1, command)

    def sleep(seconds):
        pauses.append(seconds)
        raise Stop

    monkeypatch.setenv('OMI_API_KEY', 'omi_mcp_test')
    wake = json.dumps({'cursor': '1-0', 'message_ids': ['test_123']}).encode()
    monkeypatch.setattr('urllib.request.urlopen', lambda *_a, **_k: io.BytesIO(wake))
    monkeypatch.setattr('subprocess.run', run)
    monkeypatch.setattr('time.sleep', sleep)
    with pytest.raises(Stop):
        exec(compile(LONG_POLL_LISTENER, 'omi_listener.py', 'exec'), {})
    assert pauses == [60]


def test_example_listener_waits_before_it_asks_a_busy_server_again(monkeypatch):
    class Stop(BaseException):
        pass

    pauses = []
    replies = [{}, {'Retry-After': '7'}, {'Retry-After': '0'}]

    def busy(*_a, **_k):
        if not replies:
            raise Stop
        raise urllib.error.HTTPError('', 429, 'busy', replies.pop(0), io.BytesIO(b''))

    monkeypatch.setenv('OMI_API_KEY', 'omi_mcp_test')
    monkeypatch.setattr('urllib.request.urlopen', busy)
    monkeypatch.setattr('time.sleep', pauses.append)
    with pytest.raises(Stop):
        exec(compile(LONG_POLL_LISTENER, 'omi_listener.py', 'exec'), {})
    assert pauses == [30, 7, 5]


class _ChatListener:
    """Runs the chat listener against a small copy of the voice inbox."""

    def __init__(self, monkeypatch, capsys):
        self.calls, self.pauses, self.timeouts, self.pending, self.waits, self.faults = [], [], {}, [], [], []
        self._monkeypatch, self._capsys = monkeypatch, capsys

    def _omi(self, request, timeout):
        path = request.full_url.removeprefix('https://api.omi.me/v1/mcp/voice-inbox')
        call = f'{request.get_method()} {path}'
        self.calls.append(call)
        self.timeouts[path.split('?')[0]] = timeout
        if self.faults:
            fault = self.faults.pop(0)
            if fault is not None:
                raise fault
        if request.get_method() == 'POST':
            message_id = path.removeprefix('/').removesuffix('/ack')
            known = [item for item in self.pending if item['id'] == message_id]
            if not known:
                raise _refusal(404, b'{"detail":"Voice prompt not found"}')
            self.pending.remove(known[0])
            return io.BytesIO(b'{}')
        if 'status=pending' in path:
            return io.BytesIO(json.dumps({'items': self.pending}).encode())
        if not self.waits:
            pytest.fail('it waits for more than this test has')
        return io.BytesIO(json.dumps(self.waits.pop(0)).encode())

    def say(self, *message_ids):
        """Newest first, as Omi lists them."""
        for message_id in message_ids:
            self.pending.insert(0, {'id': message_id, 'text': f'say {message_id}', 'created_at': f'at {message_id}'})

    def run(self, *answered):
        self.calls.clear()
        self._monkeypatch.setattr('sys.argv', ['omi_chat_listener.py', *answered])
        script = {}
        try:
            exec(compile(CHAT_LISTENER, 'omi_chat_listener.py', 'exec'), script)
        finally:
            if 'lock' in script:
                script['lock'].close()  # As when its process ends.
            printed = self._capsys.readouterr()
            self.notes = printed.err.splitlines()
        return json.loads(printed.out)['said']


def _refusal(code, body, **headers):
    return urllib.error.HTTPError('', code, 'no', headers, io.BytesIO(body))


def _said(*message_ids):
    return [{'id': i, 'text': f'say {i}', 'spoken_at': f'at {i}'} for i in message_ids]


def _kept(name, key='omi_mcp_test'):
    """A file that the chat listener keeps for this key."""
    folder = pathlib.Path.home() / '.omi_chat_listener' / hashlib.sha256(key.encode()).hexdigest()[:12]
    folder.mkdir(parents=True, exist_ok=True)
    return folder / name


@pytest.fixture
def chat_listener(monkeypatch, tmp_path, capsys):
    listener = _ChatListener(monkeypatch, capsys)
    monkeypatch.setenv('OMI_API_KEY', 'omi_mcp_test')
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setattr('urllib.request.urlopen', listener._omi)
    monkeypatch.setattr('time.sleep', listener.pauses.append)
    return listener


def test_example_chat_listener_ends_with_what_was_said(chat_listener):
    chat_listener.waits = [{'cursor': '2-0', 'message_ids': []}, {'cursor': '3-0', 'message_ids': ['test_9']}]
    assert chat_listener.run() == [{'test_id': 'test_9'}]
    assert chat_listener.calls[:2] == ['GET ?status=pending&limit=50', 'GET /wait?after=0-1&wait_seconds=50']
    assert chat_listener.notes == ['waiting'], 'said once, however long the wait'
    assert chat_listener.timeouts['/wait'] > 50, 'the wait may last as long as Omi holds it'

    chat_listener.say('m1', 'm2')
    assert chat_listener.run('test_9') == _said('m1', 'm2'), 'oldest first'
    assert chat_listener.calls == ['GET ?status=pending&limit=50'], 'a test id is not a prompt to acknowledge'
    assert chat_listener.run() == _said('m1', 'm2'), 'unanswered prompts come first after a restart'

    assert chat_listener.run('m1') == _said('m2')
    chat_listener.waits = [{'cursor': '5-0', 'message_ids': ['test_10']}]
    assert chat_listener.run('m2', 'm2') == [{'test_id': 'test_10'}]
    assert chat_listener.calls == [
        'POST /m2/ack',
        'GET ?status=pending&limit=50',
        'GET /wait?after=3-0&wait_seconds=50',
    ]
    assert chat_listener.pauses == []


@pytest.mark.parametrize('stopped_at', [0, 1])
def test_a_stopped_chat_listener_still_acknowledges_what_was_answered(chat_listener, monkeypatch, stopped_at):
    class Stop(BaseException):
        pass

    def stop(_seconds):
        raise Stop

    chat_listener.say('m1', 'm2')
    chat_listener.faults = [None] * stopped_at + [ConnectionError()]
    with monkeypatch.context() as patched:
        patched.setattr('time.sleep', stop)
        with pytest.raises(Stop):
            chat_listener.run('m1', 'm2')
    assert [item['id'] for item in chat_listener.pending] == ['m2', 'm1'][: 2 - stopped_at]

    chat_listener.say('m3')
    assert chat_listener.run() == _said('m3'), 'restarted without any id'
    owed = ['POST /m1/ack', 'POST /m2/ack'][stopped_at:]
    assert chat_listener.calls == [*owed, 'GET ?status=pending&limit=50']


class _Killed(BaseException):
    pass


@contextlib.contextmanager
def _killed_while_saving(monkeypatch, name, moment, save):
    saves = []
    real_open = io.open

    def opened(file, mode='r', *args, **kwargs):
        opening = real_open(file, mode, *args, **kwargs)  # Opening for writing has already emptied the file.
        if 'w' in mode and pathlib.Path(file).name.startswith(name):
            saves.append(file)
            if moment == 'new file written' and len(saves) == save:
                opening.close()
                raise _Killed
        return opening

    def replaced(source, target):
        if len(saves) == save:
            raise _Killed
        real_replace(source, target)

    real_replace = os.replace
    with monkeypatch.context() as patched:
        patched.setattr('io.open', opened)
        if moment == 'about to replace':
            patched.setattr('os.replace', replaced)
        with pytest.raises(_Killed):
            yield
    assert len(saves) == save


_MOMENTS = pytest.mark.parametrize('moment', ['new file written', 'about to replace'])


@_MOMENTS
@pytest.mark.parametrize('save', [1, 2], ids=['at the start', 'after an acknowledgment'])
def test_a_chat_listener_killed_while_it_saves_keeps_every_answered_id(chat_listener, monkeypatch, moment, save):
    """Only new questions come after the restart, whatever the kill interrupted."""
    chat_listener.say('m1', 'm2')
    _kept('answered').write_text('m1\nm2')
    with _killed_while_saving(monkeypatch, 'answered', moment, save):
        chat_listener.run()

    chat_listener.say('m3')
    assert chat_listener.run() == _said('m3')


@_MOMENTS
@pytest.mark.parametrize('before', ['', 'm1'])
def test_answered_ids_count_as_kept_only_once_the_chat_listener_says_so(chat_listener, monkeypatch, moment, before):
    chat_listener.say('m1', 'm2')
    _kept('answered').write_text(before)
    with _killed_while_saving(monkeypatch, 'answered', moment, save=1):
        chat_listener.run('m1', 'm2')
    assert not any(note.startswith('saved') for note in chat_listener.notes), 'so the chat gives them again'

    chat_listener.say('m3')
    assert chat_listener.run('m1', 'm2') == _said('m3')
    assert chat_listener.notes == ['saved m1 m2']


@_MOMENTS
def test_a_chat_listener_killed_while_it_moves_its_bookmark_keeps_the_old_one(chat_listener, monkeypatch, moment):
    _kept('cursor').write_text('3-0')
    chat_listener.waits = [{'cursor': '4-0', 'message_ids': []}, {'cursor': '5-0', 'message_ids': ['test_9']}]
    with _killed_while_saving(monkeypatch, 'cursor', moment, save=1):
        chat_listener.run()
    assert chat_listener.run() == [{'test_id': 'test_9'}]
    assert chat_listener.calls[-1] == 'GET /wait?after=3-0&wait_seconds=50'


@pytest.mark.parametrize('saved_by', ['this version', 'an earlier version'])
def test_two_agents_on_one_computer_keep_their_answered_prompts_apart(chat_listener, monkeypatch, capsys, saved_by):
    other = _ChatListener(monkeypatch, capsys)

    def run(listener, key, *answered):
        monkeypatch.setenv('OMI_API_KEY', key)
        monkeypatch.setattr('urllib.request.urlopen', listener._omi)
        return listener.run(*answered)

    chat_listener.say('a1', 'a2')
    other.say('b1')
    if saved_by == 'this version':
        chat_listener.faults = [_refusal(401, b'')]
        with pytest.raises(SystemExit):
            run(chat_listener, 'omi_mcp_a', 'a1', 'a2')
    else:
        (pathlib.Path.home() / '.omi_chat_answered').write_text('a1\na2')
        (pathlib.Path.home() / '.omi_chat_cursor').write_text('7-0')
    assert run(other, 'omi_mcp_b') == _said('b1')
    assert (other.notes == []) is (saved_by == 'this version'), 'only an old file names prompts of another key'

    chat_listener.say('a3')
    assert run(chat_listener, 'omi_mcp_a') == _said('a3'), 'neither lost nor repeated'
    assert run(other, 'omi_mcp_b') == _said('b1')
    assert other.calls == ['GET ?status=pending&limit=50'], 'the old file is read once'
    other.waits = [{'cursor': '9-0', 'message_ids': ['test_9']}]
    run(other, 'omi_mcp_b', 'b1')
    assert other.calls[-1] == f'GET /wait?after={"0-1" if saved_by == "this version" else "7-0"}&wait_seconds=50'
    assert not any('omi_mcp' in str(path) for path in pathlib.Path.home().rglob('*'))


@pytest.mark.parametrize('ids, again', [(['m1'], []), ([], ['m1'])], ids=['as the guide says', 'without ids'])
def test_a_new_key_needs_the_last_answered_ids_once(chat_listener, monkeypatch, ids, again):
    chat_listener.say('m1')
    chat_listener.faults = [_refusal(401, b'')]
    with pytest.raises(SystemExit):
        chat_listener.run('m1')
    assert chat_listener.notes[0] == 'saved m1', 'saved for the old key, but Omi does not have it'
    chat_listener.say('m2')

    monkeypatch.setenv('OMI_API_KEY', 'omi_mcp_new')

    assert chat_listener.run(*ids) == _said(*again, 'm2')


def test_only_one_chat_listener_runs_for_a_key(chat_listener, monkeypatch, capsys):
    chat_listener.waits = [{'cursor': '2-0', 'message_ids': ['test_9']}]
    second = _ChatListener(monkeypatch, capsys)

    def start_a_second_one(request, timeout):
        if '/wait' in request.full_url:
            with pytest.raises(SystemExit, match='another listener with this key already runs'):
                second.run('m1')
            assert second.calls == [] and second.notes[-1:] != ['saved m1']
            monkeypatch.setenv('OMI_API_KEY', 'omi_mcp_other')
            second.say('b1')
            monkeypatch.setattr('urllib.request.urlopen', second._omi)
            assert second.run() == _said('b1'), 'another key has its own'
        return chat_listener._omi(request, timeout)

    monkeypatch.setattr('urllib.request.urlopen', start_a_second_one)
    assert chat_listener.run() == [{'test_id': 'test_9'}]


def test_a_question_that_ends_the_wait_is_read_from_the_list(chat_listener, monkeypatch):
    chat_listener.waits = [{'cursor': '2-0', 'message_ids': ['m1']}]
    answer = chat_listener._omi

    def said_while_waiting(request, timeout):
        reply = answer(request, timeout)
        if '/wait' in request.full_url:
            chat_listener.say('m1')
        return reply

    monkeypatch.setattr('urllib.request.urlopen', said_while_waiting)
    assert chat_listener.run() == _said('m1')
    assert chat_listener.calls == [
        'GET ?status=pending&limit=50',
        'GET /wait?after=0-1&wait_seconds=50',
        'GET ?status=pending&limit=50',
    ]


def test_one_prompt_that_omi_no_longer_has_does_not_hold_up_the_others(chat_listener):
    chat_listener.say('second', 'third')
    assert chat_listener.run('gone', 'second') == _said('third')
    assert chat_listener.calls == ['POST /gone/ack', 'POST /second/ack', 'GET ?status=pending&limit=50']
    assert chat_listener.notes == ['saved gone second', 'gone is no longer in Omi']
    assert chat_listener.run() == _said('third')
    assert chat_listener.calls == ['GET ?status=pending&limit=50'], 'the missing one is not asked about again'


@pytest.mark.parametrize('code', [400, 401, 403, 404])
def test_chat_listener_does_not_keep_asking_when_omi_refuses_the_list(chat_listener, code):
    chat_listener.faults = [_refusal(code, b'omi_mcp_x')]
    with pytest.raises(SystemExit, match=str(code)) as ended:
        chat_listener.run()
    assert 'omi_mcp_x' not in str(ended.value), 'an answer may name the key'
    assert len(chat_listener.calls) == 1


@pytest.mark.parametrize('code, body', [(401, b'omi_mcp_x'), (403, b'omi_mcp_x'), (404, b'omi_mcp_x'), (400, b'')])
def test_chat_listener_ends_when_omi_refuses_it(chat_listener, code, body):
    chat_listener.say('m1')
    chat_listener.faults = [_refusal(code, body)]
    with pytest.raises(SystemExit, match=str(code)) as ended:
        chat_listener.run('m1')
    assert 'omi_mcp_x' not in str(ended.value), 'an answer may name the key'
    chat_listener.say('m2')
    assert chat_listener.run() == _said('m2'), 'the answered one is acknowledged once Omi takes the key again'


@pytest.mark.parametrize(
    'fault, pause',
    [
        (_refusal(429, b''), 30),
        (_refusal(503, b'', **{'Retry-After': '7'}), 7),
        (_refusal(429, b'', **{'Retry-After': '0'}), 5),
        (ConnectionError(), 5),
    ],
)
def test_chat_listener_waits_before_it_tries_again(chat_listener, fault, pause):
    chat_listener.say('m1')
    chat_listener.faults = [fault]
    assert chat_listener.run() == _said('m1')
    assert chat_listener.pauses == [pause]


@pytest.mark.parametrize('stored', ['', 'garbage'])
def test_chat_listener_starts_over_from_a_broken_bookmark(chat_listener, stored):
    _kept('cursor').write_text(stored)
    chat_listener.waits = [{'cursor': '3-0', 'message_ids': ['test_9']}]
    assert chat_listener.run() == [{'test_id': 'test_9'}]
    assert chat_listener.calls[-1] == 'GET /wait?after=0-1&wait_seconds=50'


def test_guide_says_how_to_run_the_chat_listener():
    section = VOICE_INBOX_GUIDE.split('## 2d.')[1].split('## 3.')[0]
    assert CHAT_LISTENER in section
    assert '`python3 ./omi_chat_listener.py <id> <id>`' in section
    assert 'also the ones you skipped' in section
    assert 'Remember these ids until it prints `saved` with them.' in section
    assert 'with the ids it did not print `saved` for' in section
    assert 'already runs with this key, stop and remove it first' in section
    assert (
        'new API key, give its first start the ids of the last prompts you answered, also the saved\n   ones.'
        in section
    )
    assert 'When it first prints `waiting`, do sections 3 and 4.' in section


def test_guide_calls_the_button_connected_only_for_the_lead_agent():
    """The self-test reaches every key, also while another agent answers the button."""
    test = VOICE_INBOX_GUIDE.split('## 4. Test it')[1].split('## Security')[0]
    assert 'real prompts will not arrive until the user selects you' in test
    assert '`is_lead_agent` is `true`' in test and 'If `is_lead_agent` is `false`, go back to section 3.' in test
    lead = VOICE_INBOX_GUIDE.split('## 3.')[1].split('## 4.')[0]
    assert '`active_lead_agent_name` answers their pendant button now' in lead
    assert 'do sections 3 and 4' in VOICE_INBOX_GUIDE.split('## 2c.')[1].split('## 2d.')[0]
    assert 'button is connected' not in VOICE_INBOX_GUIDE


def test_example_hook_wakes_the_agent_only_for_new_words(tmp_path):
    """Runs the served script as Muse would: a fresh process every few seconds, with Muse's own helpers."""
    calls = []

    class Omi(BaseHTTPRequestHandler):
        waits = [
            {'cursor': '5-0', 'message_ids': ['m1', 'test_9']},
            {'cursor': '5-0', 'message_ids': []},
            {'cursor': '6-0', 'message_ids': [], 'conversation_ids': ['conv-1']},
        ]

        def answer(self):
            calls.append((self.command, self.path.removeprefix('/v1/mcp/voice-inbox'), self.headers['Authorization']))
            body = {}
            if '/wait' in self.path:
                body = self.waits.pop(0)
            elif 'status=pending' in self.path:
                body = {
                    'items': [
                        {'id': 'm1', 'text': "what's $(next)?", 'created_at': '2026-12-26T12:00:00Z'},
                        {'id': 'm0', 'text': 'its ack fails', 'created_at': '2026-12-26T11:59:00Z'},
                    ]
                }
            self.send_response(500 if self.path.endswith('/m0/ack') else 200)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        do_GET = do_POST = answer

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Omi)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    (tmp_path / 'runtime').write_text('silent() { echo "silent $1"; }\nwake() { echo "wake $1 $2"; }\n')
    (tmp_path / '.omi_button_key').write_text('omi_mcp_test\n')
    script = tmp_path / 'omi_button.sh'
    script.write_text(HOOK_SCRIPT.replace('https://api.omi.me', f'http://127.0.0.1:{server.server_port}'))
    env = {**os.environ, 'HOME': str(tmp_path), 'HATCH_HOOK_RUNTIME': str(tmp_path / 'runtime')}

    def run():
        return subprocess.run(['bash', str(script)], env=env, capture_output=True, text=True, check=True).stdout.strip()

    try:
        woke = run()
        assert woke.startswith('wake Omi button ')
        assert json.loads(woke.removeprefix('wake Omi button ')) == {
            'said': [
                {'test_id': 'test_9'},
                {'id': 'm0', 'text': 'its ack fails', 'spoken_at': '2026-12-26T11:59:00Z'},
                {'id': 'm1', 'text': "what's $(next)?", 'spoken_at': '2026-12-26T12:00:00Z'},
            ]
        }
        assert run() == 'silent omi button: nothing new'
        assert run() == 'wake Omi button {"said": [{"conversation_id": "conv-1"}]}'
    finally:
        server.shutdown()
        server.server_close()
    assert run() == 'silent omi button: could not reach Omi, will try again'
    assert [call[:2] for call in calls] == [
        ('GET', '/wait?after=0-1&wait_seconds=0'),
        ('GET', '?status=pending&limit=20'),
        ('POST', '/m0/ack'),
        ('POST', '/m1/ack'),
        ('GET', '/wait?after=5-0&wait_seconds=0'),
        ('GET', '/wait?after=5-0&wait_seconds=0'),
    ]
    assert {call[2] for call in calls} == {'Bearer omi_mcp_test'}
    assert HOOK_SCRIPT in VOICE_INBOX_GUIDE


@pytest.mark.parametrize(
    'method, path',
    [
        ('PUT', '/config'),
        ('GET', '/config'),
        ('GET', '/wait'),
        ('GET', ''),
        ('POST', '/m1/ack'),
        ('POST', '/test'),
    ],
)
def test_agent_routes_need_an_api_key_with_chat_scope(client, agent_key, method, path):
    url = '/v1/mcp/voice-inbox' + path
    body = {'mode': 'long_poll'} if method == 'PUT' else None
    oauth = client.request(method, url, json=body, headers={'Authorization': 'Bearer omi_oat_abc'})
    assert oauth.status_code == 403
    assert 'API key' in oauth.json()['detail']
    agent_key['scopes'] = ['memories.read']
    assert client.request(method, url, json=body).status_code == 403
    client.app.dependency_overrides.pop(dependencies.get_mcp_api_key_auth)
    assert client.request(method, url, json=body).status_code == 401


def test_webhook_secret_is_shown_once_and_encrypted_at_rest(client, db):
    config = _configure_webhook(client)
    secret = config.pop('webhook_secret')
    assert config == {
        'mode': 'webhook',
        'webhook_url': 'https://agent.example.com/omi',
        'ready': True,
        'is_lead_agent': True,
    }
    assert len(bytes.fromhex(secret.removeprefix('whsec_'))) == 32
    assert secret not in str(db.docs)
    assert lead_agent_db.webhook_secret(UID, db.docs[f'mcp_api_keys/{KEY}']) == secret

    listing = client.get('/v1/mcp/keys')
    stored = db.docs[f'mcp_api_keys/{KEY}']['voice_inbox']['webhook_secret']
    assert secret not in listing.text and stored not in listing.text and 'webhook_secret' not in listing.text
    status = {key['id']: key['voice_inbox'] for key in listing.json()}
    assert status == {
        KEY: {'mode': 'webhook', 'ready': True, 'listening': True, 'last_seen_at': None},
        OTHER_KEY: None,
    }

    assert client.put('/v1/mcp/voice-inbox/config', json={'mode': 'long_poll'}).json() == {
        'mode': 'long_poll',
        'ready': True,
        'is_lead_agent': True,
    }
    inbox = db.docs[f'mcp_api_keys/{KEY}']['voice_inbox']
    assert inbox['webhook_url'] is None and inbox['webhook_secret'] is None
    assert client.app.state.connected == [(UID, KEY)]  # Once: a later setup may come from the agent alone.


def test_long_poll_status_follows_the_last_pull(client, db, monkeypatch):
    monkeypatch.setattr(routes, 'wait_for_voice_inbox', AsyncMock(return_value=('0-1', [])))
    client.get('/v1/mcp/voice-inbox/wait?wait_seconds=1')
    inbox = db.docs[f'mcp_api_keys/{KEY}']['voice_inbox']
    assert inbox['mode'] == 'long_poll'
    summary = lead_agent_db.voice_inbox_summary(db.docs[f'mcp_api_keys/{KEY}'])
    assert summary['ready'] and summary['listening']
    inbox['last_seen_at'] -= timedelta(seconds=120)
    summary = lead_agent_db.voice_inbox_summary(db.docs[f'mcp_api_keys/{KEY}'])
    assert summary['ready'] and not summary['listening']


def test_an_agent_that_polls_every_few_seconds_does_not_write_each_time(client, db, monkeypatch):
    look = AsyncMock(side_effect=lambda uid, key_id, after, seconds: (after, []))
    monkeypatch.setattr(routes, 'wait_for_voice_inbox', look)
    assert client.get('/v1/mcp/voice-inbox/wait?wait_seconds=0').status_code == 200
    assert look.await_args.args[3] == 0
    inbox = db.docs[f'mcp_api_keys/{KEY}']['voice_inbox']
    first = inbox['last_seen_at']
    client.get('/v1/mcp/voice-inbox/wait?wait_seconds=0')
    assert inbox['last_seen_at'] == first
    inbox['last_seen_at'] = first - timedelta(seconds=31)
    client.get('/v1/mcp/voice-inbox/wait?wait_seconds=0')
    assert inbox['last_seen_at'] >= first


def test_wait_returns_prompts_missed_while_offline_once_per_cursor(client, db, monkeypatch):
    redis_wait = AsyncMock(side_effect=lambda uid, key_id, after, seconds: (after, []))
    monkeypatch.setattr(routes, 'wait_for_voice_inbox', redis_wait)
    _add_prompt(db, 'old', age_seconds=3600)
    _add_prompt(db, 'new', age_seconds=5)
    _add_prompt(db, 'done', age_seconds=1, status='delivered')
    _add_prompt(db, 'other', age_seconds=1, key_id=OTHER_KEY)

    first = client.get('/v1/mcp/voice-inbox/wait').json()
    assert first['message_ids'] == ['old', 'new']
    assert first['pending_count'] == 2
    redis_wait.assert_not_awaited()  # A key that cannot read conversations has nothing else to look for.

    second = client.get('/v1/mcp/voice-inbox/wait', params={'after': first['cursor']})
    assert second.json() == {'cursor': first['cursor'], 'message_ids': []}
    redis_wait.assert_awaited_once_with(UID, KEY, first['cursor'], 20)

    _add_prompt(db, 'newest', age_seconds=0)
    assert client.get('/v1/mcp/voice-inbox/wait', params={'after': first['cursor']}).json()['message_ids'] == ['newest']


def test_idle_wait_advances_the_cursor_so_it_stops_rereading_old_chat(client, db, monkeypatch):
    monkeypatch.setattr(
        routes, 'wait_for_voice_inbox', AsyncMock(side_effect=lambda uid, key_id, after, seconds: (after, []))
    )
    for index in range(150):
        _add_prompt(db, f'chat-{index}', age_seconds=1000 + index, key_id=None)
    cursor = client.get('/v1/mcp/voice-inbox/wait').json()['cursor']
    assert db.rows_read == voice_inbox_db.SCAN_LIMIT
    assert client.get('/v1/mcp/voice-inbox/wait', params={'after': cursor}).json()['message_ids'] == []
    assert db.rows_read == voice_inbox_db.SCAN_LIMIT


def test_wait_reports_live_wakes_capacity_and_lost_access(client, agent_key, monkeypatch, caplog):
    wait = AsyncMock(return_value=('200-0', ['m1']))
    monkeypatch.setattr(routes, 'wait_for_voice_inbox', wait)
    response = client.get('/v1/mcp/voice-inbox/wait')
    assert response.json() == {'cursor': '200-0', 'message_ids': ['m1']}
    assert response.headers['cache-control'] == 'private, no-store'

    revoked = AsyncMock(return_value=dependencies.ApiKeyAuth(UID, ['memories.read'], 'mcp-api', KEY))
    with monkeypatch.context() as patch:
        patch.setattr(routes, 'get_mcp_api_key_auth', revoked)
        assert client.get('/v1/mcp/voice-inbox/wait').status_code == 403

    wait.side_effect = voice_chat_wake.WaitUnavailable('instance_slots')
    busy = client.get('/v1/mcp/voice-inbox/wait')
    assert (busy.status_code, busy.headers['retry-after']) == (503, '5')
    assert busy.json() == {'detail': 'Voice wake temporarily unavailable'}
    assert [r.getMessage() for r in caplog.records if r.name == 'database.voice_chat_wake'] == [
        'mcp_wait_unavailable route=voice-inbox reason=instance_slots exception=none'
    ]
    assert client.get('/v1/mcp/voice-inbox/wait?wait_seconds=51').status_code == 422
    assert client.get('/v1/mcp/voice-inbox/wait?after=nope').status_code == 422


def test_inbox_wait_recovers_a_timeout_and_attributes_duplicate_without_identifiers(client, monkeypatch, caplog):
    redis = MagicMock()
    stream = voice_chat_wake._inbox_stream(UID, KEY)
    reader = redis.client.return_value.__aenter__.return_value
    reader.xread.side_effect = [RedisTimeoutError(f'{UID} {KEY} {stream} 100-0'), [(stream, [('200-0', {'id': 'm1'})])]]
    monkeypatch.setattr(voice_chat_wake, 'get_async_redis_client', AsyncMock(return_value=redis))
    url = '/v1/mcp/voice-inbox/wait?after=100-0&wait_seconds=1'
    assert client.get(url).json() == {'cursor': '200-0', 'message_ids': ['m1']}
    assert reader.xread.await_count == 2

    monkeypatch.setattr(voice_chat_wake, '_listening', {stream})
    busy = client.get(url)
    assert (busy.status_code, busy.headers['retry-after']) == (503, '5')
    assert [r.getMessage() for r in caplog.records if r.name == 'database.voice_chat_wake'] == [
        'mcp_wait_unavailable route=voice-inbox reason=duplicate_key exception=none'
    ]


def test_list_is_scoped_to_the_key_and_decrypts(client, db, agent_key):
    from utils import encryption

    _add_prompt(db, 'm1', age_seconds=30, text=encryption.encrypt('call mum', UID), data_protection_level='enhanced')
    _add_prompt(db, 'm2', age_seconds=20, status='delivered', delivered_at=datetime.now(timezone.utc))
    _add_prompt(db, 'm3', age_seconds=10, key_id=OTHER_KEY)

    def ids(**params):
        return [item['id'] for item in client.get('/v1/mcp/voice-inbox', params=params).json()['items']]

    [item] = client.get('/v1/mcp/voice-inbox').json()['items']
    assert set(item) == {'id', 'text', 'created_at', 'source', 'delivery_status', 'delivered_at'}
    assert (item['id'], item['text'], item['source']) == ('m1', 'call mum', 'pendant')
    assert ids(status='delivered') == ['m2']
    assert ids(status='all') == ['m2', 'm1']
    assert ids(status='all', limit=1) == ['m2']
    assert ids(status='all', limit=0) == ['m2']
    assert client.get('/v1/mcp/voice-inbox?status=bogus').status_code == 422
    assert db.docs[f'mcp_api_keys/{KEY}']['voice_inbox']['last_seen_at']
    agent_key['key_id'] = OTHER_KEY
    assert ids(status='all') == ['m3']


def test_a_follow_up_in_the_list_carries_what_was_said_to_omi_before_it(client, db):
    _add_prompt(db, 'before', age_seconds=30, key_id=None, status=None, text='Draft a note to Ravi')
    _add_prompt(db, 'omi', age_seconds=25, key_id=None, status=None, sender='ai', text='Hi Ravi, we accept.')
    _add_prompt(db, 'clear', age_seconds=20, text='Order coffee')
    _add_prompt(db, 'follow-up', age_seconds=10, text='Send it', routed_as_follow_up=True)
    follow_up, clear = client.get('/v1/mcp/voice-inbox').json()['items']
    assert clear['text'] == 'Order coffee'
    assert follow_up['text'].splitlines()[0] == 'Send it'
    said = [json.loads(line) for line in follow_up['text'].splitlines()[-2:]]
    assert [(one['said_by'], one['text']) for one in said] == [
        ('me', 'Draft a note to Ravi'),
        ('Omi', 'Hi Ravi, we accept.'),
    ]


def test_ack_is_idempotent_and_hidden_from_other_keys(client, db, agent_key):
    _add_prompt(db, 'm1')
    row = db.docs[f'users/{UID}/messages/m1']
    agent_key['key_id'] = OTHER_KEY
    assert client.post('/v1/mcp/voice-inbox/m1/ack').status_code == 404
    assert row['delivery_status'] == 'pending'

    agent_key['key_id'] = KEY
    assert client.post('/v1/mcp/voice-inbox/missing/ack').status_code == 404
    for _ in range(2):
        response = client.post('/v1/mcp/voice-inbox/m1/ack')
        assert response.json() == {'id': 'm1', 'delivery_status': 'delivered'}
        delivered_at = row.setdefault('first_delivered_at', row['delivered_at'])
    assert row['delivered_at'] == delivered_at


def test_long_poll_self_test_wakes_only_this_key(client, db, monkeypatch):
    publish = AsyncMock(return_value=True)
    monkeypatch.setattr(routes, 'publish_voice_inbox_message', publish)
    result = client.post('/v1/mcp/voice-inbox/test').json()
    assert result == {
        'ok': True,
        'mode': 'long_poll',
        'test_id': result['test_id'],
        'is_lead_agent': False,
        'active_lead_agent_name': None,
        'next_step': result['next_step'],
    }
    assert 'go to Omi, not to you' in result['next_step']
    assert result['test_id'].startswith('test_')
    publish.assert_awaited_once_with(UID, KEY, result['test_id'])
    assert not [path for path in db.docs if '/messages/' in path]


AS_LEAD = {'is_lead_agent': True, 'active_lead_agent_name': None}


def test_webhook_self_test_is_signed_and_reports_failure(client, db, public_dns, webhook_server):
    secret = _configure_webhook(client)['webhook_secret']
    assert client.post('/v1/mcp/voice-inbox/test').json() == {
        'ok': True,
        'mode': 'webhook',
        'status_code': 200,
        'error': None,
        **AS_LEAD,
    }
    [request] = webhook_server.requests
    _assert_signed(request, secret)
    assert request.headers['X-Omi-Event'] == 'voice_prompt.test'
    body = json.loads(request.content)
    assert (body['event'], body['is_test'], body['id']) == (
        'voice_prompt.test',
        True,
        request.headers['X-Omi-Delivery-Id'],
    )

    webhook_server.statuses = [302]
    redirected = client.post('/v1/mcp/voice-inbox/test').json()
    assert redirected == {'ok': False, 'mode': 'webhook', 'status_code': 302, 'error': 'HTTP 302', **AS_LEAD}
    assert len(webhook_server.requests) == 2

    public_dns['agent.example.com'] = ['127.0.0.1']  # DNS rebinding after the config was accepted.
    rebound = client.post('/v1/mcp/voice-inbox/test').json()
    assert rebound == {
        'ok': False,
        'mode': 'webhook',
        'status_code': None,
        'error': 'webhook_url_rejected',
        **AS_LEAD,
    }
    assert len(webhook_server.requests) == 2
    assert not [path for path in db.docs if '/messages/' in path]


# --- Webhook delivery -----------------------------------------------------------------------------


@pytest.fixture
def delays(monkeypatch):
    recorded = []

    async def sleep(seconds):
        recorded.append(seconds)

    monkeypatch.setattr(voice_inbox.asyncio, 'sleep', sleep)
    return recorded


def _deliver(client):
    agent = voice_inbox.resolve_agent(UID, KEY)
    created_at = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
    client.portal.call(voice_inbox.deliver_voice_prompt, UID, agent, 'm1', 'buy café milk', created_at)


@pytest.mark.parametrize(
    'decisions, posts, waits',
    [([True], 0, []), ([False, True], 1, [2]), ([OSError(), OSError(), OSError()], 0, [2, 5])],
)
def test_webhook_delivery_check(client, db, webhook_server, delays, monkeypatch, decisions, posts, waits):
    _configure_webhook(client)
    _add_prompt(db, 'm1')
    webhook_server.statuses = [503]
    check = MagicMock(side_effect=decisions)
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', check)
    record = MagicMock()
    monkeypatch.setattr(lead_agent_db, 'record_delivery_error', record)
    breaker = MagicMock()
    monkeypatch.setattr(voice_inbox, 'get_webhook_circuit_breaker', lambda _: breaker)
    labels = {
        'event_type': 'voice_prompt',
        'result': 'unavailable' if isinstance(decisions[-1], OSError) else 'blocked',
    }
    name = 'omi_webhook_delivery_checks_total'
    before = REGISTRY.get_sample_value(name, labels) or 0
    _deliver(client)
    assert REGISTRY.get_sample_value(name, labels) == before + len(decisions) - posts
    assert delays == waits
    assert len(webhook_server.requests) == posts
    assert check.call_args_list == [call(UID, fresh=True)] * len(decisions)
    breaker.record_success.assert_not_called()
    assert breaker.record_failure.call_count == posts
    assert breaker.release_unused_probe.call_count == len(decisions) - posts
    record.assert_not_called()
    assert db.docs[f'users/{UID}/messages/m1']['delivery_status'] == 'pending'


@pytest.mark.asyncio
@pytest.mark.parametrize('fallback', [False, True])
async def test_delivery_check_time_does_not_reduce_receiver_timeout(public_dns, monkeypatch, fallback):
    if fallback:
        public_dns['agent.example.com'].append('1.1.1.1')
    attempts = []

    async def slow_check(uid, *, event_type):
        await asyncio.sleep(0.3)

    async def respond(request):
        attempts.append(request.url.host)
        await asyncio.sleep(0.35)
        if fallback and len(attempts) == 1:
            raise httpx.ConnectError('unreachable')
        return httpx.Response(200)

    monkeypatch.setattr(voice_inbox, 'check_delivery', slow_check)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(voice_inbox, 'get_pinned_delivery_client', lambda: client)
        if fallback:
            # Two addresses share one receiver budget, even with a separate check for each.
            with pytest.raises(TimeoutError):
                await voice_inbox.post_checked('https://agent.example.com/h', b'', {}, 0.5, uid=UID)
            assert attempts == ['93.184.216.34', '1.1.1.1']
        else:
            response = await voice_inbox.post_checked('https://agent.example.com/h', b'', {}, 0.5, uid=UID)
            assert response.status_code == 200


@pytest.mark.parametrize('fallback', [False, True])
def test_webhook_unavailable_check_keeps_developer_failure(
    client, db, webhook_server, public_dns, delays, monkeypatch, fallback
):
    _configure_webhook(client)
    _add_prompt(db, 'm1')
    webhook_server.statuses = [503]
    if fallback:
        public_dns['agent.example.com'] = ['93.184.216.34', '1.1.1.1']
        request = AsyncMock(side_effect=httpx.ConnectError('unreachable'))
        monkeypatch.setattr(voice_inbox, 'get_pinned_delivery_client', lambda: MagicMock(request=request))
    check = MagicMock(side_effect=[False] + [OSError()] * (3 if fallback else 2))
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', check)
    breaker = MagicMock()
    monkeypatch.setattr(voice_inbox, 'get_webhook_circuit_breaker', lambda _: breaker)
    _deliver(client)
    assert delays == [2, 5]
    breaker.record_failure.assert_called_once_with()
    assert breaker.release_unused_probe.call_count == 2
    expected = 'ConnectError' if fallback else 'HTTP 503'
    assert db.docs[f'mcp_api_keys/{KEY}']['voice_inbox']['last_delivery_error'] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('blocked', [False, True])
async def test_hosted_unavailable_check_resend(db, delays, monkeypatch, blocked):
    agent = voice_inbox.LeadAgent('agent:chatgpt', 'ChatGPT', receiver_id='chat')
    _add_prompt(db, 'm1', key_id=agent.key_id)
    monkeypatch.setattr(voice_inbox, 'resolve_hosted_agent', lambda *_: None)
    check = MagicMock(side_effect=[OSError(), OSError(), True if blocked else OSError()])
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', check)
    push, record = AsyncMock(), MagicMock()
    monkeypatch.setattr(voice_inbox, 'dispatch_notification_async', push)
    monkeypatch.setattr(button_agents_db, 'record_delivery', record)
    await voice_inbox.deliver_voice_prompt(UID, agent, 'm1', 'test', datetime.now(timezone.utc))
    assert delays == [2, 5]
    push.assert_not_awaited()
    record.assert_not_called()
    assert (voice_inbox_db.claim_unsent(UID, 'm1', KEY, 'Hermes') is not None) == (not blocked)


@pytest.mark.parametrize('decision', [True, OSError()])
def test_prompt_test_delivery_check(client, app_test, webhook_server, monkeypatch, decision):
    _configure_webhook(client)
    check = MagicMock(side_effect=[decision, decision])
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', check)
    record = MagicMock()
    monkeypatch.setattr(lead_agent_db, 'record_delivery_error', record)
    assert app_test().json()['ok'] is False
    assert client.post('/v1/mcp/voice-inbox/test').json()['ok'] is False
    assert check.call_args_list == [call(UID, fresh=True)] * 2
    assert webhook_server.requests == []
    record.assert_not_called()


def test_webhook_delivery_checks_each_address(client, db, public_dns, delays, monkeypatch):
    _configure_webhook(client)
    _add_prompt(db, 'm1')
    public_dns['agent.example.com'] = ['93.184.216.34', '1.1.1.1']
    check = MagicMock(side_effect=[False, True])
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', check)
    request = AsyncMock(side_effect=httpx.ConnectError('unreachable'))
    monkeypatch.setattr(voice_inbox, 'get_pinned_delivery_client', lambda: MagicMock(request=request))
    _deliver(client)
    request.assert_awaited_once()
    assert check.call_args_list == [call(UID, fresh=True)] * 2
    assert delays == []
    assert db.docs[f'users/{UID}/messages/m1']['delivery_status'] == 'pending'


def test_webhook_delivery_retries_then_marks_delivered(client, db, webhook_server, delays):
    secret = _configure_webhook(client)['webhook_secret']
    _add_prompt(db, 'm1')
    webhook_server.statuses = [500, 200]
    _deliver(client)
    assert delays == [2]
    assert [request.headers['X-Omi-Delivery-Id'] for request in webhook_server.requests] == ['m1', 'm1']
    request = webhook_server.requests[-1]
    _assert_signed(request, secret)
    assert (request.url.host, request.headers['host']) == ('93.184.216.34', 'agent.example.com')
    assert request.extensions['sni_hostname'] == 'agent.example.com'
    assert json.loads(request.content) == {
        'event': 'voice_prompt',
        'id': 'm1',
        'is_test': False,
        'text': 'buy café milk',
        'created_at': '2026-12-22T12:00:00+00:00',
        'source': 'pendant',
    }
    row = db.docs[f'users/{UID}/messages/m1']
    assert row['delivery_status'] == 'delivered' and row['delivered_at']


def test_failed_webhook_leaves_the_prompt_pending_for_pull(client, db, webhook_server, delays):
    _configure_webhook(client)
    _add_prompt(db, 'm1')
    webhook_server.statuses = [500, 500, 503]
    _deliver(client)
    assert delays == [2, 5]
    assert len(webhook_server.requests) == 3
    assert db.docs[f'users/{UID}/messages/m1']['delivery_status'] == 'pending'
    assert db.docs[f'mcp_api_keys/{KEY}']['voice_inbox']['last_delivery_error'] == 'HTTP 503'


# --- Promotion, prompt hand-over and diagnostics --------------------------------------------------


@pytest.fixture
def handed_off(monkeypatch):
    calls = AsyncMock()
    monkeypatch.setattr(voice_inbox, 'hand_off_voice_prompt', calls)
    return calls


def _set_lead(db, key_id, mode=None):
    db.docs[f'users/{UID}']['lead_agent_key_id'] = key_id
    if mode:
        db.docs[f'mcp_api_keys/{key_id}']['voice_inbox'] = {'mode': mode}


def _configure(client):
    response = client.put('/v1/mcp/voice-inbox/config', json={'mode': 'long_poll'})
    assert response.status_code == 200, response.text
    return response.json()


def _route(db, message_id):
    row = db.docs[f'users/{UID}/messages/{message_id}']
    return row['routed_to_agent_key_id'], row.get('routed_to_agent_name')


@pytest.mark.parametrize('case', ['unset', 'deleted', 'foreign', 'cannot_listen', 'unconfigured', 'bad_mode'])
def test_configuring_takes_over_when_no_lead_agent_works(client, db, handed_off, case):
    if case != 'unset':
        _set_lead(db, {'deleted': 'gone', 'foreign': FOREIGN_KEY}.get(case, OTHER_KEY))
    if case == 'cannot_listen':
        db.docs[f'mcp_api_keys/{OTHER_KEY}'].update(name='Instinct (Omi app)', voice_inbox={'mode': 'long_poll'})
    if case == 'bad_mode':
        db.docs[f'mcp_api_keys/{OTHER_KEY}']['voice_inbox'] = {'mode': 'smoke_signal'}
    assert _configure(client) == {'mode': 'long_poll', 'ready': True, 'is_lead_agent': True}
    assert db.docs[f'users/{UID}']['lead_agent_key_id'] == KEY


@pytest.mark.parametrize('mode', ['webhook', 'long_poll'])
def test_configuring_never_replaces_a_working_lead_agent_the_user_chose(client, db, handed_off, mode):
    _set_lead(db, OTHER_KEY, mode)
    _add_prompt(db, 'm1', key_id=OTHER_KEY)
    config = _configure(client)
    assert config == {
        'mode': 'long_poll',
        'ready': False,
        'is_lead_agent': False,
        'active_lead_agent_name': 'Codex',
        'next_step': config['next_step'],
    }
    assert db.docs[f'users/{UID}']['lead_agent_key_id'] == OTHER_KEY
    assert _route(db, 'm1')[0] == OTHER_KEY
    handed_off.assert_not_awaited()
    inbox = client.get('/v1/mcp/voice-inbox').json()
    assert (inbox['is_lead_agent'], inbox['active_lead_agent_name']) == (False, 'Codex')


def test_only_the_first_setup_takes_over_from_an_agent_the_user_did_not_choose(client, db, handed_off):
    _set_lead(db, OTHER_KEY, 'long_poll')
    db.docs[f'users/{UID}']['lead_agent_chosen'] = False
    _add_prompt(db, 'm1', key_id=OTHER_KEY)
    assert _configure(client)['is_lead_agent']
    assert db.docs[f'users/{UID}']['lead_agent_chosen'] is False
    assert _route(db, 'm1')[0] == OTHER_KEY  # That agent works, so it still answers what it was given.

    db.docs[f'users/{UID}']['lead_agent_key_id'] = OTHER_KEY
    assert not _configure(client)['is_lead_agent']  # An agent that restarts repeats its setup.


def test_a_working_webhook_on_another_key_never_looks_ready(client, db, webhook_server):
    _set_lead(db, OTHER_KEY, 'webhook')
    config = _configure_webhook(client)
    status = client.get('/v1/mcp/voice-inbox/config').json()
    self_test = client.post('/v1/mcp/voice-inbox/test').json()
    assert self_test['ok'] and len(webhook_server.requests) == 1  # The test still reaches this key's webhook.
    assert config['ready'] is status['ready'] is False
    assert status['listening']
    for answer in (config, status, self_test):
        assert (answer['is_lead_agent'], answer['active_lead_agent_name']) == (False, 'Codex')
        assert 'go to Codex, not to you' in answer['next_step']
        assert 'Settings > Integrations' in answer['next_step']
    # The app's key list still says that this agent can take the button.
    [key] = [key for key in client.get('/v1/mcp/keys').json() if key['id'] == KEY]
    assert key['voice_inbox']['ready']


def _rotate(db, *, old_name='Hermes (Omi app)', new_age=timedelta(days=1)):
    """OTHER_KEY leads and works. KEY is made ``new_age`` later."""
    old = db.docs[f'mcp_api_keys/{OTHER_KEY}']
    old['name'] = old_name
    db.docs[f'mcp_api_keys/{KEY}']['created_at'] = old['created_at'] + new_age
    _set_lead(db, OTHER_KEY, 'webhook')


@pytest.mark.parametrize('repeated', [False, True])
@pytest.mark.parametrize('chosen', [True, False])
def test_a_new_key_of_the_lead_agent_takes_over_from_its_old_key(client, db, handed_off, chosen, repeated):
    _rotate(db, old_name='hermes (Omi app)')
    db.docs[f'users/{UID}']['lead_agent_chosen'] = chosen
    if repeated:
        db.docs[f'mcp_api_keys/{KEY}']['voice_inbox'] = {'mode': 'long_poll'}
    _add_prompt(db, 'waiting', key_id=OTHER_KEY)
    _add_prompt(db, 'done', key_id=OTHER_KEY, status='delivered')
    assert _configure(client) == {'mode': 'long_poll', 'ready': True, 'is_lead_agent': True}
    assert voice_inbox.resolve_lead_agent(UID).key_id == KEY
    assert db.docs[f'users/{UID}']['lead_agent_chosen'] is chosen
    # The app deletes the old key later, so a prompt left on it would be lost.
    assert [call.args[2] for call in handed_off.await_args_list] == ['waiting']
    assert db.docs[f'users/{UID}/messages/waiting']['routed_to_agent_key_id'] == KEY
    assert db.docs[f'users/{UID}/messages/done']['routed_to_agent_key_id'] == OTHER_KEY


@pytest.mark.parametrize(
    'rotation',
    [
        {'old_name': 'Codex (Omi app)'},
        {'old_name': 'Hermes'},  # Made outside the app: the same name does not prove the same agent.
        {'new_age': timedelta(days=-1)},  # The old key's agent restarts and repeats its setup.
        {'new_age': timedelta(0)},
    ],
)
def test_only_a_newer_app_key_of_the_same_agent_takes_over(client, db, handed_off, rotation):
    _rotate(db, **rotation)
    assert not _configure(client)['is_lead_agent']
    assert db.docs[f'users/{UID}']['lead_agent_key_id'] == OTHER_KEY


def test_keys_made_outside_the_app_with_one_name_do_not_take_over(client, db, handed_off):
    _rotate(db, old_name='Twin')
    db.docs[f'mcp_api_keys/{KEY}']['name'] = 'Twin'
    assert not _configure(client)['is_lead_agent']


def test_an_agent_that_cannot_listen_is_not_promoted(client, db):
    db.docs[f'mcp_api_keys/{KEY}']['name'] = 'Instinct (Omi app)'
    assert _configure(client)['is_lead_agent'] is False
    assert 'lead_agent_key_id' not in db.docs[f'users/{UID}']


def test_a_rejected_config_does_not_promote(client, db):
    assert client.put('/v1/mcp/voice-inbox/config', json={'mode': 'webhook'}).status_code == 400
    assert 'lead_agent_key_id' not in db.docs[f'users/{UID}']


@pytest.mark.parametrize('switch', ['config', 'app'])
def test_replacing_a_deleted_lead_agent_hands_over_the_last_hour(client, db, handed_off, monkeypatch, switch):
    from utils import encryption

    monkeypatch.setattr(mcp_api_key_db.redis_db, 'delete_cached_mcp_api_key_strict', lambda _hash: True)
    monkeypatch.setattr(mcp_api_key_db, '_delete_mcp_memory_grant', lambda *_a, **_k: None)
    _set_lead(db, OTHER_KEY, 'long_poll')
    _add_prompt(db, 'older', key_id=OTHER_KEY, age_seconds=3000)
    _add_prompt(
        db, 'newer', key_id=OTHER_KEY, text=encryption.encrypt('call mum', UID), data_protection_level='enhanced'
    )
    _add_prompt(db, 'expired', key_id=OTHER_KEY, age_seconds=3700)
    _add_prompt(db, 'done', key_id=OTHER_KEY, status='delivered')
    _add_prompt(db, 'elsewhere', key_id='key-3')
    _add_prompt(db, 'request', key_id=OTHER_KEY, routed_as_follow_up=False)
    for index in range(150):  # More chat than one inbox page.
        _add_prompt(db, f'chat-{index}', key_id=None, age_seconds=20 + index)
    assert client.delete(f'/v1/mcp/keys/{OTHER_KEY}').status_code == 204

    if switch == 'config':
        assert _configure(client)['is_lead_agent']
    else:
        assert client.put('/v1/users/lead-agent', json={'key_id': KEY}).status_code == 200

    agent = voice_inbox.LeadAgent(key_id=KEY, name='Hermes')
    assert [call.args[:4] for call in handed_off.await_args_list] == [
        (UID, agent, 'older', 'text older'),
        (UID, agent, 'newer', 'call mum'),
    ]
    assert handed_off.await_args_list[0].args[4] == db.docs[f'users/{UID}/messages/older']['created_at']
    assert _route(db, 'older') == _route(db, 'newer') == (KEY, 'Hermes')
    assert _route(db, 'expired')[0] == _route(db, 'done')[0] == OTHER_KEY
    assert _route(db, 'elsewhere')[0] == 'key-3'
    assert _route(db, 'request')[0] == OTHER_KEY  # Omi passed it on with a yes that named the old agent.
    assert 'call mum' not in str(db.docs)


@pytest.mark.parametrize('switch', ['config', 'app'])
@pytest.mark.parametrize('old', ['agent:chatgpt', 'agent:claude'])
def test_a_press_that_an_agent_may_already_have_stays_with_it(client, db, handed_off, old, switch):
    """ChatGPT or Claude may be doing it although no answer came back. Here the person has disconnected it since."""
    _set_lead(db, old)
    _add_prompt(db, 'm1', key_id=old)
    if switch == 'config':
        assert _configure(client)['is_lead_agent']
    else:
        assert client.put('/v1/users/lead-agent', json={'key_id': KEY}).status_code == 200
    assert db.docs[f'users/{UID}']['lead_agent_key_id'] == KEY
    assert _route(db, 'm1') == (old, None)
    handed_off.assert_not_awaited()


def test_switching_from_a_working_agent_or_to_none_moves_nothing(client, db, handed_off):
    _add_prompt(db, 'm1', key_id=OTHER_KEY)
    _set_lead(db, OTHER_KEY)
    assert client.put('/v1/users/lead-agent', json={'key_id': None}).status_code == 200
    _set_lead(db, OTHER_KEY)
    assert client.put('/v1/users/lead-agent', json={'key_id': OTHER_KEY}).status_code == 200
    _set_lead(db, OTHER_KEY, 'webhook')
    assert client.put('/v1/users/lead-agent', json={'key_id': KEY}).status_code == 200
    assert db.docs[f'users/{UID}']['lead_agent_key_id'] == KEY
    assert _route(db, 'm1')[0] == OTHER_KEY
    handed_off.assert_not_awaited()


def test_hand_over_skips_a_prompt_delivered_after_the_read(db):
    _set_lead(db, KEY)
    _add_prompt(db, 'm1', key_id=OTHER_KEY)
    _add_prompt(db, 'm2', key_id=OTHER_KEY)
    _add_prompt(db, 'm3', key_id=OTHER_KEY)

    def deliver_and_delete():
        db.docs[f'users/{UID}/messages/m1']['delivery_status'] = 'delivered'
        del db.docs[f'users/{UID}/messages/m3']

    db.after_read = deliver_and_delete
    moved = voice_inbox_db.reassign_recent_pending(UID, OTHER_KEY, KEY, 'Hermes')
    assert [message['id'] for message in moved] == ['m2']
    assert _route(db, 'm1') == (OTHER_KEY, None)


def test_a_press_that_chatgpt_or_claude_may_have_does_not_move_to_another_agent(db):
    _set_lead(db, KEY)
    for index, error in enumerate(['limit', 'not_connected', 'failed', 'unconfirmed', None]):
        _add_prompt(db, f'm{index}', key_id='agent:chatgpt', age_seconds=10 + index)
        db.docs[f'users/{UID}/messages/m{index}']['delivery_error'] = error
    moved = voice_inbox_db.reassign_recent_pending(UID, 'agent:chatgpt', KEY, 'Hermes')
    assert sorted(message['id'] for message in moved) == ['m0', 'm1', 'm2']


def test_hand_over_reads_a_bounded_number_of_rows(db, monkeypatch):
    _set_lead(db, KEY)
    monkeypatch.setattr(voice_inbox_db, 'REASSIGN_SCAN_LIMIT', 3)
    for index in range(5):
        _add_prompt(db, f'm{index}', key_id=OTHER_KEY, age_seconds=10 + index)
    assert len(voice_inbox_db.reassign_recent_pending(UID, OTHER_KEY, KEY, 'Hermes')) == 3
    assert db.rows_read == 3


def test_config_status_before_and_after_setup(client, db):
    empty = client.get('/v1/mcp/voice-inbox/config')
    assert empty.headers['cache-control'] == 'private, no-store'
    assert empty.json() == {
        'mode': None,
        'ready': False,
        'listening': False,
        'webhook_url': None,
        'is_lead_agent': False,
        'active_lead_agent_name': None,
        'next_step': empty.json()['next_step'],
        'events': [],
        'pending_count': 0,
        'last_delivery_error': None,
        'last_seen_at': None,
    }
    assert 'voice_inbox' not in db.docs[f'mcp_api_keys/{KEY}']  # Reading the status is not listening.

    secret = _configure_webhook(client)['webhook_secret']
    lead_agent_db.record_delivery_error(KEY, 'HTTP 503')
    _add_prompt(db, 'm1')
    _add_prompt(db, 'm2', status='delivered')
    _add_prompt(db, 'm3', key_id=OTHER_KEY)
    ready = client.get('/v1/mcp/voice-inbox/config')
    assert ready.json() == {
        **empty.json(),
        'mode': 'webhook',
        'ready': True,
        'listening': True,
        'webhook_url': 'https://agent.example.com/omi',
        'is_lead_agent': True,
        'next_step': None,
        'events': [],
        'pending_count': 1,
        'last_delivery_error': 'HTTP 503',
    }
    stored = db.docs[f'mcp_api_keys/{KEY}']['voice_inbox']['webhook_secret']
    assert secret not in ready.text and stored not in ready.text and 'webhook_secret' not in ready.text


# --- One-tap test from the app --------------------------------------------------------------------


@pytest.fixture
def app_test(client, monkeypatch):
    checks = []
    monkeypatch.setattr(auth_endpoints, '_enforce_rate_limit', lambda *args, **_kwargs: checks.append(args))

    def post():
        return client.post('/v1/users/lead-agent/test')

    post.rate_checks = checks
    return post


def test_app_test_is_rate_limited_and_needs_a_lead_agent(app_test):
    missing = app_test()
    assert (missing.status_code, missing.json()['detail']) == (400, 'No Lead Agent is selected')
    assert app_test.rate_checks == [(UID, 'users:lead_agent_test')]


def test_app_test_posts_once_and_records_the_result(client, db, app_test, webhook_server):
    secret = _configure_webhook(client)['webhook_secret']
    webhook_server.statuses = [500, 204]
    failed = app_test().json()
    assert isinstance(failed.pop('latency_ms'), int)
    assert failed.pop('test_id') == webhook_server.requests[0].headers['X-Omi-Delivery-Id']
    assert failed == {
        'ok': False,
        'mode': 'webhook',
        'status_code': 500,
        'error': 'HTTP 500',
        'agent_name': 'Hermes',
    }
    inbox = db.docs[f'mcp_api_keys/{KEY}']['voice_inbox']
    assert len(webhook_server.requests) == 1 and inbox['last_delivery_error'] == 'HTTP 500'

    passed = app_test().json()
    assert (passed['ok'], passed['status_code'], passed['error']) == (True, 204, None)
    assert len(webhook_server.requests) == 2 and inbox['last_delivery_error'] is None
    _assert_signed(webhook_server.requests[1], secret)
    body = json.loads(webhook_server.requests[1].content)
    assert (body['event'], body['is_test'], body['source']) == ('voice_prompt.test', True, 'pendant')
    assert not [path for path in db.docs if '/messages/' in path]


def test_app_test_reports_an_offline_or_missing_listener(db, app_test, monkeypatch):
    publish = AsyncMock(return_value=True)
    monkeypatch.setattr(routes, 'publish_voice_inbox_message', publish)
    _set_lead(db, KEY)
    assert app_test().json() == {
        'ok': False,
        'mode': None,
        'status_code': None,
        'error': 'not_configured',
        'latency_ms': None,
        'test_id': None,
        'agent_name': 'Hermes',
    }
    publish.assert_not_awaited()

    def result():
        body = app_test().json()
        publish.assert_awaited_with(UID, KEY, body['test_id'])
        assert body['mode'] == 'long_poll' and isinstance(body['latency_ms'], int)
        return body['ok'], body['error']

    _set_lead(db, KEY, 'long_poll')
    assert result() == (False, 'not_listening')
    lead_agent_db.record_agent_seen(KEY)
    assert result() == (True, None)
    publish.return_value = False
    assert result() == (False, 'wake_unavailable')
    db.docs[f'mcp_api_keys/{KEY}']['voice_inbox']['last_seen_at'] -= timedelta(seconds=120)
    assert result() == (False, 'not_listening')
    assert not [path for path in db.docs if '/messages/' in path]


@pytest.mark.parametrize('next_lead', ['key-3', None])
def test_hand_over_stops_when_lead_agent_changes_mid_switch(client, db, monkeypatch, next_lead):
    """If the user selects another key or clears Lead Agent before hand-over finishes, the superseded key gets nothing."""
    _set_lead(db, OTHER_KEY)
    db.docs['mcp_api_keys/key-3'] = _key_doc('key-3', name='OpenClaw (Omi app)')
    _add_prompt(db, 'm-race', key_id=OTHER_KEY)

    handed_off = AsyncMock()
    monkeypatch.setattr(voice_inbox, 'hand_off_voice_prompt', handed_off)

    def change_lead_mid_scan():
        db.docs[f'users/{UID}']['lead_agent_key_id'] = next_lead

    db.after_read = change_lead_mid_scan

    response = client.put('/v1/mcp/voice-inbox/config', json={'mode': 'long_poll'})
    assert response.status_code == 200
    assert response.json()['is_lead_agent'] is False
    assert db.docs[f'users/{UID}/messages/m-race']['routed_to_agent_key_id'] == OTHER_KEY
    handed_off.assert_not_awaited()


# --- conversation.ready ---------------------------------------------------------------------------

READY = 'conversation.ready'
STARTED = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)


def _conversation(**fields):
    facts = {'is_locked': False, 'discarded': False, 'v3_quiet_repair': False, 'title': 'Private'}
    times = {'started_at': STARTED, 'finished_at': STARTED + timedelta(minutes=5), 'created_at': None}
    return SimpleNamespace(**{'id': 'conv-1', **facts, **times, **fields})


def _subscribe(client, events=(READY,)):
    return client.put('/v1/mcp/voice-inbox/events', json={'events': list(events)})


@pytest.fixture
def reader(agent_key):
    agent_key['scopes'] = ['chat.read', 'conversations.read']


@pytest.fixture(autouse=True)
def stored(monkeypatch):
    """What the last look at the stored conversation gives. By default it did not change."""
    look = MagicMock(side_effect=lambda uid, conversation: conversation)
    monkeypatch.setattr(webhooks, 'as_sent', look)
    return look


@pytest.fixture
def wakes(monkeypatch):
    redis = MagicMock()
    monkeypatch.setattr(voice_chat_wake, 'r', redis)
    return redis.xadd


def test_choosing_events_changes_nothing_else(client, db, reader):
    assert _subscribe(client).status_code == 409  # No delivery yet.
    _set_lead(db, OTHER_KEY, 'webhook')
    _configure_webhook(client)
    before = dict(db.docs[f'mcp_api_keys/{KEY}']['voice_inbox'])
    assert _subscribe(client, [READY, READY]).json() == {'events': [READY]}
    assert db.docs[f'mcp_api_keys/{KEY}']['voice_inbox'] == {**before, 'events': [READY]}
    assert db.docs[f'users/{UID}']['lead_agent_key_id'] == OTHER_KEY
    assert client.get('/v1/mcp/voice-inbox/config').json()['events'] == [READY]
    _configure(client)  # A new delivery setup keeps the choice.
    assert client.get('/v1/mcp/voice-inbox/config').json()['events'] == [READY]
    assert _subscribe(client, ['memory.created']).status_code == 422
    assert _subscribe(client, []).json() == {'events': []}


def test_events_need_the_scope_to_read_conversations(client, db):
    assert _subscribe(client, []).json() == {'events': []}
    assert 'voice_inbox' not in db.docs[f'mcp_api_keys/{KEY}']  # Still not set up.
    _configure(client)
    assert _subscribe(client).status_code == 403
    assert _subscribe(client, []).status_code == 200  # Turning them off always works.


def test_a_ready_conversation_sends_only_its_id_and_times(client, db, reader, webhook_server, wakes):
    secret = _configure_webhook(client)['webhook_secret']
    _subscribe(client)
    _set_lead(db, OTHER_KEY, 'webhook')  # The lead did not ask, and this key did.
    webhooks.announce_conversation_ready(UID, _conversation())
    [request] = webhook_server.requests
    _assert_signed(request, secret)
    assert request.headers['X-Omi-Event'] == READY
    assert json.loads(request.content) == {
        'event': READY,
        'id': 'conv-1',
        'started_at': '2026-12-29T12:00:00+00:00',
        'finished_at': '2026-12-29T12:05:00+00:00',
        'created_at': None,
    }
    wakes.assert_not_called()


@pytest.mark.parametrize('hidden', ['is_locked', 'discarded', 'v3_quiet_repair'])
def test_a_conversation_the_agent_cannot_read_is_not_announced(client, db, reader, wakes, hidden):
    _configure(client)
    _subscribe(client)
    webhooks.announce_conversation_ready(UID, _conversation(**{hidden: True}))
    wakes.assert_not_called()


def test_a_conversation_deleted_before_the_send_is_not_announced(client, db, reader, stored, wakes):
    webhooks.announce_conversation_ready(UID, _conversation())
    stored.assert_not_called()  # Nobody asked, so nothing more is read.
    _configure(client)
    _subscribe(client)
    stored.side_effect = lambda uid, conversation: None
    webhooks.announce_conversation_ready(UID, _conversation())
    wakes.assert_not_called()


def test_a_key_that_lost_the_scope_is_not_told(client, db, reader, wakes):
    _configure(client)
    _subscribe(client)
    db.docs[f'mcp_api_keys/{KEY}'].update(scopes=['chat.read'], explicit_scopes=True)
    webhooks.announce_conversation_ready(UID, _conversation())
    wakes.assert_not_called()


def test_a_failed_announcement_never_reaches_the_pipeline(client, db, reader, webhook_server, wakes, monkeypatch):
    _configure(client)
    _subscribe(client)
    wakes.side_effect = RedisTimeoutError('down')
    webhooks.announce_conversation_ready(UID, _conversation())
    monkeypatch.setattr(lead_agent_db, 'list_event_keys', MagicMock(side_effect=RuntimeError('no database')))
    webhooks.announce_conversation_ready(UID, _conversation())


def test_an_event_that_fails_three_times_is_shown_to_the_agent(client, db, reader, webhook_server, monkeypatch):
    monkeypatch.setattr(voice_inbox, 'RETRY_DELAYS_SECONDS', (0, 0, 0))
    _configure_webhook(client)
    _subscribe(client)
    webhook_server.statuses = [500, 500, 500]
    webhooks.announce_conversation_ready(UID, _conversation())
    assert len(webhook_server.requests) == 3
    assert client.get('/v1/mcp/voice-inbox/config').json()['last_delivery_error'] == 'HTTP 500'


def test_a_conversation_deleted_between_tries_is_not_sent_again(client, reader, stored, webhook_server, monkeypatch):
    monkeypatch.setattr(voice_inbox, 'RETRY_DELAYS_SECONDS', (0, 0.01, 0.01))
    _configure_webhook(client)
    _subscribe(client)
    webhook_server.statuses = [500, 500, 500]
    stored.side_effect = [_conversation(), None]
    webhooks.announce_conversation_ready(UID, _conversation())
    assert len(webhook_server.requests) == 1


def test_an_agent_that_rejects_conversations_still_gets_prompts(client, db, reader, webhook_server, monkeypatch):
    monkeypatch.setattr(voice_inbox, 'RETRY_DELAYS_SECONDS', (0, 0, 0))
    _configure_webhook(client)
    _subscribe(client)
    webhook_server.statuses = [404] * 6
    for _ in range(3):
        webhooks.announce_conversation_ready(UID, _conversation())
    rejected = len(webhook_server.requests)
    assert rejected == 5  # The event's own breaker is open now.
    _add_prompt(db, 'm1')
    webhook_server.statuses = []
    agent = voice_inbox.resolve_agent(UID, KEY)
    asyncio.run(voice_inbox.deliver_voice_prompt(UID, agent, 'm1', 'hello', STARTED))
    assert len(webhook_server.requests) == rejected + 1
    assert db.docs[f'users/{UID}/messages/m1']['delivery_status'] == 'delivered'


def test_a_listener_gets_the_conversation_id_from_wait(client, db, reader, wakes, monkeypatch):
    _configure(client)
    _subscribe(client)
    webhooks.announce_conversation_ready(UID, _conversation())
    stream, fields = wakes.call_args.args
    assert stream == voice_chat_wake._inbox_stream(UID, KEY)
    assert wakes.call_args.kwargs == {'maxlen': 64, 'approximate': False, 'nomkstream': True}
    look = AsyncMock(return_value=('200-0', ['m1', fields['id']]))
    monkeypatch.setattr(routes, 'wait_for_voice_inbox', look)
    waited = client.get('/v1/mcp/voice-inbox/wait').json()
    assert waited == {'cursor': '200-0', 'message_ids': ['m1'], 'conversation_ids': ['conv-1']}

    # A waiting prompt moves the cursor past the event, so both must come in one answer.
    _add_prompt(db, 'm2')
    waited = client.get('/v1/mcp/voice-inbox/wait').json()
    assert (waited['message_ids'], waited['conversation_ids']) == (['m2'], ['conv-1'])
    assert look.await_args.args[3] == 0
    look.side_effect = voice_chat_wake.WaitUnavailable('redis_error')
    waited = client.get('/v1/mcp/voice-inbox/wait').json()
    assert waited['message_ids'] == ['m2'] and 'conversation_ids' not in waited


def test_wait_hides_conversations_when_the_scope_ends_during_it(client, db, reader, monkeypatch):
    wake = voice_chat_wake.CONVERSATION_PREFIX + 'conv-1'
    monkeypatch.setattr(routes, 'wait_for_voice_inbox', AsyncMock(return_value=('200-0', [wake])))
    now = AsyncMock(return_value=dependencies.ApiKeyAuth(UID, ['chat.read'], 'mcp-api', KEY))
    monkeypatch.setattr(routes, 'get_mcp_api_key_auth', now)
    assert client.get('/v1/mcp/voice-inbox/wait').json() == {'cursor': '200-0', 'message_ids': []}
    _add_prompt(db, 'm1')
    waited = client.get('/v1/mcp/voice-inbox/wait').json()
    assert waited['message_ids'] == ['m1'] and 'conversation_ids' not in waited
    now.return_value = dependencies.ApiKeyAuth(UID, ['memories.read'], 'mcp-api', KEY)
    assert client.get('/v1/mcp/voice-inbox/wait').status_code == 403


def test_the_guide_explains_how_to_find_the_conversation_of_a_prompt():
    section = VOICE_INBOX_GUIDE.split('## 5. ')[1].split('## Security')[0]
    for part in ('/v1/mcp/voice-inbox/events', 'conversations.read', 'conversation_ids', 'ingested_since'):
        assert part in section


def test_a_conversation_from_the_sync_callback_wakes_agents_too(monkeypatch):
    announce, webhook = MagicMock(), AsyncMock()
    monkeypatch.setattr(webhooks, 'announce_conversation_ready', announce)
    monkeypatch.setattr(webhooks, 'conversation_created_webhook', webhook)
    recovered, old = _conversation(), _conversation(processing_tier='historical')
    admission.run_created_webhook(UID, recovered)
    admission.run_created_webhook(UID, old)
    announce.assert_called_once_with(UID, recovered)
    webhook.assert_awaited_once_with(UID, recovered)


def test_move_pending_prompts_sync_wakes_redis_and_delivers_webhook(client, db, webhook_server, monkeypatch):
    _configure_webhook(client)
    _set_lead(db, KEY)
    _add_prompt(db, 'm-sync', key_id=OTHER_KEY, age_seconds=20)
    wakes = []
    monkeypatch.setattr(
        voice_chat_wake,
        'publish_voice_inbox_message_sync',
        lambda uid, key_id, message_id: wakes.append((uid, key_id, message_id)),
    )

    voice_inbox.move_pending_prompts_sync(UID, OTHER_KEY, KEY)

    assert wakes == [(UID, KEY, 'm-sync')]
    assert db.docs[f'users/{UID}/messages/m-sync']['routed_to_agent_key_id'] == KEY
    assert db.docs[f'users/{UID}/messages/m-sync']['delivery_status'] == 'delivered'
    assert len(webhook_server.requests) == 1
