"""Record both desktop Gemini routes against a loopback gateway and real test stores."""

import ast
import base64
import gzip
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from parity.port_goldens import app as harness
from parity.port_goldens.snapshot import Emulator, changed_documents, loopback_emulator_host
from record_chat import UID, USER, CLOCK, EXECUTION

BURST = 'rl:desktop_gemini_burst:' + UID
DAILY = 'rl:desktop_gemini_daily:' + UID
MODEL = 'gemini-2.5-flash'
PRO = 'gemini-2.5-pro'
TARGET = 'gemini-3.8-flash'
EMBED = 'gemini-embedding-001'
LUNA = 'gpt-6-luna'
DEFAULT = 'generateContent'
STREAM = 'streamGenerateContent'
ONE = 'embedContent'
BATCH = 'batchEmbedContents'
TEXT = dict(contents=[dict(parts=[dict(text='Question')])])
PAID = {USER: dict(subscription=dict(plan='architect', status='active', current_period_end=1900000000))}
TOOLS = ['extract_task', 'search_similar', 'search_keywords', 'no_task_found', 'reject_task']
TASK = dict(TEXT, tools=[dict(functionDeclarations=[dict(name=v) for v in TOOLS])])
RESULT = dict(
    choices=[dict(message=dict(content='Hello'), finish_reason='stop')],
    usage=dict(prompt_tokens=2, completion_tokens=3, total_tokens=5),
)
DATA = json.dumps(dict(data=[dict(embedding=[0.5, -0.25, 1])]))
COMPLETION = json.dumps(RESULT)
END = 'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
CHUNK = 'data: {"choices":[{"delta":{"content":"猫 👋!"}}]}\n\n'


def cases():
    yield 'first', TEXT, {}
    for name, opts in [
        ('missing-auth', dict(auth=False)),
        ('deleting', dict(seed={'account_deletions/' + UID: dict(wipe_status='pending_deletion')})),
        ('missing', dict(seed={})),
        ('elsewhere', dict(seed={'users/other': PAID[USER]})),
        ('empty', dict(seed={USER: {}})),
        ('bad-plan', dict(seed={USER: dict(subscription={'plan': 'broken'})})),
        ('bad-path', dict(path='unknown')),
        ('bad-model', dict(model='other')),
        ('bad-action', dict(action='list')),
        ('bad-combo', dict(model=EMBED)),
        ('bad-generate', dict(action=BATCH)),
        ('query', dict(query='alt=sse')),
        ('forbidden', dict(query='Key=override')),
        ('oauth', dict(query='oauth_token=x')),
        ('access', dict(query='access_token=x')),
        ('boundary', dict(redis={BURST: '29', DAILY: '1499'})),
        ('burst', dict(redis={BURST: '30'})),
        ('daily', dict(redis={DAILY: '1500'})),
        ('offline', dict(down=True)),
        (
            'platform',
            dict(headers={'X-Omi-Lane': 'focus', 'X-Omi-Client-Platform': 'windows', 'X-Omi-Workload': 'maintenance'}),
        ),
        ('linux', dict(headers={'X-Omi-Client-Platform': 'linux', 'X-Omi-Lane': 'other'})),
        ('agent', dict(headers={'User-Agent': 'Omi-Windows/1000'})),
        ('mac', dict(headers={'X-App-Platform': 'macos', 'X-App-Build': '12500', 'X-App-Version': '0.12.500'})),
        ('stop', dict(headers={'X-Omi-Screen-Task-Gate': 'passed'}, stop=True)),
        (
            'low',
            dict(
                headers={
                    'X-Omi-Screen-Task-Gate': 'passed',
                    'X-App-Platform': 'macos',
                    'X-App-Build': '12434',
                    'X-App-Version': '0.12.434',
                }
            ),
        ),
        ('no-tasks', dict(headers={'X-Omi-Screen-Task-Gate': 'passed'})),
        (
            'tasks',
            dict(
                headers={'X-Omi-Screen-Task-Gate': 'passed'},
                seed={**PAID, USER + '/action_items/a': dict(completed=True)},
            ),
        ),
        ('strange', dict(headers={'X-Omi-Screen-Task-Gate': 'other'})),
    ]:
        yield name, TEXT, opts
    for plan in ['basic', 'operator', 'unlimited', 'plus', 'unlimited_v2', 'architect']:
        for end in [1750000000, 1900000000]:
            yield f'{plan}-{end}', TEXT, dict(
                seed={USER: dict(subscription=dict(plan=plan, status='active', current_period_end=end))}
            )
    for model in (MODEL, TARGET, PRO, 'gemini-3-flash-preview', 'gemini-3.1-flash-lite', 'gemini-2.5-flash-lite', LUNA):
        yield 'model-' + model, TEXT, dict(model=model)
        yield 'stream-' + model, TEXT, dict(model=model, stream=True, action=STREAM)
    for i, opts in enumerate(
        [
            {},
            dict(stream=True, action=STREAM),
            dict(redis={'screen_task:eligible:' + UID: '1'}),
            dict(redis={'screen_task:eligible:' + UID: '0'}),
            dict(pin=TARGET, redis={'screen_task:eligible:' + UID: '1'}),
        ]
    ):
        yield 'task-' + str(i), TASK, opts
    for model in (MODEL, LUNA):
        for i, body in enumerate(
            [
                {},
                [],
                dict(candidate_count=2),
                dict(generationConfig=dict(candidateCount='2')),
                dict(contents=[dict(role='system', parts=[dict(text='context')]), *TEXT['contents']]),
                dict(
                    TEXT, generationConfig=dict(temperature=0.5, topP=0.8, maxOutputTokens=10000, stopSequences=['end'])
                ),
                dict(
                    TEXT,
                    generation_config=dict(
                        max_output_tokens=42,
                        thinking_config=dict(thinking_level='low'),
                        response_mime_type='application/json',
                    ),
                ),
                dict(
                    TEXT,
                    generationConfig=dict(
                        responseSchema=dict(
                            type='OBJECT',
                            properties=dict(a=dict(type='ARRAY', items=dict(type='INTEGER', nullable=True))),
                        )
                    ),
                ),
                dict(
                    TEXT,
                    systemInstruction=dict(parts=[dict(text='s1'), dict(text='s2')]),
                    safetySettings=[{}],
                    cachedContent='drop',
                ),
                dict(
                    contents=[dict(parts=[dict(inline_data=dict(mime_type='image/png', data='YQ==')), dict(text='x')])]
                ),
                dict(
                    contents=[
                        dict(
                            role='model',
                            parts=[dict(functionCall=dict(name='write', args=dict(value=4)), thoughtSignature='s')],
                        ),
                        dict(parts=[dict(functionResponse=dict(name='write', response=dict(status='ok')))]),
                    ]
                ),
                dict(
                    TEXT,
                    tools=[
                        dict(
                            functionDeclarations=[dict(name='run', description='demo', parameters=dict(type='OBJECT'))]
                        )
                    ],
                    toolConfig=dict(functionCallingConfig=dict(mode='ANY', allowedFunctionNames=['run'])),
                ),
            ]
        ):
            yield f'body-{model}-{i}', body, dict(model=model)
    yield 'legacy', TEXT, dict(seed={USER: dict(subscription=dict(plan='free', status='active'))})
    yield 'current-promo', TEXT, dict(seed={USER: dict(subscription_promo=dict(plan='plus', expires_at=1900000000))})
    yield 'expired-promo', TEXT, dict(seed={USER: dict(subscription_promo=dict(plan='plus', expires_at=1700000000))})
    yield 'stale', TEXT, dict(redis={'vertex-reservations:v1:' + UID + ':bd8272b050bca48b': '{}'})
    yield 'old-client', TASK, dict(
        pin=TARGET,
        headers={
            'X-App-Platform': 'macos',
            'X-App-Build': '12434',
            'X-App-Version': '0.12.434',
            'X-Omi-Workload': 'extraction',
        },
        redis={'screen_task:eligible:' + UID: '1'},
    )
    yield 'no-auth-embed', {}, dict(auth=False, model=EMBED, action=ONE)
    yield 'plain-stream', TEXT, dict(action=STREAM)
    yield 'route-stream', TEXT, dict(stream=True)
    yield 'stream-unauth', TEXT, dict(stream=True, auth=False)
    yield 'stream-deleting', TEXT, dict(
        stream=True, seed={'account_deletions/' + UID: dict(wipe_status='pending_deletion')}
    )
    for status in (400, 401, 403, 429, 500, 502, 503, 504):
        for stream in (False, True):
            yield f'error-{status}-{stream}', TEXT, dict(
                status=status, stream=stream, wire=json.dumps(dict(error=dict(message='failed')))
            )
    yield 'timeout', TEXT, dict(status=504, wire=json.dumps(dict(error=dict(failure_class='timeout_before_output'))))
    call = dict(
        index=0,
        function=dict(name='write', arguments='{"title":"note"}'),
        extra_content=dict(google=dict(thought_signature='sig')),
    )
    for reason in ('length', 'content_filter', 'tool_calls', None):
        yield 'finish-' + str(reason), TEXT, dict(
            wire=json.dumps(dict(choices=[dict(message=dict(tool_calls=[call]), finish_reason=reason)]))
        )
    frame = 'data: ' + json.dumps(dict(choices=[dict(delta=dict(tool_calls=[call]))])) + '\n\n'
    for i, wire in enumerate(
        [CHUNK, END, '', 'data: bad\n\n' + END, frame + END, CHUNK + END, CHUNK + END.replace('stop', 'length')]
    ):
        yield 'sse-' + str(i), TEXT, dict(stream=True, action=STREAM, wire=wire)
    query = dict(content=dict(parts=[dict(text='text')]), taskType='RETRIEVAL_QUERY')
    document = dict(query, taskType='RETRIEVAL_DOCUMENT', title='Example')
    for plan in ['basic', 'operator', 'unlimited', 'plus', 'unlimited_v2', 'architect']:
        for i, b in enumerate([query, document]):
            yield f'embedding-{plan}-{i}', b, dict(
                model=EMBED,
                action=ONE,
                seed={USER: dict(subscription=dict(plan=plan, status='active', current_period_end=1900000000))},
            )
    for i, b in enumerate(
        [
            {},
            dict(query, taskType=1),
            dict(query, title=' '),
            dict(content=dict(parts=[dict(text='')])),
            dict(query, taskType=None),
            dict(query, taskType=' retrieval_query '),
            dict(query, task_type='OTHER'),
        ]
    ):
        yield 'embedding-' + str(i), b, dict(model=EMBED, action=ONE)
    yield 'local', query, dict(model=EMBED, action=ONE, headers={'X-Omi-Local-Embeddings': '1'}, seed={})
    yield 'document-mac', document, dict(model=EMBED, action=ONE, headers={'X-Omi-Client-Platform': 'macos'})
    for i, requests in enumerate(
        [[], [None], [{}], [query], [document, query], [query, document, query], [query] * 101]
    ):
        yield 'batch-' + str(i), dict(requests=requests), dict(model=EMBED, action=BATCH)
    for i, wire in enumerate(['{}', '{"data":[]}', '{"data":[{}]}', '{"data":[{"embedding":["invalid"]}]}']):
        yield 'invalid-vector-' + str(i), query, dict(model=EMBED, action=ONE, wire=wire)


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
            assert self.path in ('/v1/chat/completions', '/v1/embeddings')
            request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            effects.append(
                dict(
                    path=self.path,
                    body=request,
                    headers={
                        k.lower(): v
                        for k, v in self.headers.items()
                        if k.lower().startswith('x-omi-') or k.lower() in ('authorization', 'content-type')
                    },
                )
            )
            payload = wire
            if payload is None:
                payload = json.dumps(
                    dict(
                        data=[
                            dict(index=i, embedding=[i + 0.5, -0.25, 1]) for i in reversed(range(len(request['input'])))
                        ]
                    )
                )
            replies.append(payload)
            self.send_response(status)
            self.send_header('Content-Type', 'text/event-stream' if streamed else 'application/json')
            self.end_headers()
            self.wfile.write(payload.encode())

        def log_message(self, *args):
            pass

    gateway = ThreadingHTTPServer((host, 0), Gateway)
    threading.Thread(target=gateway.serve_forever, daemon=True).start()
    harness.freeze_clock(harness.parse_instant(CLOCK))
    project = 'demo-gemini'
    emulator = Emulator(loopback_emulator_host(), project)
    blocked = harness._Blocked()
    stub = harness.ProviderStub([])
    try:
        app, _ = harness._hermetic_app(project, stub, blocked, 'desktop-gemini')
        from database import _client, redis_db, batch_privacy_write_cache as privacy
        from fastapi.testclient import TestClient
        from google.cloud.firestore_v1._helpers import encode_dict
        from google.cloud.firestore_v1.types import Document
        from google.protobuf.json_format import MessageToDict
        from routers import desktop_proxy
        from redis.asyncio import Redis as AsyncRedis
        from utils.llm.vertex_reservation_state import ReservationState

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

        for name, body, options in cases():
            redis.flushdb()
            effects.clear()
            replies = []
            emulator.clear()
            emulator.seed(
                {
                    k: MessageToDict(Document.pb(Document(fields=encode_dict(v))))
                    for k, v in options.get('seed', PAID).items()
                }
            )
            before = emulator.dump()
            seed = options.get('redis', {})
            for k, v in seed.items():
                redis.set(k, v)
            old = harness._redis_state(redis)
            status = options.get('status', 200)
            streamed = options.get('stream', False)
            action = options.get('action', DEFAULT)
            wire = options.get('wire', None if action in (ONE, BATCH) else (CHUNK + END if streamed else COMPLETION))
            headers = {'X-Omi-Request-Id': str(EXECUTION), **options.get('headers', {})}
            if options.get('auth', True):
                headers['Authorization'] = 'Bearer ' + harness.TEST_ADMIN_KEY + UID
            target = down if options.get('down') else redis
            path = (
                '/v1/proxy/gemini'
                + ('-stream' if streamed else '')
                + '/'
                + options.get('path', 'models/' + options.get('model', MODEL) + ':' + action)
            )
            pin = options.get('pin', MODEL)
            stop = bool(options.get('stop'))
            started = time.time()
            with patch.dict(
                os.environ,
                dict(
                    settings,
                    BPP_WRITE_REDIS_HOST=host,
                    OMI_VERTEX_RESERVATION_PROJECT=UID,
                    OMI_VERTEX_PT_MODEL=pin,
                    SCREEN_TASK_STOP=str(stop),
                ),
            ), patch.object(privacy, '_redis', lambda: redis), patch.object(redis_db, 'r', target), patch.object(
                redis_db, '_REQUEST_DEADLINE_REDIS_CLIENT', target
            ), patch.object(
                redis_db, '_RATE_LIMIT_LUA', target.register_script(script)
            ):
                state = ReservationState()
                state._client = AsyncRedis(
                    host=host,
                    port=1 if target is down else int(port),
                    password='backend-go-test',
                    decode_responses=True,
                )
                with patch.object(desktop_proxy, 'reservation_state', state):
                    response = client.post(path, headers=headers, json=body, params=options.get('query', ''))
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
                for key, document in state.items():
                    if key.startswith('batch_pipeline_privacy/'):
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
                    headers=list(headers.items()),
                    body=body,
                    seed=before,
                    redis=seed,
                    pin=pin,
                    stop=stop,
                    path=path,
                    query=options.get('query', ''),
                    down=target is down,
                    status=status,
                    wires=[idx(wires, m) for m in replies],
                    result=idx(results, result),
                    calls=idx(calls, effects.copy()),
                )
            )
        data = dict(rows=rows, calls=calls, wires=wires, results=results)
        packed = gzip.compress(json.dumps(data, separators=(',', ':'), sort_keys=True).encode(), mtime=0)
        Path(__file__).with_name('gemini.json').write_text(
            json.dumps({'encoding': 'gzip+base64', 'data': base64.b64encode(packed).decode()}) + '\n'
        )
    finally:
        gateway.shutdown()
        gateway.server_close()
        stub.close()


if __name__ == '__main__':
    main()
