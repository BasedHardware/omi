"""Record the desktop realtime HTTP routes with the customer client on the emulator."""

import ast
import base64
import gzip
import json
import os
from pathlib import Path
from unittest.mock import patch

from parity.port_goldens import app as harness
from parity.port_goldens.snapshot import Emulator, changed_documents, loopback_emulator_host

CLOCK = '2026-01-02T03:04:05.125Z'
UID = 'uid-test-w1'
USER = 'users/' + UID
DAY = USER + '/llm_usage/2026-01-02'


RATE = 'rl:realtime:session:' + UID


def scenarios():
    openai = dict(provider='openai')
    gemini = dict(provider='gemini')
    turn = dict(
        openai,
        turn_id='turn-1',
        input_text_tokens=10,
        input_audio_tokens=6,
        output_text_tokens=4,
        output_audio_tokens=11,
        input_cached_tokens=13,
        model='client',
        context_plan_id='plan',
    )
    cap = {DAY: dict(backend_chat=dict(quota_questions=30))}
    for route, body in [('session', openai), ('usage', turn)]:
        yield route, 'unauthenticated', body, dict(auth=False)
        yield route, 'deleting', body, dict(seed={'account_deletions/' + UID: dict(wipe_status='pending_deletion')})
        yield route, 'blocked', body, dict(seed=cap)
        yield route, 'missing', {}, {}
        yield route, 'null', dict(provider=None), {}
        yield route, 'type', dict(provider=42), {}
        yield route, 'array', [], {}
        yield route, 'other', dict(provider='other'), {}
        yield route, 'uppercase', dict(PROVIDER='openai'), {}
        yield route, 'no-body', None, {}
    for count in (359, 360, 361):
        yield 'session', 'limit-' + str(count), gemini, dict(count=count, reply=dict(name='synthetic-gemini'))
    yield 'session', 'limited-invalid', {}, dict(count=360)
    yield 'session', 'offline', openai, dict(offline=True)
    yield 'session', 'limited-deleting', openai, dict(
        count=360, seed={'account_deletions/' + UID: dict(wipe_status='pending_deletion')}
    )
    yield 'usage', 'offline', turn, dict(offline=True)
    for label, response in [
        ('success', dict(value='synthetic-one', expires_at=1900000000)),
        ('no_expiry', dict(value='synthetic-two')),
        ('null_expiry', dict(value='', expires_at=None)),
        ('text_expiry', dict(value='synthetic-three', expires_at='tomorrow')),
        ('missing_token', {}),
        ('bad_token', dict(value=5)),
        ('object', []),
    ]:
        yield 'session', label, openai, dict(reply=response)
    yield 'session', 'gemini', gemini, dict(reply=dict(name='synthetic-gemini'))
    yield 'session', 'gemini-missing', gemini, dict(reply={})
    yield 'session', 'no_key', openai, dict(configured=False)
    yield 'session', 'no_gemini', gemini, dict(configured=False)
    for status, code, message in [
        (400, 'INVALID_ARGUMENT', 'unknown'),
        (400, 'bad_code', 'quota exhausted'),
        (401, 'invalid_api_key', 'denied'),
        (403, 'PERMISSION_DENIED', 'denied'),
        (429, 'rate_limit_exceeded', 'wait'),
        (500, 'private', 'error'),
        (503, 'UNAVAILABLE', 'down'),
        (400, 'opaque', 'authentication error'),
    ]:
        yield 'session', f'error-{status}-{code}', gemini if code.isupper() else openai, dict(
            status=status, reply=dict(error=dict(code=code, message=message))
        )
    yield 'session', 'status', gemini, dict(status=403, reply=dict(error=dict(status='RESOURCE_EXHAUSTED')))
    yield 'session', 'plain', openai, dict(status=502, reply=dict(message='bad gateway'))
    for label, body in [
        ('zero', openai),
        ('negative', dict(gemini, input_audio_tokens=-1)),
        ('mixed', turn),
        ('retry', turn),
        ('other_turn', dict(turn, turn_id='two')),
        ('legacy', dict(turn, turn_id='')),
        ('unknown', dict(turn, provider='other')),
        ('cached', dict(openai, input_cached_tokens=6)),
        ('gemini', dict(turn, provider='gemini')),
        ('round', dict(gemini, input_text_tokens=2)),
        ('negative_input', dict(turn, input_text_tokens=-2, output_text_tokens=-6)),
        ('ignore_extra', dict(gemini, extra=45, input_audio_tokens=3, context_cache_replaced='yes')),
        ('float', dict(openai, input_text_tokens=2.0)),
        ('bool', dict(openai, input_audio_tokens=True)),
        ('str', dict(openai, output_text_tokens='1')),
        ('bad_context', dict(openai, context_cache_replaced='bad')),
        (
            'multiple',
            dict(provider=False, input_text_tokens=None, model=2, context_plan_id=3, context_cache_replaced=None),
        ),
        ('turn_type', dict(openai, turn_id=2)),
    ]:
        yield 'usage', label, body, dict(keep=label in ('retry', 'other_turn'))
    for plan in ['basic', 'unlimited', 'architect', 'operator', 'plus', 'unlimited_v2', 'free', 'unknown']:
        yield 'usage', 'plan-' + plan, turn, dict(seed={USER: dict(subscription=dict(plan=plan, status='active'))})
    yield 'usage', 'existing', turn, dict(
        seed={DAY: dict(other=4, desktop_chat=dict(cost_usd=1.5, call_count=3), backend_chat=dict(quota_questions=1))}
    )
    yield 'usage', 'other-owner', turn, dict(seed={'users/somebody/llm_usage/2026-01-02': cap[DAY]})


def main():
    import httpx
    from redis import Redis

    host, port = os.environ['REDIS_TEST_ADDR'].split(':')
    assert host == '127.0.0.1' and os.environ['REDIS_TEST_PASSWORD'] == 'backend-go-test'
    redis = Redis(host=host, port=int(port), password='backend-go-test')
    assert redis.ping() and not redis.dbsize()
    down = Redis(host=host, port=1, socket_connect_timeout=0.1, retry_on_error=[])

    harness.freeze_clock(harness.parse_instant(CLOCK))
    project = 'demo-desktop-realtime'
    emulator = Emulator(loopback_emulator_host(), project)
    blocked = harness._Blocked()
    stub = harness.ProviderStub([])
    try:
        app, _ = harness._hermetic_app(project, stub, blocked, 'desktop-realtime')
        from config import stt_cap_dispatch
        from database import _client, redis_db

        script = next(
            node.value.args[0].value
            for node in ast.parse(Path(redis_db.__file__).read_text()).body
            if isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', '') == '_RATE_LIMIT_LUA'
        )
        from fastapi.testclient import TestClient
        from google.cloud.firestore_v1._helpers import encode_dict
        from google.cloud.firestore_v1.types import Document
        from google.protobuf.json_format import MessageToDict

        assert not stt_cap_dispatch._BATCH_LANE_READY
        _client._customer_firestore_client = _client.db
        client = TestClient(app, raise_server_exceptions=False)
        target = httpx.URL(stub.url)
        transport = httpx.AsyncHTTPTransport.handle_async_request
        effects = []

        async def local(self, request):
            assert request.url.host in ('api.openai.com', 'generativelanguage.googleapis.com')
            key = request.headers.get('x-goog-api-key') or request.headers.get('Authorization')
            effects.append(dict(url=str(request.url), key=key, method=request.method, body=json.loads(request.content)))
            request.url = request.url.copy_with(scheme='http', host=target.host, port=target.port)
            return await transport(self, request)

        def record(
            route,
            name,
            body,
            *,
            seed=None,
            keep=False,
            reply=None,
            status=200,
            configured=True,
            auth=True,
            count=0,
            offline=False,
        ):
            redis.flushdb()
            limits = {RATE: str(count)} if count else {}
            if count:
                redis.set(RATE, count)
            old = harness._redis_state(redis)
            limiter = down if offline else redis
            if not keep:
                emulator.clear()
                emulator.seed(
                    {k: MessageToDict(Document.pb(Document(fields=encode_dict(v)))) for k, v in (seed or {}).items()}
                )
            before = emulator.dump()
            headers = [['Authorization', 'Bearer ' + harness.TEST_ADMIN_KEY + UID]] if auth else []
            when = dict(method='POST', path='/v2/realtime/' + route, headers=headers)
            if body is not None:
                when['json'] = body
            stub.rows[:] = [dict(lane='realtime', match=dict(method='POST'), respond=dict(status=status, json=reply))]
            effects.clear()
            env = (
                dict(OPENAI_API_KEY='local-openai', GEMINI_API_KEY='local-gemini')
                if configured
                else dict(OPENAI_API_KEY='', GEMINI_API_KEY='')
            )
            with patch.dict(os.environ, env), patch.object(
                httpx.AsyncHTTPTransport, 'handle_async_request', local
            ), patch.object(redis_db, 'r', limiter), patch.object(
                redis_db, '_REQUEST_DEADLINE_REDIS_CLIENT', limiter
            ), patch.object(
                redis_db, '_RATE_LIMIT_LUA', limiter.register_script(script)
            ):
                response = client.request('POST', when['path'], **harness._request_args(when))
            assert not stub.unmatched and not blocked.attempts and len(effects) == len(stub.calls)
            stub.calls.clear()
            after = emulator.dump()
            outcome = dict(
                status=response.status_code,
                headers=harness._response_headers(response),
                body=harness._response_body(response),
                firestore_after=changed_documents(before, after),
                redis_changed=harness.redis_changes(old, harness._redis_state(redis)),
            )
            print(
                route,
                name,
                response.status_code,
                len(effects),
                list(outcome['firestore_after']),
                list(outcome['redis_changed']),
            )
            return dict(
                id=route + '-' + name,
                given=dict(clock=CLOCK, env=env, firestore=before, redis=limits, redis_down=offline),
                when=when,
                then=outcome,
                effects=effects.copy(),
                status=status,
                reply=reply,
            )

        rows = [record(route, name, body, **opts) for route, name, body, opts in scenarios()]
        path = Path(__file__).with_name('realtime.json')
        data = {'rows': rows}
        for field in ('given', 'when', 'then', 'effects'):
            values = data[field] = []
            for row in rows:
                value = row[field]
                if value not in values:
                    values.append(value)
                row[field] = values.index(value)
        packed = gzip.compress(json.dumps(data, separators=(',', ':'), sort_keys=True).encode(), mtime=0)
        path.write_text(json.dumps({'encoding': 'gzip+base64', 'data': base64.b64encode(packed).decode()}) + '\n')
    finally:
        stub.close()


if __name__ == '__main__':
    main()
