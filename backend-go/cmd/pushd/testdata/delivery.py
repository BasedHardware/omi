"""Observe Python webhook effects at loopback HTTP, the notification boundary and local Redis."""
import hashlib
import json
import os
import threading
import time
import uuid
from types import SimpleNamespace
from datetime import datetime
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.parse import urlsplit

import httpx

SEGMENTS = [{'text': 'Olá 🎙', 'speaker_grouping_internal': 'hidden', 'start': 0.5},
            {'text': '二', 'words': [{'speaker': 'a'}], 'end': None}]
UID = 'pushd-wire'


@contextmanager
def endpoint():
    events = []
    responses = []
    keys = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers['content-length']))
            kind = self.headers['content-type']
            key = self.headers.get('Idempotency-Key')
            if key not in keys:
                keys.append(key)
            data = json.loads(body) if kind == 'application/json' else hashlib.sha256(body).hexdigest()
            events.append([self.path, kind, keys.index(key) if key else None, data])
            status, payload = responses[0]
            if len(responses) > 1:
                responses.pop(0)
            self.send_response(status)
            self.end_headers()
            if status != 204:
                self.wfile.write(json.dumps(payload).encode())

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()

        def target(url):
            parts = urlsplit(url)
            assert parts.netloc == 'delivery.invalid'
            return (f'http://127.0.0.1:{server.server_port}{parts.path}?{parts.query}',
                    {'headers': {}, 'extensions': {}})

        try:
            yield target, events, responses, keys
        finally:
            server.shutdown()
            thread.join()


async def developer(redis_db):
    from database import webhook_health
    from models.users import WebhookType
    from utils import webhooks as hooks

    webhook_health.r = r = redis_db.r
    rows = []
    with endpoint() as (target, calls, responses, keys), patch.dict(os.environ, DEV_WEBHOOK_RETRY_DELAYS='0,0'), \
            patch.object(hooks, 'safe_request_targets', lambda url: [target(url)]):
        async with httpx.AsyncClient() as client:
            with patch.object(hooks, 'get_pinned_delivery_client', return_value=client):
                for kind in [WebhookType.realtime_transcript, WebhookType.audio_bytes]:
                    audio = kind == WebhookType.audio_bytes
                    for name, statuses in [('success', [200]), ('short', [200]), ('empty', [204]),
                                           ('retry', [503, 200]), ('limited', [429, 200]),
                                           ('rejected', [400]), ('exhausted', [500]), ('disable', [403]),
                                           ('off', [200]), ('unset', [200])]:
                        responses.clear()
                        keys.clear()
                        calls.clear()
                        message = '12345' if name == 'short' else '12345🎙'
                        responses.extend((s, {'message': message}) for s in statuses)
                        setting = f'https://delivery.invalid/{name}?flag=&uid=old&source=a+b'
                        if audio:
                            setting += ',3'
                        if name == 'unset':
                            setting = ''
                        health = f'dev_webhook_health:{UID}:{kind.value}'
                        dlq = f'dev_webhook_dlq:{UID}'
                        r.delete(health, dlq)
                        if name == 'disable':
                            r.hset(health, 'failure_count', 99)
                        (redis_db.disable_user_webhook_db if name == 'off' else redis_db.enable_user_webhook_db)(UID, kind)
                        redis_db.set_user_webhook_db(UID, kind, setting)
                        notifications = []
                        with patch.object(hooks, 'send_notification', lambda *args: notifications.append(args)):
                            if audio:
                                await hooks.send_audio_bytes_developer_webhook(UID, 8000, bytearray(b'xy' * 17000))
                            else:
                                await hooks.realtime_transcript_webhook(UID, SEGMENTS)
                        assert bool(calls) == (name not in ('off', 'unset'))
                        state = {k.decode(): v.decode() for k, v in r.hgetall(health).items()}
                        for key in ['last_success_at', 'last_failure_at']:
                            if state.get(key):
                                state[key] = 'now'
                        letters = [json.loads(item) for item in r.lrange(dlq, 0, -1)]
                        for letter in letters:
                            del letter['failed_at']
                            letter['idempotency_key'] = keys.index(letter['idempotency_key'])
                        rows.append(dict(name=name, kind=kind.value, statuses=statuses, message=message, setting=setting,
                                         then=dict(calls=calls.copy(), notifications=notifications, health=state,
                                                   enabled=redis_db.user_webhook_status_db(UID, kind), letters=letters)))
    return dict(segments=SEGMENTS, cases=rows)


async def applications(redis_db, apps):
    import asyncio
    from database.account_deletion_marker import account_deletion_document
    from database.chat import decrypt_message_payload
    from fastapi import FastAPI
    from routers import pushd_app_integrations as sync
    from utils import app_integrations as direct

    api = FastAPI()
    api.include_router(sync.router)
    api.dependency_overrides[sync._authorize_pushd_app_integrations] = lambda: None
    r = redis_db.r
    rows = []
    pcm = b'xy' * 32000
    pending = []
    start = sync.start_background_task

    def track(coro, *, name):
        task = start(coro, name=name)
        if name in ('pushd_realtime_app_integrations', 'pushd_realtime_audio_bytes'):
            pending.append(task)
        return task

    def invoke(prompt):
        prompts.append(prompt)
        return SimpleNamespace(content='tiny' if name == 'tiny' else 'proactive hello')

    async def notify(intent):
        capture(intent)

    def capture(intent):
        data = dict(intent.data)
        assert uuid.UUID(data.pop('id')).version == 4
        assert datetime.fromisoformat(data.pop('created_at')).tzinfo
        notifications.append([intent.user_id, intent.title, intent.body, intent.source, intent.app_id, data])

    def chat(uid, seen):
        result = {}
        for snapshot in apps.db.collection('users').document(uid).collection('messages').stream():
            if snapshot.id in seen:
                continue
            seen.add(snapshot.id)
            message = decrypt_message_payload(snapshot.to_dict(), uid)
            assert message.pop('created_at') and message.pop('id')
            result[message['plugin_id']] = message
        return result

    def published(count):
        stream = []
        for _ in range(count):
            event = channel.get_message(timeout=2)
            assert event and event['type'] == 'message'
            stream.append(json.loads(event['data']))
        assert channel.get_message(timeout=.01) is None
        return sorted(stream, key=lambda item: item['app_id'])

    with r.pubsub() as channel, endpoint() as (target, calls, responses, _), patch.object(sync, 'start_background_task', track), \
            patch.object(direct, 'safe_request_target', target), patch.object(direct, 'dispatch_notification_async', notify):
        channel.subscribe(redis_db.PROACTIVE_MESSAGE_CHANNEL)
        assert channel.get_message(timeout=2)['type'] == 'subscribe'
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api), base_url='http://sync') as service, \
                httpx.AsyncClient() as client:
            with (
                patch.object(direct, 'get_pinned_delivery_client', return_value=client),
                patch.object(direct, 'dispatch_notification', capture),
                patch.object(direct, 'get_llm', return_value=SimpleNamespace(invoke=invoke)),
                patch('database.auth._firebase_get_user', return_value=None),
            ):
                proactive = ['proactive', 'empty', 'invalid', 'long', 'tiny', 'throttled', 'cap', 'both']
                for audio in [False, True]:
                    cases = ['one', 'many', 'disabled', 'rejected', 'short', 'deleting']
                    for name in cases if audio else cases + proactive:
                        uid = f'wire-{"pcm" if audio else "text"}-{name}'
                        ids = [uid + str(i) for i in range(2 if name == 'many' else 1)]
                        apps.db.collection('users').document(uid).set({'private_cloud_sync_enabled': False})
                        for ident in ids:
                            app = dict(id=ident, uid=uid, name=ident, private=True, approved=True, image='',
                                       author='example', description='example', category='test',
                                       capabilities=['external_integration'], external_integration=dict(
                                           triggers_on='audio_bytes' if audio else 'transcript_processed',
                                           webhook_url=f'https://delivery.invalid/{ident}?uid=old&keep=1'))
                            if name in proactive:
                                app['capabilities'].append('proactive_notification')
                            apps.db.collection(apps.apps_collection).document(ident).set(app)
                            if name != 'disabled':
                                r.sadd(f'users:{uid}:enabled_plugins', ident)
                        if name == 'deleting':
                            account_deletion_document(uid).set({'wipe_status': 'in_progress'})

                        rate = f'{uid}:{ids[0]}:proactive_noti_sent_at'

                        def reset():
                            prompts.clear()
                            if name in proactive:
                                direct.mem_db.proactive_noti_sent_at.pop(f'{uid}:{ids[0]}', None)
                                r.delete(rate, daily)
                                if name == 'throttled':
                                    r.setex(rate, 30, int(time.time()))
                                if name == 'cap':
                                    r.setex(daily, 172800, direct.MAX_DAILY_NOTIFICATIONS)

                        def effects():
                            health = {}
                            for ident in ids:
                                key = f'app_webhook_health:{ident}:realtime'
                                health[ident] = {k.decode(): v.decode() for k, v in r.hgetall(key).items()
                                                 if not k.endswith(b'_at')}
                            state = dict(calls=sorted(calls), notifications=sorted(notifications), health=health)
                            if name in proactive:
                                state.update(prompts=list(prompts), throttled=r.ttl(rate) > 0,
                                             count=int(r.get(daily) or 0), expires=r.ttl(daily) > 0)
                            return state

                        calls.clear()
                        notifications = []
                        responses[:] = [(503 if name == 'rejected' else 200,
                                         {'message': 'short' if name == 'short' else 'hello there'})]
                        prompts = []
                        if name in proactive:
                            daily = redis_db._daily_notification_key(uid, direct._user_day_zone(uid))
                            prompt = 'x' * 128001 if name == 'long' else '   hello    there '
                            payload = {'empty': {}, 'invalid': 3}.get(name, {'prompt': prompt})
                            response_data = {'notification': payload}
                            if name == 'both':
                                response_data['message'] = 'hello there'
                            responses[:] = [(200, response_data)]
                        reset()
                        if audio:
                            await direct.trigger_realtime_audio_bytes(uid, 8000, bytearray(pcm))
                        else:
                            await direct.trigger_realtime_integrations(uid, SEGMENTS, 'c', client_kind='ios')
                        expected = effects()
                        seen = set()
                        messages = chat(uid, seen)
                        events = published(len(messages))
                        sends = not audio and name in ('one', 'many', 'proactive', 'both')
                        assert len(messages) == (len(ids) if sends else 0), (uid, expected)
                        assert len(calls) == (0 if name in ('disabled', 'deleting') else len(ids)), (uid, expected)
                        assert len(notifications) == len(messages) + int(name in ('long', 'both'))
                        assert len(prompts) == int(name in ('tiny', 'proactive', 'both'))
                        reset()
                        for ident in ids:
                            r.delete(f'app_webhook_health:{ident}:realtime')

                        calls.clear()
                        notifications.clear()
                        pending.clear()
                        path = '/internal/pushd/realtime-' + ('audio-bytes' if audio else 'integrations')
                        payload = dict(uid=uid, request_id='session:1', client_kind='ios', conversation_id='c',
                                       segments=SEGMENTS)
                        if audio:
                            headers = {'content-type': 'application/octet-stream', 'x-pushd-uid': uid,
                                       'x-pushd-sample-rate': '8000'}
                            response = await service.post(path, content=pcm, headers=headers)
                            request = dict(headers=headers, sha256=hashlib.sha256(pcm).hexdigest())
                        else:
                            response = await service.post(path, json=payload)
                            request = dict(headers={'content-type': 'application/json'}, json=payload)
                        assert response.status_code == (410 if name == 'deleting' and not audio else 202), response.text
                        await asyncio.wait_for(asyncio.gather(*pending), 10)
                        assert expected == effects(), (uid, expected, effects())
                        result = dict(uid=uid, path=path, request=request, status=response.status_code,
                                      response=response.json(), effects=expected)
                        assert events == published(len(messages))
                        routed = chat(uid, seen)
                        direct_links = {k: v.pop('memories_id') for k, v in messages.items()}
                        sync_links = {k: v.pop('memories_id') for k, v in routed.items()}
                        assert messages == routed, (messages, routed)
                        if messages:
                            result.update(messages=messages, published=events, direct_links=direct_links, sync_links=sync_links)
                        if not audio:
                            owner = sync.claims._owner_ref(apps.db, uid, payload['request_id']).get()
                            state = r.hgetall(sync.claims._key(uid, payload['request_id']))
                            if name == 'deleting':
                                assert not owner.exists and not state
                            else:
                                assert owner.get('owner_epoch') == 1 and state[b'state'] == b'done'
                                result['epoch'] = owner.get('owner_epoch')
                                result['claim'] = {k.decode(): v.decode() for k, v in state.items()
                                                   if k.startswith(b'effect:') or k == b'state'}
                                duplicate = await service.post(path, json=payload)
                                assert duplicate.status_code == 202 and duplicate.json() == {'outcome': 'duplicate'}
                                assert len(pending) == 1 and expected == effects()
                                assert not chat(uid, seen) and not published(0)
                                result['duplicate'] = duplicate.json()
                        rows.append(result)
    return rows


def settings(redis_db, apps):
    from database.users import get_user_private_cloud_sync_enabled
    from models.users import WebhookType
    from utils.apps import is_audio_bytes_app_enabled
    from utils.webhooks import get_audio_bytes_webhook_seconds

    for name, trigger in [('voice', 'audio_bytes'), ('text', 'transcript_processed')]:
        apps.db.collection(apps.apps_collection).document(name).set(
            {'id': name, 'external_integration': {'triggers_on': trigger}}
        )
    docs = [None, {}] + [{'private_cloud_sync_enabled': v} for v in
                         [True, False, None, 0, 1, '', 'no', [], [1], {}, {'a': 1}]]
    rows = []
    for i, interval in enumerate([None, '', 'x', 'x,3', 'x,-2', 'x,0', 'x, 1_0 ', ',5', 'x,3,4',
                                  'x,１０', 'x,bad', 'x,2.0', 'x,1', 'x,1', 'x,1', 'x,1', 'x,1']):
        uid = f'pushd-settings-{i}'
        doc = docs[i % len(docs)]
        if doc is not None:
            apps.db.collection('users').document(uid).set(doc)
        status = ['false', 'True', None, b'\xff'][i - len(docs)] if i >= len(docs) else 'true'
        if status:
            redis_db.r.set(f'users:{uid}:developer:webhook_status:{WebhookType.audio_bytes}', status)
        if interval is not None:
            redis_db.set_user_webhook_db(uid, WebhookType.audio_bytes, interval)
        ids = [[], ['voice'], ['text'], ['text', 'voice'], [f'app{n}' for n in range(61)] + ['voice'],
               [f'app{n}' for n in range(31)]][i % 6]
        if ids:
            redis_db.r.sadd(f'users:{uid}:enabled_plugins', *ids)
        try:
            result = [get_audio_bytes_webhook_seconds(uid), is_audio_bytes_app_enabled(uid),
                      get_user_private_cloud_sync_enabled(uid)]
        except UnicodeDecodeError:
            result = None
        rows.append(dict(doc=doc, status='invalid' if isinstance(status, bytes) else status, interval=interval,
                         ids=ids, result=result))
    return rows


async def cadence(app, p, record, frame, uid):
    """Deliver a second transcript while the first dispatch takes longer than a flush interval."""
    import asyncio

    started, queued, done = asyncio.Event(), asyncio.Event(), asyncio.Event()
    calls = []
    elapsed = 0
    wait = p.wait_for_event

    async def observe(event, seconds):
        nonlocal elapsed
        if asyncio.current_task().get_name().endswith(':transcripts'):
            elapsed += round(seconds * 1000)
        return await wait(event, seconds)

    async def dispatch(*args):
        nonlocal elapsed
        calls.append(elapsed)
        if len(calls) == 1:
            started.set()
            await queued.wait()
            await asyncio.sleep(1.25)
            elapsed += 1250
        else:
            done.set()

    async def delayed(scope, receive, send):
        async def next_frame():
            msg = await receive()
            if msg.get('bytes') == second:
                await started.wait()
            if msg.get('bytes') == b'x':
                queued.set()
                await done.wait()
            return msg
        await app(scope, next_frame, send)

    first, second = [frame(102, {'segments': [{'text': text}]}) for text in ('first', 'second')]
    with patch.object(p, '_dispatch_transcript_item', dispatch), patch.object(p, 'wait_for_event', observe):
        async with asyncio.timeout(10):
            await record(delayed, p, 'slow', 'uid=' + uid, [first, second, b'x'])
    assert len(calls) == 2
    return calls
