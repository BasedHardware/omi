"""One press of the pendant button reaches ChatGPT (MCP Events) or Claude (a routine), and only the chosen one."""

import asyncio
import base64
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, call
from urllib.parse import parse_qs, unquote, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import NotFound
from google.cloud import firestore

import database.button_agents as button_agents_db
import database.lead_agent as lead_agent_db
import database.voice_inbox as voice_inbox_db
from config.agent_handoff import BUTTON_TO_AGENT_ENV
from routers import voice_inbox as routes
from tests.support.direct_account_writes import direct_account_writes  # noqa: F401
from tests.unit.fixtures.generic_firestore_fake import FakeDocumentReference, FakeFirestore, FakeQuery
from utils import http_client, voice_inbox, webhook_delivery
from utils.mcp_server import events, transport
from utils.mcp_server.auth import MCPAuthContext
from utils.other import endpoints as auth_endpoints

UID = 'user-a'
KEY = 'key-1'
KEY_BYTES = b'k' * 32
SECRET = 'whsec_' + base64.b64encode(KEY_BYTES).decode()
CALLBACK = 'https://connectors.api.openai.com/events/abc'
TOKEN = 'sk-ant-oat01-' + 'a' * 60
ROUTINE = 'trig_01AbCdEfGhIjKlMn'
PASTED = f"""{TOKEN}
curl -X POST https://api.anthropic.com/v1/claude_code/routines/{ROUTINE}/fire \\
  -H "Authorization: Bearer $TOKEN" """


class _Document(FakeDocumentReference):
    def get(self, field_paths=None, transaction=None, **_options):
        return super().get()

    def collection(self, name):
        return _Query(self._db, f'{self.path}/{name}')

    def update(self, patch):
        if self.path not in self._db.docs:
            raise NotFound('missing document')
        row = self._db.docs[self.path]
        for field, value in patch.items():
            row[field] = row.get(field, 0) + value.value if isinstance(value, firestore.Increment) else value


class _Query(FakeQuery):
    def document(self, document_id):
        return _Document(f'{self._collection_path}/{document_id}', self._db)


class _Firestore(FakeFirestore):
    def collection(self, path):
        return _Query(self, path)


@pytest.fixture
def db(monkeypatch, direct_account_writes):  # noqa: F811
    fake = _Firestore(
        {
            f'users/{UID}': {'language': 'en'},
            f'mcp_api_keys/{KEY}': {'user_id': UID, 'name': 'Hermes (Omi app)', 'voice_inbox': {'mode': 'long_poll'}},
        }
    )
    for module in (button_agents_db, lead_agent_db, voice_inbox_db):
        monkeypatch.setattr(module, 'get_firestore_client', lambda: fake)
    fake.revoked = set()
    monkeypatch.setattr(
        button_agents_db.mcp_oauth_db, 'get_active_grant', lambda grant: None if grant in fake.revoked else {}
    )
    return fake


@pytest.fixture
def outside(monkeypatch):
    """ChatGPT's callback and Claude's API, recorded below address pinning. ChatGPT echoes each challenge."""
    server = type('Outside', (), {'requests': [], 'answers': [], 'delays': []})()

    async def respond(request):
        server.requests.append(request)
        if server.answers:
            answer = server.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer if isinstance(answer, httpx.Response) else httpx.Response(answer)
        challenge = json.loads(request.content).get('challenge')
        return httpx.Response(200, json={'challenge': challenge} if challenge else {})

    async def sleep(seconds):
        server.delays.append(seconds)

    monkeypatch.setattr(
        voice_inbox, 'get_pinned_delivery_client', lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond))
    )
    monkeypatch.setattr(
        http_client.socket, 'getaddrinfo', lambda host, *_a, **_k: [(2, 1, 6, '', ('93.184.216.34', 0))]
    )
    monkeypatch.setattr(voice_inbox.asyncio, 'sleep', sleep)
    server.connected = []
    for module in (events, routes):
        monkeypatch.setattr(module, 'agent_connected', lambda *who: server.connected.append(who))
    server.pushes = AsyncMock()
    monkeypatch.setattr(voice_inbox, 'dispatch_notification_async', server.pushes)
    return server


def _auth(client_id='omi-chatgpt-prod', scopes=('chat.read',), grant_id='grant-1', auth_type='oauth'):
    return MCPAuthContext(UID, auth_type, list(scopes), client_id=client_id, grant_id=grant_id)


async def _rpc(method, params=None, auth=None, **request):
    auth = auth or _auth()
    message = {'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params or {}}
    return await transport.dispatch_message(auth, message, transport.McpRequestContext(auth, **request))


def _subscription(url=CALLBACK, secret=SECRET, **params):
    return {'name': 'button.pressed', 'arguments': {}, 'cursor': None} | {
        'delivery': {'mode': 'webhook', 'url': url, 'secret': secret},
        **params,
    }


async def _subscribe(url=CALLBACK, auth=None):
    return (await _rpc('events/subscribe', _subscription(url), auth))['result']['id']


def _row(db, receiver_id):
    return db.docs.get(f'users/{UID}/button_agents/{receiver_id}')


def _pointer(db):
    user = db.docs[f'users/{UID}']
    return user.get('lead_agent_key_id'), user.get('lead_agent_chosen')


# --- ChatGPT: subscribing a chat --------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'auth, offered',
    [
        (_auth(), True),
        (_auth('https://chatgpt.com/oauth/client.json'), True),
        (_auth('omi-claude-prod'), False),
        (_auth('https://chatgpt.com/oauth/codex/client.json'), False),
        (_auth(scopes=['memories.read']), False),
        (_auth(auth_type='api_key', grant_id=None), False),
    ],
)
async def test_only_a_chatgpt_connection_that_may_read_chat_sees_the_button(db, auth, offered):
    for method in ('initialize', 'server/discover'):
        capabilities = (await _rpc(method, auth=auth))['result']['capabilities']
        assert ('events' in capabilities, 'io.modelcontextprotocol/events' in capabilities.get('extensions', {})) == (
            offered,
            offered,
        )
        assert 'tools' in capabilities
    listed = await _rpc('events/list', auth=auth)
    if offered:
        assert [event['name'] for event in listed['result']['events']] == ['button.pressed']
    else:
        assert listed['error']['code'] == -32601


@pytest.mark.asyncio
async def test_a_new_chat_is_verified_saved_and_takes_the_button(db, outside):
    result = (await _rpc('events/subscribe', _subscription()))['result']
    [request] = outside.requests
    timestamp, signature = request.headers['webhook-timestamp'], request.headers['webhook-signature']
    signed = f"{request.headers['webhook-id']}.{timestamp}.".encode() + request.content
    assert signature == 'v1,' + base64.b64encode(hmac.digest(KEY_BYTES, signed, hashlib.sha256)).decode()
    assert request.headers['x-mcp-subscription-id'] == result['id']
    assert json.loads(request.content)['type'] == 'verification'

    refresh_before = datetime.fromisoformat(result['refreshBefore'])
    assert timedelta(hours=23) < refresh_before - datetime.now(timezone.utc) <= timedelta(hours=24)
    row = _row(db, result['id'])
    assert (row['agent'], row['url'], row['grant_id'], row['expires_at']) == (
        'chatgpt',
        CALLBACK,
        'grant-1',
        refresh_before,
    )
    assert SECRET not in str(db.docs)
    assert _pointer(db) == ('agent:chatgpt', False)
    assert outside.connected == [(UID, 'agent:chatgpt')]


@pytest.mark.asyncio
async def test_a_refresh_extends_the_same_chat_without_a_new_challenge_or_a_switch(db, outside):
    first = await _subscribe()
    created_at = _row(db, first)['created_at']
    lead_agent_db.set_lead_agent_key_id(UID, KEY)
    short = await _rpc(
        'events/subscribe', _subscription(ttlMs=1000), _auth(grant_id='grant-2'), mcp_name='button.pressed'
    )
    assert short['result']['id'] == first and len(outside.requests) == 1
    assert outside.connected == [(UID, 'agent:chatgpt')]  # Only the new chat counts as a connected agent.
    row = _row(db, first)
    assert (row['created_at'], row['grant_id']) == (created_at, 'grant-2')
    assert row['expires_at'] - datetime.now(timezone.utc) > timedelta(minutes=9)
    assert _pointer(db) == (KEY, True)


@pytest.mark.asyncio
@pytest.mark.parametrize('chosen, wins', [(True, KEY), (None, KEY), (False, 'agent:chatgpt')])
async def test_a_new_chat_leaves_the_button_with_an_agent_the_person_chose(db, outside, chosen, wins):
    db.docs[f'users/{UID}'] |= {'lead_agent_key_id': KEY} | ({} if chosen is None else {'lead_agent_chosen': chosen})
    await _subscribe()
    assert _pointer(db)[0] == wins


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'params',
    [
        _subscription(name='other'),
        _subscription(arguments={'room': 1}),
        _subscription(delivery='webhook'),
        _subscription(delivery={'mode': 'poll', 'url': CALLBACK, 'secret': SECRET}),
        _subscription(url='https://evil.example.com/hook'),
        _subscription(url='https://openai.com.evil.example/hook'),
        _subscription(url='http://connectors.api.openai.com/hook'),
        _subscription(url='https://user:pass@connectors.api.openai.com/hook'),
        _subscription(secret='whsec_short'),
        _subscription(secret=base64.b64encode(KEY_BYTES).decode()),
        _subscription(secret=None),
    ],
)
async def test_a_bad_subscription_is_refused_before_anything_is_sent(db, outside, params):
    assert (await _rpc('events/subscribe', params))['error']['code'] == -32602
    assert not outside.requests and _pointer(db) == (None, None)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'answer, reason',
    [
        (httpx.Response(200, json={'challenge': 'wrong'}), 'challenge_failed'),
        (httpx.Response(200, text='ok'), 'challenge_failed'),
        (302, 'challenge_failed'),
        (404, 'http_4xx'),
        (500, 'http_5xx'),
        (httpx.ReadTimeout('slow'), 'timeout'),
        (httpx.ConnectError('refused'), 'connection_refused'),
        (http_client.UnsafeWebhookURLError('Could not resolve hostname'), 'connection_refused'),
    ],
)
async def test_an_unproven_callback_is_not_saved(db, outside, answer, reason):
    outside.answers = [answer]
    error = (await _rpc('events/subscribe', _subscription()))['error']
    assert (error['code'], error['data']['reason']) == (-32015, reason)
    assert not button_agents_db.list_receivers(UID) and _pointer(db) == (None, None)


@pytest.mark.asyncio
async def test_unsubscribe_forgets_the_chat_and_a_wrong_name_header_is_refused(db, outside):
    chat = await _subscribe()
    refused = await _rpc('events/unsubscribe', _subscription(), mcp_name='other')
    assert refused['error']['code'] == -32020 and _row(db, chat)
    assert (await _rpc('events/unsubscribe', _subscription()))['result'] is not None
    assert _row(db, chat) is None
    assert voice_inbox.resolve_lead_agent(UID) is None


@pytest.mark.asyncio
async def test_the_newest_live_chat_answers(db, outside):
    older, newer = await _subscribe(), await _subscribe(CALLBACK + '2', _auth(grant_id='grant-2'))
    _row(db, older)['created_at'] -= timedelta(minutes=1)
    assert voice_inbox.resolve_lead_agent(UID).receiver_id == newer
    db.revoked.add('grant-2')
    assert voice_inbox.resolve_lead_agent(UID).receiver_id == older
    _row(db, older)['expires_at'] = datetime.now(timezone.utc) - timedelta(seconds=1)
    assert voice_inbox.resolve_lead_agent(UID) is None

    newest = await _subscribe(CALLBACK + '3')
    await _subscribe()  # ChatGPT renews the expired one late. It is still the older chat.
    assert voice_inbox.resolve_lead_agent(UID).receiver_id == newest
    _row(db, older)['expires_at'] = datetime.now(timezone.utc) - timedelta(days=31)
    await _subscribe(CALLBACK + '3')
    assert _row(db, older) is None


@pytest.mark.asyncio
@pytest.mark.parametrize('then', ['omi', 'agent:claude', KEY])
async def test_a_chat_the_person_disconnected_cannot_renew_itself_or_take_the_button_back(app, db, outside, then):
    chat = await _subscribe()
    assert app.delete('/v1/users/button-agents/chatgpt').json()['lead_agent_key_id'] is None
    if then == 'agent:claude':
        app.put('/v1/users/button-agents/claude', json={'pasted': PASTED})
    else:
        app.put('/v1/users/lead-agent', json={'key_id': None if then == 'omi' else then})
    pointer = _pointer(db)
    sent = len(outside.requests)

    assert (await _rpc('events/subscribe', _subscription()))['error']['code'] == -32012
    assert _pointer(db) == pointer and len(outside.requests) == sent
    assert not routes._lead_agent_state(UID).model_dump()['hosted_agents'][0]['ready']
    assert (_row(db, chat)['url'], _row(db, chat)['secret']) == (None, None)

    await _subscribe(CALLBACK + '2')  # A new chat is a new setup.
    assert routes._lead_agent_state(UID).model_dump()['hosted_agents'][0]['ready']


@pytest.mark.asyncio
async def test_only_the_ten_newest_chats_are_kept_and_a_dropped_one_stays_dropped(db, outside):
    chats = []
    for index in range(11):
        chats.append(await _subscribe(f'{CALLBACK}{index}'))
        _row(db, chats[-1])['created_at'] -= timedelta(minutes=20 - index)
    assert {row['id'] for row in button_agents_db.list_receivers(UID)} == set(chats[1:])
    assert (await _rpc('events/subscribe', _subscription(f'{CALLBACK}0')))['error']['code'] == -32012
    assert voice_inbox.resolve_lead_agent(UID).receiver_id == chats[-1]


# --- Delivery ---------------------------------------------------------------------------------------


async def _press(db, text='buy café milk'):
    created_at = datetime(2026, 12, 26, 12, tzinfo=timezone.utc)
    agent = voice_inbox.resolve_lead_agent(UID)
    db.docs[f'users/{UID}/messages/m1'] = {
        'text': text,
        'created_at': created_at,
        'routed_to_agent_key_id': agent.key_id,
        'delivery_status': 'pending',
    }
    await voice_inbox.deliver_voice_prompt(UID, agent, 'm1', text, created_at)
    return db.docs[f'users/{UID}/messages/m1']['delivery_status']


@pytest.mark.asyncio
async def test_a_press_reaches_chatgpt_as_one_signed_event(db, outside):
    chat = await _subscribe()
    outside.answers = [503, 202]
    assert await _press(db) == 'delivered'
    assert outside.delays == [2]
    first, second = outside.requests[1:]
    assert first.headers['webhook-id'] == second.headers['webhook-id'] == 'm1'
    assert (second.url.host, second.headers['host']) == ('93.184.216.34', 'connectors.api.openai.com')
    assert json.loads(second.content) == {
        'eventId': 'm1',
        'name': 'button.pressed',
        'timestamp': '2026-12-26T12:00:00+00:00',
        'data': {'message_id': 'm1', 'text': 'buy café milk', 'spoken_at': '2026-12-26T12:00:00+00:00'},
        'cursor': None,
    }
    row = _row(db, chat)
    assert (row['delivered_count'], row['last_delivery_error']) == (1, None) and row['last_delivered_at']
    outside.pushes.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_chat_that_is_gone_hands_the_press_to_an_older_one(db, outside):
    older, newer = await _subscribe(), await _subscribe(CALLBACK + '2')
    _row(db, older)['created_at'] -= timedelta(minutes=1)
    outside.answers = [410, 500, 500, 200]  # A closed chat is not a try of the one that takes over.
    assert await _press(db) == 'delivered'
    assert _row(db, newer) is None and _row(db, older)['delivered_count'] == 1
    outside.pushes.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('no_clear_answer', [502, httpx.ReadTimeout('the answer was lost')])
async def test_a_press_that_one_chat_may_have_goes_to_no_other(db, outside, no_clear_answer):
    older, newer = await _subscribe(), await _subscribe(CALLBACK + '2')
    _row(db, older)['created_at'] -= timedelta(minutes=1)
    outside.answers = [no_clear_answer, 410, 200]
    assert await _press(db) == 'pending'
    assert _row(db, newer) is None and not _row(db, older).get('delivered_count')
    assert outside.pushes.await_args.args[0].title == 'ChatGPT may not have got that'


@pytest.mark.asyncio
async def test_a_chat_removed_between_tries_gets_nothing_more(db, outside, monkeypatch):
    await _subscribe()
    outside.answers = [503]

    async def disconnect_meanwhile(_seconds):
        button_agents_db.disconnect_agent(UID, 'chatgpt')

    monkeypatch.setattr(voice_inbox.asyncio, 'sleep', disconnect_meanwhile)
    assert await _press(db) == 'pending'
    assert len(outside.requests) == 2
    assert outside.pushes.await_args.args[0].title == 'ChatGPT may not have got that'


@pytest.mark.asyncio
async def test_the_person_hears_about_a_press_that_storage_or_a_shutdown_broke_off(db, outside, monkeypatch):
    await _subscribe()
    outside.answers = [410]

    def storage_is_down(*_args, **_options):
        raise RuntimeError('storage is down')

    monkeypatch.setattr(button_agents_db, 'delete_receiver', storage_is_down)
    with pytest.raises(RuntimeError, match='storage is down'):
        await _press(db)
    assert outside.pushes.await_count == 1

    async def never(*_args, **_options):
        await asyncio.Event().wait()

    monkeypatch.setattr(voice_inbox, 'post_webhook', never)
    press = asyncio.create_task(_press(db))
    for _ in range(50):
        await asyncio.wait([press], timeout=0.001)
    press.cancel()
    with pytest.raises(asyncio.CancelledError):
        await press
    assert outside.pushes.await_count == 2
    assert outside.pushes.await_args.args[0].title == 'ChatGPT may not have got that'


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'answers, tries, error, title',
    [
        ([500, 500, 503], 3, 'HTTP 503', 'ChatGPT may not have got that'),
        ([429], 1, 'HTTP 429', 'ChatGPT is at its limit'),
        ([403], 1, 'HTTP 403', 'ChatGPT is not connected'),
        ([410], 1, 'HTTP 410', 'ChatGPT is not connected'),
    ],
)
async def test_the_person_hears_about_a_press_that_did_not_arrive(db, outside, answers, tries, error, title):
    chat = await _subscribe()
    outside.answers = list(answers)
    assert await _press(db) == 'pending'
    assert len(outside.requests) == 1 + tries
    outside.pushes.assert_awaited_once()
    intent = outside.pushes.await_args.args[0]
    assert (intent.user_id, intent.title) == (UID, title)
    if error != 'HTTP 410':
        assert (_row(db, chat)['last_delivery_error'], _row(db, chat)['failed_count']) == (error, 1)


# --- Claude and the app's endpoints -----------------------------------------------------------------


@pytest.fixture
def app(db, outside, monkeypatch):
    api = FastAPI()
    api.include_router(routes.router)
    api.dependency_overrides[auth_endpoints.get_current_user_uid] = lambda: UID
    monkeypatch.setattr(auth_endpoints, '_enforce_rate_limit', lambda *_a, **_k: None)
    with TestClient(api) as client:
        yield client


def test_claude_is_saved_once_its_first_run_starts(app, db, outside):
    state = app.put('/v1/users/button-agents/claude', json={'pasted': PASTED})
    assert state.status_code == 200, state.text
    assert state.json()['lead_agent_key_id'] == 'agent:claude'
    [run] = outside.requests
    assert (run.headers['host'], run.url.path) == ('api.anthropic.com', f'/v1/claude_code/routines/{ROUTINE}/fire')
    assert run.headers['authorization'] == f'Bearer {TOKEN}'
    assert json.loads(run.content) == {'text': 'This is a test from Omi.'}
    assert TOKEN not in str(db.docs) and TOKEN not in state.text
    assert outside.connected == [(UID, 'agent:claude')]

    assert app.portal.call(_press, db) == 'delivered'
    assert json.loads(outside.requests[1].content) == {'text': 'buy café milk'}

    after = app.delete('/v1/users/button-agents/claude').json()
    assert after['lead_agent_key_id'] is None and not button_agents_db.list_receivers(UID)


@pytest.mark.parametrize(
    'pasted, answers, status, detail',
    [
        (ROUTINE, [], 422, 'routine_token_missing'),
        (TOKEN, [], 422, 'routine_id_missing'),
        (PASTED, [400], 422, 'routine_rejected'),
        (PASTED, [401], 422, 'routine_rejected'),
        (PASTED, [404], 422, 'routine_rejected'),
        (PASTED, [529], 502, 'claude_unavailable'),
        (PASTED, [httpx.ReadTimeout('slow')], 502, 'claude_unavailable'),
    ],
)
def test_claude_details_that_do_not_work_are_not_saved(app, db, outside, pasted, answers, status, detail):
    outside.answers = list(answers)
    refused = app.put('/v1/users/button-agents/claude', json={'pasted': pasted})
    assert (refused.status_code, refused.json()['detail']) == (status, detail)
    assert not button_agents_db.list_receivers(UID) and _pointer(db) == (None, None)


@pytest.mark.parametrize(
    'failure, tries, title',
    [
        (httpx.ReadTimeout('slow'), 1, 'Claude may not have got that'),
        (httpx.ConnectError('refused'), 3, 'Claude did not get that'),
        (http_client.UnsafeWebhookURLError('Could not resolve hostname'), 3, 'Claude did not get that'),
        (500, 3, 'Claude did not get that'),
        (502, 1, 'Claude may not have got that'),
        (504, 1, 'Claude may not have got that'),
        (400, 1, 'Claude is not connected'),
        (401, 1, 'Claude is not connected'),
    ],
)
def test_claude_is_not_asked_twice_when_it_may_have_started(app, db, outside, failure, tries, title):
    app.put('/v1/users/button-agents/claude', json={'pasted': PASTED})
    outside.requests.clear()
    outside.answers = [failure] * tries
    assert app.portal.call(_press, db) == 'pending'
    assert len(outside.requests) == tries
    outside.pushes.assert_awaited_once()
    assert outside.pushes.await_args.args[0].title == title


@pytest.fixture(params=['claude', 'chatgpt'])
def hosted_receiver(request, app, outside, monkeypatch):
    # Both setup calls send a probe before the per-test account stub is installed.
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', MagicMock(return_value=False))
    if request.param == 'claude':
        assert app.put('/v1/users/button-agents/claude', json={'pasted': PASTED}).status_code == 200
        receiver = button_agents_db.CLAUDE_RECEIVER_ID
    else:
        receiver = app.portal.call(_subscribe)
    outside.requests.clear()
    return receiver


@pytest.mark.parametrize(
    'decisions, posts, waits',
    [([True], 0, []), ([False, True], 1, [2]), ([OSError(), OSError(), OSError()], 0, [2, 5])],
)
def test_hosted_delivery_check(app, db, outside, hosted_receiver, monkeypatch, decisions, posts, waits):
    check = MagicMock(side_effect=decisions)
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', check)
    breaker = MagicMock()
    monkeypatch.setattr(voice_inbox, 'get_webhook_circuit_breaker', breaker)
    before = dict(_row(db, hosted_receiver))
    outside.answers = [503]
    assert app.portal.call(_press, db) == 'pending'
    assert check.call_args_list == [call(UID, fresh=True)] * len(decisions)
    assert len(outside.requests) == posts
    assert outside.delays == waits
    assert _row(db, hosted_receiver) == before
    expected = 'failed' if not posts and waits else None
    assert db.docs[f'users/{UID}/messages/m1'].get('delivery_error') == expected
    breaker.assert_not_called()
    outside.pushes.assert_not_awaited()


@pytest.mark.parametrize('disconnected', [False, True])
def test_hosted_unavailable_check_keeps_receiver_result(app, db, outside, hosted_receiver, monkeypatch, disconnected):
    agent = voice_inbox.resolve_lead_agent(UID)
    assert agent is not None
    check = MagicMock(side_effect=[False, OSError(), OSError()])
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', check)
    if disconnected:
        # The first resolution routes the press, the second starts its first attempt.
        monkeypatch.setattr(voice_inbox, 'resolve_hosted_agent', MagicMock(side_effect=[agent, agent, None, None]))
    outside.answers = [503]
    assert app.portal.call(_press, db) == 'pending'
    assert len(outside.requests) == 1 and outside.delays == [2, 5]
    expected = 'unconfirmed' if agent.key_id == 'agent:chatgpt' else 'failed'
    assert db.docs[f'users/{UID}/messages/m1']['delivery_error'] == expected
    assert _row(db, hosted_receiver)['last_delivery_error'] == 'HTTP 503'
    outside.pushes.assert_awaited_once()


def test_hosted_disconnected_retries_check_before_notice(app, db, outside, hosted_receiver, monkeypatch):
    agent = voice_inbox.resolve_lead_agent(UID)
    assert agent is not None
    check = MagicMock(side_effect=[OSError(), False])
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', check)
    monkeypatch.setattr(voice_inbox, 'resolve_hosted_agent', MagicMock(side_effect=[agent, None, None]))
    assert app.portal.call(_press, db) == 'pending'
    assert outside.delays == [2] and outside.requests == []
    assert db.docs[f'users/{UID}/messages/m1']['delivery_error'] == 'not_connected'
    outside.pushes.assert_awaited_once()


def test_hosted_delivery_check_recovers(app, db, outside, hosted_receiver, monkeypatch):
    check = MagicMock(side_effect=[OSError(), False])
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', check)
    assert app.portal.call(_press, db) == 'delivered'
    assert check.call_args_list == [call(UID, fresh=True)] * 2
    assert len(outside.requests) == 1 and outside.delays == [2]
    assert _row(db, hosted_receiver)['delivered_count'] == 1
    outside.pushes.assert_not_awaited()


@pytest.mark.asyncio
async def test_hosted_delivery_check_interrupted_during_retry(db, outside, monkeypatch):
    receiver = await _subscribe()
    outside.requests.clear()
    before = dict(_row(db, receiver))
    check = MagicMock(side_effect=OSError())
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', check)
    monkeypatch.setattr(voice_inbox.asyncio, 'sleep', AsyncMock(side_effect=asyncio.CancelledError))
    with pytest.raises(asyncio.CancelledError):
        await _press(db)
    check.assert_called_once_with(UID, fresh=True)
    assert outside.requests == []
    assert db.docs[f'users/{UID}/messages/m1']['delivery_error'] == 'failed'
    assert _row(db, receiver) == before
    outside.pushes.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'first, expected, receiver_error',
    [
        (None, 'failed', None),
        (503, 'unconfirmed', 'HTTP 503'),
        (httpx.ConnectError('offline'), 'failed', 'ConnectError'),
    ],
)
async def test_hosted_cancel_during_check_preserves_delivery_state(
    db, outside, monkeypatch, first, expected, receiver_error
):
    receiver = await _subscribe()
    outside.requests.clear()
    before = dict(_row(db, receiver))
    if isinstance(first, httpx.ConnectError):
        addresses = [(2, 1, 6, '', (ip, 0)) for ip in ('93.184.216.34', '1.1.1.1')]
        monkeypatch.setattr(http_client.socket, 'getaddrinfo', lambda *_a, **_k: addresses)
    outside.answers = [first]
    checks = [None, asyncio.CancelledError()] if first is not None else [asyncio.CancelledError()]
    monkeypatch.setattr(voice_inbox, 'check_delivery', AsyncMock(side_effect=checks))
    with pytest.raises(asyncio.CancelledError):
        await _press(db)
    assert db.docs[f'users/{UID}/messages/m1']['delivery_error'] == expected
    if receiver_error:
        assert len(outside.requests) == 1
        assert _row(db, receiver)['last_delivery_error'] == receiver_error
        outside.pushes.assert_awaited_once()
    else:
        assert outside.requests == []
        assert _row(db, receiver) == before
        outside.pushes.assert_not_awaited()


def test_hosted_delivery_checks_each_address(app, db, outside, hosted_receiver, monkeypatch):
    check = MagicMock(side_effect=[False, True])
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', check)
    addresses = [(2, 1, 6, '', (ip, 0)) for ip in ('93.184.216.34', '1.1.1.1')]
    monkeypatch.setattr(http_client.socket, 'getaddrinfo', lambda *_a, **_k: addresses)
    outside.answers = [httpx.ConnectError('unreachable')]
    before = dict(_row(db, hosted_receiver))
    assert app.portal.call(_press, db) == 'pending'
    assert check.call_args_list == [call(UID, fresh=True)] * 2
    assert len(outside.requests) == 1 and outside.delays == []
    assert _row(db, hosted_receiver) == before
    outside.pushes.assert_not_awaited()


def test_hosted_delivery_check_before_disconnection_notice(app, db, outside, hosted_receiver, monkeypatch):
    check = MagicMock(side_effect=[True])
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', check)
    agent = voice_inbox.resolve_lead_agent(UID)
    assert agent is not None
    button_agents_db.delete_receiver(UID, hosted_receiver)
    app.portal.call(voice_inbox.deliver_voice_prompt, UID, agent, 'm1', 'test', datetime.now(timezone.utc))
    check.assert_called_once_with(UID, fresh=True)
    assert outside.requests == []
    outside.pushes.assert_not_awaited()


@pytest.mark.parametrize('decision', [True, OSError()])
def test_hosted_test_delivery_check(app, db, outside, hosted_receiver, monkeypatch, decision):
    check = MagicMock(side_effect=[decision])
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', check)
    before = dict(_row(db, hosted_receiver))
    tested = app.post('/v1/users/lead-agent/test').json()
    assert (tested['ok'], tested['error']) == (False, 'delivery_unavailable')
    check.assert_called_once_with(UID, fresh=True)
    assert outside.requests == []
    assert _row(db, hosted_receiver) == before
    outside.pushes.assert_not_awaited()


def test_the_person_chooses_between_agents_that_are_set_up(app, db, outside):
    refused = app.put('/v1/users/lead-agent', json={'key_id': 'agent:chatgpt'})
    assert (refused.status_code, refused.json()['detail']) == (400, 'ChatGPT is not set up for the button')
    app.portal.call(_subscribe)
    app.put('/v1/users/button-agents/claude', json={'pasted': PASTED})
    assert _pointer(db) == ('agent:claude', False)  # The last one set up, while the person chose none.

    chosen = app.put('/v1/users/lead-agent', json={'key_id': 'agent:chatgpt'}).json()
    assert chosen['lead_agent_key_id'] == 'agent:chatgpt' and _pointer(db)[1] is True
    assert [(agent['id'], agent['name'], agent['ready']) for agent in chosen['hosted_agents']] == [
        ('agent:chatgpt', 'ChatGPT', True),
        ('agent:claude', 'Claude', True),
    ]
    app.put('/v1/users/button-agents/claude', json={'pasted': PASTED})
    assert _pointer(db)[0] == 'agent:chatgpt'

    db.revoked.add('grant-1')  # The person disconnected ChatGPT, so Omi answers again.
    state = routes._lead_agent_state(UID).model_dump()
    assert state['lead_agent_key_id'] is None and not state['hosted_agents'][0]['ready']


def test_the_kill_switch_gives_every_press_back_to_omi(app, db, monkeypatch):
    lead_agent_db.set_lead_agent_key_id(UID, KEY)

    def lead():
        agent = voice_inbox.resolve_lead_agent(UID)
        return routes._lead_agent_state(UID).model_dump()['lead_agent_key_id'], agent and agent.key_id

    assert lead() == (KEY, KEY)
    monkeypatch.setenv(BUTTON_TO_AGENT_ENV, 'false')
    assert lead() == (None, None)
    monkeypatch.delenv(BUTTON_TO_AGENT_ENV)
    assert lead() == (KEY, KEY)  # The person's choice is still there.


def test_the_app_can_test_a_hosted_agent(app, db, outside):
    app.put('/v1/users/button-agents/claude', json={'pasted': PASTED})
    outside.answers = [429]
    tested = app.post('/v1/users/lead-agent/test').json()
    assert (tested['ok'], tested['error'], tested['agent_name']) == (False, 'HTTP 429', 'Claude')
    assert routes._lead_agent_state(UID).model_dump()['hosted_agents'][1]['last_delivery_error'] == 'HTTP 429'


def test_setup_steps_come_from_the_server(app):
    chatgpt = app.get('/v1/users/button-agents/chatgpt/setup').json()
    login, chat = chatgpt['url'].split('&next=')
    assert login == 'https://chatgpt.com/auth/login?no_universal_links=1'  # Signed out, the message reaches no plugin.
    typed = parse_qs(urlsplit(unquote(chat)).query)
    assert 'button.pressed' in chatgpt['message'] and typed['prompt'] == [chatgpt['message']]
    assert (typed['surface'], typed['no_universal_links']) == (['work'], ['1'])  # An iPhone stays in the browser.
    in_app = urlsplit(chatgpt['app_url'])
    assert (in_app.netloc, in_app.path) == ('chatgpt.com', '/')
    assert parse_qs(in_app.query) == {'surface': ['work'], 'prompt': [chatgpt['message']]}  # The app takes this one.

    claude = app.get('/v1/users/button-agents/claude/setup').json()
    page = urlsplit(claude['url'])
    assert 'routine-fire-payload' in claude['message']
    # Claude's Android app claims links to /code/routines, but not the login page.
    assert (page.netloc, page.path, page.fragment) == ('claude.ai', '/login', 'no_universal_links')
    assert parse_qs(page.query) == {'returnTo': ['/code/routines/new#no_universal_links']}
    assert claude['app_url'] is None  # The token is shown on the web only.

    assert app.get('/v1/users/button-agents/muse/setup').status_code == 404


@pytest.mark.asyncio
async def test_subscription_delivery_decision(db, outside, monkeypatch):
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', lambda uid, *, fresh: True)
    reply = await _rpc('events/subscribe', _subscription())
    assert outside.requests == []
    assert reply['error']['code'] == events.CALLBACK_ERROR
    assert outside.connected == []
