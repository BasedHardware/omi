"""Synthetic recording transitions at outbound delivery boundaries."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import requests
from firebase_admin import messaging
from google.auth.credentials import AnonymousCredentials


def _source(fake_firestore):
    owner = fake_firestore.collection('users').document('123')
    owner.set({'uid': '123'}, merge=True)
    card = owner.collection('conversations').document('live')
    card.set({'status': 'completed'})
    return card


@pytest.mark.parametrize('initially_hidden', [False, True])
def test_summary_checks_each_reference_on_retry(client, fake_firestore, monkeypatch, initially_hidden):
    from utils import webhooks

    card = _source(fake_firestore)
    card.update({'home_hidden': initially_hidden})
    fake_firestore.collection('users').document('123').collection('conversations').document('other').set(
        {'status': 'completed'}
    )

    def receive(request):
        card.update({'home_hidden': True})
        return httpx.Response(503)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(receive)) as http:
            post = AsyncMock(wraps=http.post)
            monkeypatch.setattr(http, 'post', post)
            monkeypatch.setattr(webhooks, 'get_pinned_delivery_client', lambda: http)
            summary = {
                'id': 'day',
                'conversation_refs': [{'id': 'other'}],
                'highlights': [{'conversation_ids': ['live']}],
            }
            fake_firestore.collection('users').document('123').collection('daily_summaries').document('day').set(
                summary
            )
            with pytest.raises(webhooks._SourceRemoved):
                await webhooks._post_dev_webhook(
                    'day_summary_webhook',
                    'https://webhook.test/hook',
                    json={'summary_json': summary},
                    dlq_uid='123',
                    retry_delays=(0,),
                )
            assert post.await_count == int(not initially_hidden)

    asyncio.run(run())


def test_socket_revalidates_queued_reply(client, fake_firestore):
    from routers.listen.runtime import ListenSessionRuntime
    from models.message_event import ProactiveMessageEvent

    card = _source(fake_firestore)
    session = ListenSessionRuntime.__new__(ListenSessionRuntime)
    session.state = SimpleNamespace(active=True)
    session.request = SimpleNamespace(uid='123', websocket=AsyncMock())
    event = ProactiveMessageEvent(app_id='a', title='test', message='reply', conversation_id='live')

    async def run():
        assert await session.asend_event(event)
        queued = session.asend_event(event)
        card.update({'home_hidden': True})
        assert not await queued
        session.request.websocket.send_json.assert_awaited_once()

    asyncio.run(run())


@pytest.mark.parametrize('still_current', [True, False])
@pytest.mark.parametrize('kind', ['app', 'recap'])
def test_fcm_rechecks_after_retryable_response(client, fake_firestore, monkeypatch, still_current, kind):
    from utils import app_integrations, notifications
    from utils.conversations import transcript_delivery

    card = _source(fake_firestore)
    service = messaging._MessagingService(
        SimpleNamespace(
            project_id='test',
            credential=SimpleNamespace(get_credential=AnonymousCredentials),
            options={'httpTimeout': 2},
        )
    )
    monkeypatch.setattr(messaging, '_get_messaging_service', lambda app: service)
    monkeypatch.setattr(notifications.notification_db, 'get_all_tokens', lambda *_: ['synthetic'])
    requests_sent = []

    def post(adapter, request, **kwargs):
        requests_sent.append(request.method)
        if not still_current:
            card.update({'home_hidden': True})
        reply = requests.Response()
        reply.status_code = 503 if len(requests_sent) == 1 else 200
        reply._content = b'{"name":"test"}'
        reply._content_consumed = True
        return reply

    monkeypatch.setattr(requests.adapters.HTTPAdapter, 'send', post)
    if kind == 'recap':
        from utils.other.notifications import _deliver_current_day_summary
        from contextlib import nullcontext

        fake_firestore.collection('users').document('123').collection('conversations').document('other').set(
            {'status': 'completed'}
        )
        summary = {
            'id': 'summary',
            'conversation_refs': [{'id': 'other'}],
            'highlights': [{'conversation_ids': ['live']}],
        }
        fake_firestore.collection('users').document('123').collection('daily_summaries').document('summary').set(
            summary
        )
        with nullcontext() if still_current else pytest.raises(RuntimeError, match='no devices'):
            _deliver_current_day_summary('123', '2026-12-26', summary, ['synthetic'])
    else:
        asyncio.run(
            app_integrations.send_app_notification_async(
                '123',
                'test',
                'app',
                'synthetic reply',
                before_send=lambda: transcript_delivery.allowed('123', 'live', realtime=True),
            )
        )
    assert requests_sent == ['POST'] * (1 + int(still_current))


def test_listen_drains_without_waiting_for_integrations(client, monkeypatch):
    from routers.listen import transcripts

    async def run():
        release = asyncio.Event()
        calls = []

        async def wait_for_source(uid, segments, cid, **kwargs):
            calls.append(cid)
            await release.wait()

        monkeypatch.setattr(transcripts, 'trigger_realtime_integrations', wait_for_source)
        proc = transcripts.TranscriptProcessor.__new__(transcripts.TranscriptProcessor)
        proc.host = SimpleNamespace(
            request=SimpleNamespace(uid='123', source='omi'),
            client_kind='unknown',
            complete_live_transcription=MagicMock(),
            transcript_send=None,
            user_has_credits=True,
            pusher_enabled=False,
            onboarding_handler=None,
        )
        proc._deliver_segments = AsyncMock(return_value=True)
        proc._translate = AsyncMock()
        segment = SimpleNamespace(model_dump=lambda: {'id': 's', 'text': 'test'})
        for cid in ('first', 'next'):
            await asyncio.wait_for(
                proc._deliver_live_updates(SimpleNamespace(id=cid), [segment], [], [segment], cid), 1
            )
        assert proc._translate.await_count == 2 and calls == ['first']
        release.set()
        await asyncio.wait_for(proc._integration_worker, 1)
        assert calls == ['first', 'next']

    asyncio.run(run())


@pytest.mark.parametrize(
    'mutation,expected',
    [
        ({'status': ''}, 'deferred'),
        ({'sync_processing_hold': {'held': True}}, 'deferred'),
        ({'home_hidden': True}, 'withheld'),
        ({}, 'delivered'),
    ],
)
def test_claimed_delivery_requires_an_acknowledgement(client, fake_firestore, monkeypatch, mutation, expected):
    from utils import app_integrations as apps
    from utils.conversations.v3 import created

    card = _source(fake_firestore)
    fake_firestore.collection('users').document('123').collection('conversations').document('backing').set(
        {'status': 'completed', 'recording': True}
    )
    row = {
        'id': 'live',
        'status': 'completed',
        'v3_derived': True,
        'v3_notes_written': True,
        'v3_recording_ids': ['backing'],
    }
    card.set(row)
    app = MagicMock(id='app', uid='123', enabled=True)
    app.external_integration.webhook_url = 'https://app.test/hook'
    monkeypatch.setattr(apps, 'get_available_apps', lambda *args, **kw: [app])
    monkeypatch.setattr(apps, 'is_app_webhook_disabled', lambda *_: False)
    monkeypatch.setattr(apps, 'plugin_transport', lambda *_: None)
    monkeypatch.setattr(apps.redis_db, 'app_delivery_receipt', lambda *_: False)
    settle = MagicMock()
    monkeypatch.setattr(apps.redis_db, 'mark_app_delivery_settled', settle)
    monkeypatch.setattr(apps, 'conversation_to_dict', lambda c: {'id': c.id})
    monkeypatch.setattr(apps, 'redact_conversation_for_integration', lambda c: c)
    monkeypatch.setattr(created.writers, 'pending_created', lambda uid: ['live'])
    monkeypatch.setattr(created.writers, 'claim_created', lambda uid, cid: 1)
    monkeypatch.setattr(created.conversations_db, 'get_conversation', lambda *args: dict(row))
    monkeypatch.setattr(
        created,
        'deserialize_conversation',
        lambda d: SimpleNamespace(id=d['id'], source=None, discarded=False, is_locked=False),
    )
    wake = MagicMock()
    finish = MagicMock()
    monkeypatch.setattr(created, 'enqueue', wake)
    monkeypatch.setattr(created.writers, 'finish_created', finish)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={}))) as http:
            monkeypatch.setattr(apps, 'get_webhook_client', lambda: http)
            post = AsyncMock(wraps=http.post)
            monkeypatch.setattr(http, 'post', post)
            # Change only the fresh snapshot, keeping the claimed payload valid.
            get = type(card).get

            def read(ref, field_paths=None, **kw):
                if field_paths and 'sync_processing_hold.held' in field_paths:
                    field_paths = [*field_paths, 'sync_processing_hold']
                return get(ref, field_paths=field_paths, **kw)

            monkeypatch.setattr(type(card), 'get', read)
            card.set({**row, **mutation})
            sent = expected == 'delivered'
            assert await created.deliver('123') == int(sent)
            assert post.await_count == settle.call_count == int(sent)
            assert wake.call_count == int(expected == 'deferred')
            assert finish.call_count == 1
            assert finish.call_args.kwargs['delivered'] is sent
            for state in ('deferred', 'dropped', 'withheld'):
                assert finish.call_args.kwargs.get(state, False) is (expected == state)

    asyncio.run(run())
