"""Exercise desktop speech with real Redis Lua, Firestore and FFmpeg on silence."""

import ast
import base64
import hashlib
import json
import os
from pathlib import Path
from unittest.mock import patch

from parity.port_goldens import app as harness
from parity.port_goldens.snapshot import Emulator, loopback_emulator_host

UID = 'uid-test-w1'
CLOCK = '2026-01-02T03:04:05.125Z'
BURST = 'tts:burst:' + UID
DAILY = 'tts:chars:' + UID + ':'
SILENCE = base64.b64encode(bytes(960)).decode()


def event(data):
    return 'data: ' + json.dumps(data, separators=(',', ':')) + '\n\n'


def audio(mime='audio/L16;codec=pcm;rate=24000', data=SILENCE):
    return event(dict(candidates=[dict(content=dict(parts=[dict(inlineData=dict(mimeType=mime, data=data))]))]))


def scenarios():
    good = dict(text='Hello')
    yield 'no-auth', good, dict(auth=False)
    yield 'deleting', good, dict(deleting=True)
    for name, body in [
        ('missing', None),
        ('empty', {}),
        ('list', []),
        ('blank', dict(text=' \n')),
        ('types', dict(text=None, voice_id=1, instructions=[])),
        ('case', dict(TEXT='x')),
        ('long', dict(text='я' * 4097)),
        ('long-style', dict(good, instructions=' ' * 1025)),
        ('bad-voice', dict(good, voice_id='bad.voice')),
        ('voice-length', dict(good, voice_id='a' * 129)),
        ('ok', good),
        ('trim', dict(text='  Hello   ', instructions=' soft  ', voice_id='  CEDAR ')),
        ('extras', dict(good, instructions=None, voice_id=None, extra=2)),
        ('custom', dict(good, voice_id='unknown_-9')),
        ('unicode', dict(text='  猫✌ ', voice_id='中文')),
    ]:
        yield name, body, {}
    yield 'bounds', dict(text='a' * 4096, instructions='b' * 1024, voice_id='c' * 128), dict(keys=False)
    yield 'zone', good, dict(user=dict(time_zone='America/Los_Angeles', assistant_voice_id='Puck'))
    yield 'invalid-zone', good, dict(user=dict(time_zone='invalid', assistant_voice_id='invalid'))
    yield 'unsupported', good, dict(provider='bad')
    yield 'missing-key', good, dict(keys=False)
    yield 'down', good, dict(down=True)
    yield 'burst', good, dict(burst=20)
    yield 'burst-edge', good, dict(burst=19)
    yield 'expired', good, dict(burst=20, expired=True)
    yield 'daily-edge', good, dict(chars=49995)
    yield 'daily', good, dict(chars=49996)
    yield 'both', good, dict(chars=50000, burst=20)
    for name, wire in [
        ('malformed', 'data: bad'),
        ('empty-stream', ''),
        ('empty-event', 'data: []'),
        ('no-audio', event(dict(candidates=[]))),
        ('invalid', audio(data='bad!')),
        ('rate', audio('audio/l16;rate=16000')),
        ('stereo', audio('audio/l16;channels=2')),
        ('codec', audio('audio/l16;codec=mp3')),
        ('format', audio('audio/wav')),
        ('chunked', ':ping\n\n' + event({}) + audio() + audio().rstrip()),
        ('sse-auth', event(dict(error=dict(code=401)))),
        ('sse-limit', event(dict(error=dict(code=429)))),
        ('sse-bad', event(dict(error=dict(code=700)))),
    ]:
        yield name, good, dict(wire=wire)
    for status in (400, 401, 403, 429, 500):
        yield 'http-' + str(status), good, dict(status=status)
    for name, body, opts in [
        ('ok', good, {}),
        ('voice', dict(good, voice_id='nova', instructions=' soft '), {}),
        ('fallback', dict(good, voice_id='Kore'), {}),
        ('bad', dict(good, voice_id='*'), {}),
        ('key', good, dict(keys=False)),
        ('auth', good, dict(status=401)),
        ('down', good, dict(status=503)),
    ]:
        yield 'legacy-' + name, body, dict(provider='legacy', **opts)


def main():
    import httpx
    from redis import Redis

    harness.freeze_clock(harness.parse_instant(CLOCK))
    addr, port = os.environ['REDIS_TEST_ADDR'].split(':')
    assert addr == '127.0.0.1' and os.environ['REDIS_TEST_PASSWORD'] == 'backend-go-test'
    redis = Redis(host=addr, port=int(port), password='backend-go-test', decode_responses=True)
    assert redis.ping() and not redis.dbsize()
    offline = Redis(host=addr, port=1, retry_on_error=[])
    project = 'demo-speech'
    emulator = Emulator(loopback_emulator_host(), project)
    blocked = harness._Blocked()
    stub = harness.ProviderStub([])
    try:
        app, cache = harness._hermetic_app(project, stub, blocked, 'desktop-speech')
        from database import redis_db
        from fastapi.testclient import TestClient
        from google.cloud.firestore_v1._helpers import encode_dict
        from google.cloud.firestore_v1.types import Document
        from google.protobuf.json_format import MessageToDict

        source = ast.parse(Path(redis_db.__file__).read_text())
        lua = next(
            ast.literal_eval(node.value.args[0])
            for node in source.body
            if isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', '') == '_TTS_RATE_LIMIT_LUA'
        )
        client = TestClient(app, raise_server_exceptions=False)
        rows, replies, calls, results = [], [], [], []

        def index(items, value):
            if value not in items:
                items.append(value)
            return items.index(value)

        def record(
            name,
            body,
            provider='gemini',
            wire=None,
            status=200,
            auth=True,
            keys=True,
            user=None,
            deleting=False,
            burst=0,
            expired=False,
            chars=0,
            down=False,
        ):
            redis.flushdb()
            cache.flushdb()
            emulator.clear()
            seed = {'users/' + UID: user} if user else {}
            if deleting:
                seed['account_deletions/' + UID] = dict(wipe_status='pending_deletion')
            emulator.seed({k: MessageToDict(Document.pb(Document(fields=encode_dict(v)))) for k, v in seed.items()})
            before = emulator.dump()
            if burst:
                redis.zadd(BURST, {str(i): 1767323045125 - (60000 if expired else 1) for i in range(burst)})
            if chars:
                redis.set(DAILY + '20260102', chars)
            if wire is None:
                wire = audio() if provider == 'gemini' else 'synthetic-mp3'
            effects = []

            async def respond(self, req):
                assert req.url.host in ('api.openai.com', 'generativelanguage.googleapis.com')
                key = req.headers.get('x-goog-api-key') or req.headers.get('Authorization')
                effects.append(dict(url=str(req.url), key=key, method=req.method, body=json.loads(req.content)))
                return httpx.Response(status, content=wire.encode(), request=req)

            env = dict(
                TTS_PROVIDER=provider,
                OPENAI_API_KEY='test-openai' if keys else '',
                GEMINI_API_KEY='test-gemini' if keys else '',
            )
            headers = {'Authorization': 'Bearer ' + harness.TEST_ADMIN_KEY + UID} if auth else {}
            script = (offline if down else redis).register_script(lua)
            with patch.dict(os.environ, env), patch.object(redis_db, '_TTS_RATE_LIMIT_LUA', script), patch.object(
                httpx.AsyncHTTPTransport, 'handle_async_request', respond
            ):
                response = client.post('/v1/tts/synthesize', headers=headers, json=body)
            assert emulator.dump() == before and not blocked.attempts and len(effects) <= 1
            daily = {k: [int(redis.get(k)), redis.ttl(k)] for k in redis.keys(DAILY + '*')}
            scores = redis.zrange(BURST, 0, -1, withscores=True)
            result = dict(
                status=response.status_code,
                headers=harness._response_headers(response),
                body=(
                    hashlib.sha256(response.content).hexdigest()
                    if response.status_code == 200
                    else harness._response_body(response)
                ),
                daily=daily,
                burst=len(scores),
                ttl=redis.ttl(BURST),
                last=int(scores[-1][1]) if scores else 0,
            )
            if isinstance(body, dict):
                for k, v in body.items():
                    if isinstance(v, str) and len(v) >= 128 and v == v[0] * len(v):
                        body[k] = dict(char=v[0], repeat=len(v))
            row = dict(
                name=name,
                body=body,
                result=index(results, result),
                call=index(calls, effects),
                reply=index(replies, dict(status=status, wire=wire.replace(SILENCE, '$silence'))),
            )
            row.update(
                {
                    k: v
                    for k, v in dict(
                        legacy=provider == 'legacy',
                        invalid=provider == 'bad',
                        noauth=not auth,
                        nokey=not keys,
                        docs=before,
                        burst=burst,
                        expired=expired,
                        chars=chars,
                        down=down,
                    ).items()
                    if v
                }
            )
            rows.append(row)
            print(name, result['status'], len(effects), daily)

        for name, body, opts in scenarios():
            record(name, body, **opts)
        data = dict(rows=rows, replies=replies, calls=calls, results=results)
        Path(__file__).with_name('speech.json').write_text(
            json.dumps(data, separators=(',', ':'), sort_keys=True) + '\n'
        )
    finally:
        stub.close()


if __name__ == '__main__':
    main()
