"""Record the managed desktop route against FastAPI, a local gateway, Redis and Firestore."""

import ast
import base64
import gzip
import json
from itertools import chain
from types import SimpleNamespace
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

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
    yield 'many', dict(messages=[dict(role='system'), dict(role='assistant', content=None), msg]), {}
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


def reply(reason='end_turn', text='reply', tools=False, searches=0):
    content = [dict(type='text', text=text)] if text else []
    if tools:
        content.append(dict(type='tool_use', id='tool1', name='write', input={'title': 'a&b'}))
    usage = dict(input_tokens=15, output_tokens=8, cache_read_input_tokens=4, cache_creation_input_tokens=1)
    if searches:
        usage.update(server_tool_use=dict(web_search_requests=searches))
    return dict(
        id='msg-1',
        type='message',
        role='assistant',
        model='claude-sonnet-4-6',
        content=content,
        stop_reason=reason,
        stop_sequence=None,
        usage=usage,
    )


def events(reason='end_turn', tools=False, searches=0):
    def frame(kind, **fields):
        return 'event: ' + kind + '\ndata: ' + json.dumps(dict(type=kind, **fields)) + '\n\n'

    message = reply(None, '', searches=searches)
    message['usage']['output_tokens'] = 1
    yield frame('message_start', message=message)
    yield frame('content_block_start', index=0, content_block=dict(type='text', text=''))
    yield frame('content_block_delta', index=0, delta=dict(type='text_delta', text='Héllo <&>!'))
    yield frame('content_block_stop', index=0)
    if tools:
        for i, name in enumerate(('read', 'write'), 1):
            yield frame(
                'content_block_start',
                index=i,
                content_block=dict(type='tool_use', id='id' + str(i), name=name, input={}),
            )
            for part in ('{"in":', '42}'):
                yield frame('content_block_delta', index=i, delta=dict(type='input_json_delta', partial_json=part))
            yield frame('content_block_stop', index=i)
    yield frame('message_delta', delta=dict(stop_reason=reason, stop_sequence=None), usage=dict(output_tokens=5))
    yield frame('message_stop')


def direct_cases():
    msg = dict(role='user', content='hello')
    base = dict(model='omi-sonnet', messages=[msg])
    tool = dict(type='function', function=dict(name='write'))
    call = dict(id='a', function=dict(name='write', arguments='{"data":1}'))
    start = dict(role='assistant', tool_calls=[call])
    end = dict(role='tool', tool_call_id='a', content='ok')
    text = dict(role='assistant', content='answer')
    for name, opts in [
        ('first', {}),
        ('absent', dict(auth=False)),
        ('platform', dict(platform='desktop')),
        ('deleting', dict(seed={'account_deletions/' + UID: dict(wipe_status='pending_deletion')})),
        ('exhausted', dict(seed={DAY: dict(backend_chat=dict(quota_questions=30))})),
        ('limit', dict(count=120)),
        ('offline', dict(offline=True)),
    ]:
        yield name, base, opts
    for model in [
        'omi-sonnet',
        'omi-opus',
        'claude-sonnet-4-6',
        'claude-opus-4-6',
        'claude-haiku-4-5',
        'claude-haiku-4-5-20251001',
        'claude-opus-4-20250514',
        'claude-sonnet-4-20250514',
        'omi-auto',
        ' OMI-SONNET ',
        'omi-luna-think',
        None,
        '',
    ]:
        yield 'model-' + str(model), dict(base, model=model), {}
    for i, turns in enumerate(
        [
            [],
            None,
            [1],
            [dict(role='x')],
            [dict(role='tool')],
            [dict(role='assistant', tool_calls=[{}])],
            [text],
            [start, end],
            [text, msg],
            [start, end, msg],
            [msg, end],
            [msg, start, end, end],
            [msg, start, msg, end],
            [msg, dict(start, content='take', tool_calls=[call, dict(call, id='b')]), end, msg],
            [msg, dict(start, tool_calls=[dict(call, function=dict(name='write', arguments='bad'))]), end],
            [dict(role='developer', content='old'), msg, dict(role='system', content='new'), text, msg],
            [dict(msg, content=[dict(type='text', text=''), dict(type='text', text='x')])],
            [
                dict(msg, content=[dict(type='image_url', image_url=dict(url=url))])
                for url in ('https://example.test/x', 'data:image/png;base64,YQ==')
            ],
            [dict(msg, content=[dict(type='image_url', image_url=dict(url='data:image/png;base64,**'))])],
        ]
    ):
        yield 'history-' + str(i), dict(base, messages=turns), {}
    for i, n in enumerate([None, False, 0, 1, 1.5, '1', 100000]):
        yield 'tokens-' + str(i), dict(base, temperature=0.25, max_tokens=n), {}
    yield 'max', dict(base, max_tokens=10, max_completion_tokens=99, temperature=True), {}
    for i, choice in enumerate(
        [None, 'none', 'auto', 'required', dict(type='function', function=dict(name='write')), 1]
    ):
        yield 'tool-' + str(i), dict(base, tools=[tool], tool_choice=choice, omi_web_search=True), {}
    yield 'web', dict(base, omi_web_search=True), dict(wire=json.dumps(reply(searches=3)))
    yield 'web-disabled', dict(base, omi_web_search=True), dict(
        seed={USER: dict(assistant_settings=dict(web_search=dict(enabled=False)))}
    )
    yield 'web-haiku', dict(base, model='claude-haiku-4-5', omi_web_search=True), {}
    for reason in ('tool_use', 'max_tokens', 'stop_sequence'):
        yield 'finish-' + reason, base, dict(wire=json.dumps(reply(reason, '', reason == 'tool_use')))
    ordered = reply('tool_use', '', True)
    ordered['content'][0]['input'] = {'z': 'a&b', 'a': {'z': '🧰', 'b': 4}}
    yield 'ordered-tool', base, dict(wire=json.dumps(ordered, ensure_ascii=False))
    yield 'named-tool', dict(base, tools=[tool], tool_choice=dict(type='function', function=dict(name='write'))), {}
    yield 'empty-tools', dict(base, tools=[], tool_choice='auto'), {}
    yield 'empty-content', dict(base, messages=[dict(msg, content='')]), {}
    yield 'unknown', dict(
        base, messages=[dict(msg, content='hello'), dict(role='assistant', tool_calls=[dict(id='a')])]
    ), {}
    yield 'zero', base, dict(wire=json.dumps(dict(reply(), usage=dict(input_tokens=0, output_tokens=0))))
    yield 'retry-timeout', base, dict(status=408, wire='{}')
    yield 'retry-conflict', base, dict(status=409, wire='{}')
    pause = json.dumps(reply('pause_turn', 'more', searches=1))
    for streamed in (False, True):
        request = dict(base, stream=streamed)
        opening = ''.join(events('pause_turn')) if streamed else pause
        for i, followups in enumerate(
            [[json.dumps(reply())], [pause, pause, json.dumps(reply('tool_use', '', True))], [pause] * 3]
        ):
            yield f'pause-{streamed}-{i}', request, dict(wire=opening, more=followups)
        for status in (400, 401, 429, 503):
            yield f'provider-{streamed}-{status}', request, dict(status=status, wire='{}')
    for i, wire in enumerate(
        [
            ''.join(events()),
            ''.join(events('tool_use', True)),
            ''.join(events('max_tokens', searches=2)),
            '',
            'event: error\ndata: {"type":"error","error":{"message":"bad"}}\n\n',
        ]
    ):
        yield 'sse-' + str(i), dict(base, stream=True), dict(wire=wire)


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
            assert self.path == ('/v1/messages' if direct else '/v1/chat/completions')
            index = len(effects)
            payload = more[index - 1] if 0 < index <= len(more) else wire
            effects.append(
                dict(
                    body=json.loads(self.rfile.read(int(self.headers['Content-Length']))),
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
        from utils.llm import clients
        from anthropic import AsyncAnthropic

        local = AsyncAnthropic(
            api_key='local-chat', base_url=f'http://{host}:{gateway.server_port}', max_retries=1, timeout=3
        )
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
        rows, results, calls, wires = [], [], [], []

        def idx(pool, value):
            if value not in pool:
                pool.append(value)
            return pool.index(value)

        for name, body, options in chain(requests(), (('direct-' + n, b, o) for n, b, o in direct_cases())):
            direct = name.startswith('direct-')
            settings['OMI_LLM_CHAT_AGENT_ROUTE'] = 'direct' if direct else 'gateway'
            more = options.get('more', [])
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
            wire = options.get('wire', json.dumps(reply()) if direct else COMPLETION)
            streamed = isinstance(body, dict) and body.get('stream') is True
            headers = {'X-Omi-Chat-Contract-Version': options.get('contract', '1')}
            if options.get('auth', True):
                headers['Authorization'] = 'Bearer ' + harness.TEST_ADMIN_KEY + UID
            if 'platform' in options:
                headers['X-App-Platform'] = options['platform']
            if options.get('request_id', 'request'):
                headers['X-Omi-Request-ID'] = 'request'
            target = down if options.get('offline') else redis
            started = time.time()
            with patch.object(clients, 'anthropic_client', clients._AnthropicClientProxy(local)), patch.object(
                desktop_chat, 'time', SimpleNamespace(time=lambda: 1767323045.125, monotonic=time.monotonic)
            ), patch.dict(os.environ, dict(settings, BPP_WRITE_REDIS_HOST=host)), patch.object(
                privacy, '_redis', lambda: redis
            ), patch.object(
                desktop_chat, 'uuid4', lambda: EXECUTION
            ), patch.object(
                redis_db, 'r', target
            ), patch.object(
                redis_db, '_REQUEST_DEADLINE_REDIS_CLIENT', target
            ), patch.object(
                redis_db, '_RATE_LIMIT_LUA', target.register_script(script)
            ):
                response = client.post('/v2/chat/completions', headers=headers, json=body)
            assert not blocked.attempts and not stub.calls
            changes = harness.redis_changes(old, harness._redis_state(redis))
            changes = json.loads(json.dumps(changes).replace(project, harness.PROJECT))
            result = dict(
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
            if name in ('first', 'direct-first') and not effects:
                raise ValueError(response.text[:200])
            rows.append(
                dict(
                    name=name,
                    headers=list(headers.items()),
                    body=body,
                    seed=before,
                    count=count,
                    direct=direct,
                    more=[idx(wires, m) for m in more],
                    down=bool(options.get('offline')),
                    status=status,
                    wire=idx(wires, wire),
                    result=idx(results, result),
                    calls=idx(calls, effects.copy()),
                )
            )
        data = dict(rows=rows, calls=calls, wires=wires, results=results)
        packed = gzip.compress(json.dumps(data, separators=(',', ':'), sort_keys=True).encode(), mtime=0)
        Path(__file__).with_name('chat.json').write_text(
            json.dumps({'encoding': 'gzip+base64', 'data': base64.b64encode(packed).decode()}) + '\n'
        )
    finally:
        gateway.shutdown()
        gateway.server_close()
        stub.close()


if __name__ == '__main__':
    main()
