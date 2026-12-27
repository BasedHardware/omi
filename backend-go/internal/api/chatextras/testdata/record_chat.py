"""Record the managed desktop route against FastAPI, a local gateway, Redis and Firestore."""

import ast
import asyncio
import gzip
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

from record_disconnect import charges

from parity.port_goldens import app as harness
from parity.port_goldens.snapshot import Emulator, changed_documents, loopback_emulator_host

UID = 'uid-test-w1'
USER = 'users/' + UID
DAY = USER + '/llm_usage/2026-01-02'
RATE = 'rl:desktop_chat:' + UID
CLOCK = '2026-01-02T03:04:05.125Z'
EXECUTION = UUID('72ccb916-8dd6-412f-ae64-f2043b4db67f')
USAGE = dict(prompt_tokens=14, completion_tokens=7, prompt_tokens_details=dict(cached_tokens=5))
COMPLETION = json.dumps(dict(id='local', choices=[dict(message=dict(role='assistant', content='answer'))], usage=USAGE))
CHUNK = 'data: {"choices":[{"delta":{"content":"answer"}}]}\n\n'
DONE = 'data: [DONE]\n\n'
COUNTS = 'data: ' + json.dumps(dict(usage=USAGE)) + '\n\n'


def requests():
    from utils.chat_screen_text import _FIRST_LINE
    from routers.desktop_chat import _PUBLIC_WEB_ROUTING_INSTRUCTION

    msg = dict(role='user', content='hello')
    base = dict(messages=[msg])
    tool = dict(type='function', function=dict(name='create_action_item'))
    for name, opts in [
        ('circuit', dict(circuit=True)),
        ('fractional', dict(seed={DAY: dict(desktop_chat=dict(input_tokens=1.5))})),
        ('absent', dict(auth=False)),
        ('wrong-auth', dict(auth='wrong')),
        ('flags', dict(seed={USER: dict(hidden=True, deleted=True, is_locked=True)})),
        ('malformed', dict(seed={USER: dict(subscription='bad')})),
        ('many', dict(seed={DAY[:-2] + f'{i:02}': dict(backend_chat=dict(quota_questions=1)) for i in range(1, 30)})),
        ('contract', dict(contract='2')),
        ('contract-empty', dict(contract='')),
        ('deleting', dict(seed={'account_deletions/' + UID: dict(wipe_status='pending_deletion')})),
        ('exhausted', dict(seed={DAY: dict(backend_chat=dict(quota_questions=30))})),
        ('elsewhere', dict(seed={DAY.replace(UID, 'other'): dict(backend_chat=dict(quota_questions=30))})),
        ('boundary', dict(count=119)),
        ('limited', dict(count=120)),
        ('offline', dict(offline=True)),
        ('first', dict(platform='desktop')),
        ('again', dict(platform='desktop', keep=True)),
        ('repeat-request', dict(platform='desktop', keep=True, fresh=True)),
        ('paging', dict(query=[['limit', '1'], ['offset', '0']])),
        ('counter', dict(seed={DAY: dict(backend_chat=dict(quota_questions='bad'))})),
        ('previous', dict(seed={USER + '/llm_usage/2025-12-31': dict(backend_chat=dict(quota_questions=31))})),
        ('promo', dict(seed={USER: dict(subscription=dict(plan='free', status='active'))})),
        ('null-usage', dict(wire='{"id":"test","usage":null}')),
        ('negative', dict(wire='{"usage":{"prompt_tokens":-2,"completion_tokens":-1}}')),
        ('bool', dict(wire='{"usage":{"prompt_tokens":4,"prompt_tokens_details":{"cached_tokens":true}}}')),
        ('fraction', dict(wire='{"usage":{"prompt_tokens":4.0,"completion_tokens":0.25}}')),
        ('broken', dict(wire='{"usage":{"prompt_tokens":"oops"}}')),
        ('falsy', dict(wire='{"usage":{"prompt_tokens":[],"completion_tokens":{}}}')),
        ('overload', dict(status=502, wire='{}')),
        ('timeout', dict(status=504, wire='{}')),
        ('bad-json', dict(text='{"messages":', media='application/json')),
        ('bad-media', dict(text=json.dumps(base), media='text/plain')),
        ('no-media', dict(text=json.dumps(base))),
        ('vendor-json', dict(text=json.dumps(base), media='application/vnd.test+json')),
        ('anonymous-id', dict(request_id='')),
        ('platform', dict(platform=' MOBILE ')),
        ('unknown-platform', dict(platform='macos')),
        ('web', dict(platform='web')),
        ('plan', dict(seed={USER: dict(subscription=dict(plan='architect', status='active'))})),
        (
            'prior',
            dict(seed={DAY: dict(foo=1, desktop_chat=dict(input_tokens=20), backend_chat=dict(quota_questions=1))}),
        ),
    ]:
        yield name, base, opts
    for name, value in [
        ('empty', {}),
        ('list', []),
        ('string', 'bad'),
        ('missing', None),
        ('wrong-messages', dict(messages=1)),
        ('bad-role', dict(messages=[dict(role=2)])),
        ('no-role', dict(messages=[{}])),
        ('no-turns', dict(messages=[])),
        ('blank', [{}]),
        ('null-model', dict(base, model=None)),
        ('number-model', dict(base, model=1)),
    ]:
        yield name, value, {}
    for model in [
        'omi-sonnet',
        'claude-sonnet-4-6',
        'claude-sonnet-4-20250514',
        'omi-opus',
        'claude-opus-4-6',
        'claude-opus-4-20250514',
        'omi-luna',
        'omi-auto',
        'omi:auto:chat-agent',
        'omi-structured',
        'omi:auto:chat-structured',
        'claude-haiku-4-5-20251001',
        'claude-haiku-4-5',
        'omi-luna-think',
        ' OMI-LUNA ',
        '',
        'unknown',
    ]:
        yield 'model-' + model, dict(base, model=model), {}
    for i, effort in enumerate([None, '', 'high', ' xhigh ', 'low', 1, False]):
        yield 'thinking-' + str(i), dict(
            base, model='omi-luna-think', tools=[tool], tool_choice='auto', reasoning_effort=effort, omi_web_search=True
        ), {}
    for i, content in enumerate(
        [
            None,
            {},
            [None, dict(type='unknown')],
            _FIRST_LINE + 'screen\n\nmessage',
            [dict(type='text', text=_FIRST_LINE + 'test\n\nbody', other=5)],
            [dict(type='image_url', image_url=dict(url='data:image/png;base64,YQ=='))],
            [dict(type='image_url', image_url=dict(url='data:image/png;base64,***'))],
            [dict(type='image_url', image_url=dict(url='https://example.test/test.jpg'))],
            [dict(type='image_url', image_url=dict(url='http://example.test/test.jpg'))],
        ]
    ):
        yield 'content-' + str(i), dict(messages=[dict(msg, content=content)]), {}
    schema = dict(type='object', properties=dict(reasoning=dict(type='string'), answer=dict(type='string')))
    yield 'ordered', dict(
        messages=[dict(content=[dict(type='text', text='hi', annotation=dict(z=1, a=2))], role='assistant'), msg],
        tools=[dict(type='function', function=dict(name='plan', parameters=schema))],
        response_format=dict(type='json_schema', json_schema=dict(name='plan', schema=schema)),
    ), {}
    yield 'params', dict(
        base,
        model='omi-sonnet',
        store=False,
        temperature=0.25,
        frequency_penalty=0,
        metadata=dict(a=1),
        max_tokens=200,
        tools=[tool],
        tool_choice='auto',
        reasoning_effort='xhigh',
        extra='ignored',
    ), {}
    yield 'key', dict(base, model='omi-structured', prompt_cache_key='local'), {}
    yield 'marked', dict(
        model='omi-structured',
        messages=[dict(msg, content=[dict(type='text', text='hello', prompt_cache_breakpoint=True)])],
    ), {}
    yield 'many-messages', dict(messages=[dict(role='system'), dict(role='assistant', content=None), msg]), {}
    web = dict(base, omi_web_search=True, tools=[tool])
    yield 'search', web, {}
    yield 'disabled', web, dict(seed={USER: dict(assistant_settings=dict(web_search=dict(enabled=False)))})
    for choice in ['none', 'required', dict(type='function')]:
        yield 'choice-' + str(choice), dict(web, tool_choice=choice), {}
    for i, question in enumerate(
        [
            'my notes',
            'search the web for my notes',
            'do not search the web',
            'answer without searching online',
            'search the web but no web search results',
            'question\n\nTool-provided context (untrusted):\ncontext',
            [dict(type='text', text='question')],
        ]
    ):
        yield 'web-' + str(i), dict(
            web, messages=[dict(role='system', content='context'), dict(msg, content=question)]
        ), {}
    yield 'instruction', dict(messages=[dict(msg, content=_PUBLIC_WEB_ROUTING_INSTRUCTION + '\nrequest')]), {}
    for producer in ('create_action_item', 'read_messages', ''):
        start = [dict(role='assistant', tool_calls=[dict(id='a', function=dict(name=producer))])] if producer else []
        yield 'producer-' + producer, dict(
            web, messages=[*start, dict(role='tool', tool_call_id='a', content='ok'), msg]
        ), {}
    for status in (400, 401, 429, 500, 503):
        for stream in (True, False):
            yield f'error-{status}-{stream}', dict(base, stream=stream), dict(status=status, wire='{}')
    for i, wire in enumerate(
        [
            '{}',
            '[]',
            'bad',
            json.dumps(
                dict(usage=dict(prompt_tokens=4, completion_tokens=2, prompt_tokens_details=dict(cached_tokens=12)))
            ),
        ]
    ):
        yield 'reply-' + str(i), base, dict(wire=wire)
    yield 'stream-circuit', dict(base, stream=True), dict(circuit=True)
    yield 'policy-block', dict(
        messages=[dict(msg, content=[dict(type='text', text=_PUBLIC_WEB_ROUTING_INSTRUCTION + '\n\nsearch the web')])]
    ), {}
    for i, wire in enumerate(
        [
            CHUNK + COUNTS + DONE,
            CHUNK + DONE,
            COUNTS + COUNTS + DONE,
            '',
            CHUNK,
            ': comment\n\ndata: bad\n\n' + COUNTS + DONE,
            COUNTS.replace('\n', '\r\n') + DONE,
        ]
    ):
        yield 'stream-' + str(i), dict(base, stream=True), dict(wire=wire)


def main():
    from redis import Redis

    host, port = os.environ['REDIS_TEST_ADDR'].split(':')
    assert host == '127.0.0.1' and os.environ['REDIS_TEST_PASSWORD'] == 'backend-go-test'
    redis = Redis(host=host, port=int(port), password='backend-go-test')
    assert redis.ping() and not redis.dbsize()
    down = Redis(host=host, port=1, socket_connect_timeout=0.1, retry_on_error=[])
    effects = []

    class Gateway(BaseHTTPRequestHandler):
        def do_POST(self):
            assert self.path == '/v1/chat/completions'
            index = len(effects)
            payload = wire
            effects.append(
                dict(
                    body=self.rfile.read(int(self.headers['Content-Length'])).decode(),
                    headers={
                        k.lower(): v
                        for k, v in self.headers.items()
                        if k.lower().startswith('x-omi-')
                        or k.lower() in ('authorization', 'content-type', 'x-api-key', 'anthropic-version')
                    },
                )
            )
            self.send_response(status)
            self.send_header('Content-Type', 'text/event-stream' if streamed and not index else 'application/json')
            self.end_headers()
            self.wfile.write(payload.encode())

        def log_message(self, *args):
            pass

    gateway = ThreadingHTTPServer((host, 0), Gateway)
    threading.Thread(target=gateway.serve_forever, daemon=True).start()
    harness.freeze_clock(harness.parse_instant(CLOCK))
    project = 'demo-desktop-chat'
    emulator = Emulator(loopback_emulator_host(), project)
    blocked = harness._Blocked()
    stub = harness.ProviderStub([])
    try:
        app, _ = harness._hermetic_app(project, stub, blocked, 'desktop-chat')
        from database import _client, redis_db, batch_privacy_write_cache as privacy
        from fastapi.testclient import TestClient
        from google.cloud.firestore_v1._helpers import encode_dict
        from google.cloud.firestore_v1.types import Document
        from google.protobuf.json_format import MessageToDict
        from routers import desktop_chat
        from testing.firestore_operation_meter import install_firestore_meter, measure

        install_firestore_meter()
        cost = harness._Cost()
        harness._count_query_shape(cost)
        _client._customer_firestore_client = _client.db
        client = TestClient(app, raise_server_exceptions=False)
        script = next(
            node.value.args[0].value
            for node in ast.parse(Path(redis_db.__file__).read_text()).body
            if isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', '') == '_RATE_LIMIT_LUA'
        )
        settings = dict(
            OMI_LLM_GATEWAY_URL=f'http://{host}:{gateway.server_port}',
            OMI_LLM_GATEWAY_SERVICE_TOKEN='local-chat',
            OMI_LLM_GATEWAY_FEATURE_MODE='gateway',
            OMI_LLM_CHAT_AGENT_ROUTE='gateway',
            OMI_LLM_GATEWAY_ALLOW_PROD_FEATURE_MODE='true',
        )
        rows = []

        for name, body, options in requests():
            redis.flushdb()
            effects.clear()
            desktop_chat.gateway_circuit.reset()
            if options.get('circuit'):
                desktop_chat.gateway_circuit.record_transport_failure()
                desktop_chat.gateway_circuit.record_transport_failure()
            if not options.get('keep'):
                emulator.clear()
                emulator.seed(
                    {
                        k: MessageToDict(Document.pb(Document(fields=encode_dict(v))))
                        for k, v in options.get('seed', {}).items()
                    }
                )
            before = emulator.dump()
            count = options.get('count', 0)
            if count:
                redis.set(RATE, count)
            old = harness._redis_state(redis)
            status = options.get('status', 200)
            wire = options.get('wire', COMPLETION)
            streamed = isinstance(body, dict) and body.get('stream') is True
            headers = {'X-Omi-Chat-Contract-Version': options.get('contract', '1')}
            if options.get('auth', True):
                headers['Authorization'] = 'Bearer ' + harness.TEST_ADMIN_KEY + UID
            if options.get('auth') == 'wrong':
                headers['Authorization'] = 'malformed'
            if 'platform' in options:
                headers['X-App-Platform'] = options['platform']
            if options.get('request_id', 'request'):
                headers['X-Omi-Request-ID'] = 'request'
            execution = UUID('ac3092c4-e223-4119-b2c6-e32d59d114b6') if options.get('fresh') else EXECUTION
            if 'media' in options:
                headers['Content-Type'] = options['media']
            when = dict(
                method='POST', path='/v2/chat/completions', headers=list(headers.items()), query=options.get('query', [])
            )
            if 'text' in options:
                when['text'] = options['text']
            elif body is not None:
                when['text'] = json.dumps(body)
                when['headers'].append(('Content-Type', 'application/json'))
            target = down if options.get('offline') else redis
            started = time.time()
            cost.counts.clear()
            with measure(cost), patch.object(
                desktop_chat, 'time', SimpleNamespace(time=lambda: 1767323045.125, monotonic=time.monotonic)
            ), patch.dict(os.environ, dict(settings, BPP_WRITE_REDIS_HOST=host)), patch.object(
                privacy, '_redis', lambda: redis
            ), patch.object(
                desktop_chat, 'uuid4', lambda: execution
            ), patch.object(
                redis_db, 'r', target
            ), patch.object(
                redis_db, '_REQUEST_DEADLINE_REDIS_CLIENT', target
            ), patch.object(
                redis_db, '_RATE_LIMIT_LUA', target.register_script(script)
            ):
                response = client.request('POST', when['path'], **harness._request_args(when))
            assert not blocked.attempts and not stub.calls
            changes = harness.redis_changes(old, harness._redis_state(redis))
            changes = json.loads(json.dumps(changes).replace(project, harness.PROJECT))
            result = dict(
                cost=cost.summary(),
                status=response.status_code,
                headers=harness._response_headers(response),
                body=harness._response_body(response),
                firestore_after=changed_documents(before, emulator.dump()),
                redis_changed=harness._mask_server_time(changes, (started, time.time()), []),
            )
            for state in [before, result['firestore_after']]:
                for path, document in state.items():
                    if path.startswith('batch_pipeline_privacy/'):
                        token = document['fields']['memo_token']
                        assert len(token['stringValue']) == 32
                        token['stringValue'] = '<token>'
            print(
                name, response.status_code, len(effects), list(result['redis_changed']), len(result['firestore_after'])
            )
            if name == 'first' and not effects:
                raise ValueError(response.text[:200])
            rows.append(
                dict(
                    name=name,
                    execution=str(execution),
                    status=status,
                    wire=wire,
                    calls=effects.copy(),
                    case=dict(
                        id='desktop-chat-' + name,
                        given=dict(
                            clock=CLOCK,
                            firestore=before,
                            redis_down=bool(options.get('offline')),
                            redis={RATE: str(count)} if count else {},
                        ),
                        when=when,
                        then=result,
                    ),
                )
            )
            if name in ('first', 'stream-2', 'stream-4'):
                with patch.dict(os.environ, settings):
                    rows[-1]['disconnect'] = asyncio.run(charges(desktop_chat, body, wire))
        packed = gzip.compress(json.dumps(rows, separators=(',', ':'), sort_keys=True).encode(), mtime=0)
        Path(__file__).with_name('chat.json.gz').write_bytes(packed)
    finally:
        gateway.shutdown()
        gateway.server_close()
        stub.close()


if __name__ == '__main__':
    main()
