"""Record realtime usage with local Firestore and Redis and the real FastAPI router."""

import gzip
import json
import os
from pathlib import Path
import threading
from unittest.mock import patch

from parity.port_goldens import app as harness
from parity.port_goldens.snapshot import Emulator, changed_documents, loopback_emulator_host

CLOCK = '2026-01-02T03:04:05.125Z'
UID = 'uid-test-w1'
USER = 'users/' + UID
DAY = USER + '/llm_usage/2026-01-02'


def scenarios():
    openai_report = dict(provider='openai')
    gemini = dict(provider='gemini')
    turn = dict(
        openai_report,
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
    for name, opts in [
        ('wrong-auth', dict(auth='wrong')),
        ('flags', dict(seed={USER: dict(hidden=True, is_locked=True, deleted=True)})),
        ('malformed-row', dict(seed={USER: dict(subscription='bad')})),
        ('other-user', dict(seed={'users/somebody': dict(subscription=dict(plan='architect'))})),
        ('unauthenticated', dict(auth=False)),
        ('deleting', dict(seed={'account_deletions/' + UID: dict(wipe_status='pending_deletion')})),
        ('blocked', dict(seed=cap)),
        ('offline', dict(offline=True)),
        ('many', dict(seed={DAY[:-2] + f'{i:02}': dict(backend_chat=dict(quota_questions=1)) for i in range(1, 30)})),
        ('previous-month', dict(seed={USER + '/llm_usage/2025-12-31': cap[DAY]})),
        ('malformed-counter', dict(seed={DAY: dict(backend_chat=dict(quota_questions='bad'))})),
        ('ignored-query', dict(query=[['limit', '0'], ['offset', '1']])),
    ]:
        yield name, turn, opts
    for name, content_type in [('bad-json', 'application/json'), ('bad-text', 'text/plain')]:
        yield name, '{"provider":', dict(content_type=content_type)
    yield 'no-media', json.dumps(turn), {}
    yield 'vendor-json', json.dumps(turn), dict(content_type='application/vnd.test+json')
    yield 'bom', '\ufeff' + json.dumps(turn), dict(content_type='application/json')
    for label, body in [
        ('missing', {}),
        ('null', dict(provider=None)),
        ('type', dict(provider=42)),
        ('array', []),
        ('other', dict(provider='other')),
        ('uppercase', dict(PROVIDER='openai')),
        ('no-body', None),
        ('large', dict(turn, input_text_tokens=2**63)),
        ('negative-large', dict(turn, input_text_tokens=-(2**65))),
        ('overflow', dict(turn, input_text_tokens=2**63 - 1)),
        ('legacy-big', dict(turn, turn_id='', input_audio_tokens=2**64)),
        ('fraction-bool', dict(turn, context_cache_replaced=0.1)),
        ('bad-list', dict(turn, context_cache_replaced=[True])),
        ('ignored-model', dict(turn, model='invalid', dynamic_context_identity='unknown', stable_cache_identity='x')),
        ('other-case', dict(turn, provider='OPENAI')),
        ('cached-only', dict(turn, input_cached_tokens=100)),
        ('bad-number', dict(turn, context_cache_replaced=2)),
        ('float-bool', dict(turn, context_cache_replaced=1.0)),
        ('legacy-retry-start', dict(turn, turn_id='')),
        ('legacy-retry', dict(turn, turn_id='')),
        ('zero', openai_report),
        ('negative', dict(gemini, input_audio_tokens=-1)),
        ('mixed', turn),
        ('retry', turn),
        ('other_turn', dict(turn, turn_id='two')),
        ('legacy', dict(turn, turn_id='')),
        ('unknown', dict(turn, provider='other')),
        ('cached', dict(openai_report, input_cached_tokens=6)),
        ('gemini', dict(turn, provider='gemini')),
        ('round', dict(gemini, input_text_tokens=2)),
        ('negative_input', dict(turn, input_text_tokens=-2, output_text_tokens=-6)),
        ('ignore_extra', dict(gemini, extra=45, input_audio_tokens=3, context_cache_replaced='yes')),
        ('float', dict(openai_report, input_text_tokens=2.0)),
        ('bool', dict(openai_report, input_audio_tokens=True)),
        ('str', dict(openai_report, output_text_tokens='1')),
        ('bad_context', dict(openai_report, context_cache_replaced='bad')),
        (
            'multiple',
            dict(provider=False, input_text_tokens=None, model=2, context_plan_id=3, context_cache_replaced=None),
        ),
        ('turn_type', dict(openai_report, turn_id=2)),
    ]:
        yield label, body, dict(keep=label in ('retry', 'other_turn', 'legacy-retry'))
    for plan in ['basic', 'unlimited', 'architect', 'operator', 'plus', 'unlimited_v2', 'free', 'pro', 'unknown']:
        yield 'plan-' + plan, turn, dict(seed={USER: dict(subscription=dict(plan=plan, status='active'))})
    yield 'existing', turn, dict(
        seed={DAY: dict(other=4, desktop_chat=dict(cost_usd=1.5, call_count=3), backend_chat=dict(quota_questions=1))}
    )
    yield 'other-owner', turn, dict(seed={'users/somebody/llm_usage/2026-01-02': cap[DAY]})


def main():
    from redis import Redis
    from testing.firestore_operation_meter import install_firestore_meter, measure

    host, port = os.environ['REDIS_TEST_ADDR'].split(':')
    assert host == '127.0.0.1' and os.environ['REDIS_TEST_PASSWORD'] == 'backend-go-test'
    redis = Redis(host=host, port=int(port), password='backend-go-test')
    assert redis.ping() and not redis.dbsize()
    down = Redis(host=host, port=1, socket_connect_timeout=0.1, retry_on_error=[])
    harness.freeze_clock(harness.parse_instant(CLOCK))
    install_firestore_meter()
    cost = harness._Cost()
    harness._count_query_shape(cost)
    project = 'demo-desktop-realtime'
    emulator = Emulator(loopback_emulator_host(), project)
    blocked = harness._Blocked()
    stub = harness.ProviderStub([])
    try:
        app, cache = harness._hermetic_app(project, stub, blocked, 'desktop-realtime')
        from database import _client, redis_db
        from fastapi.testclient import TestClient
        from google.cloud.firestore_v1._helpers import encode_dict
        from google.cloud.firestore_v1.types import Document
        from google.protobuf.json_format import MessageToDict

        _client._customer_firestore_client = _client.db
        client = TestClient(app, raise_server_exceptions=False)

        def record(name, body, *, seed=None, keep=False, auth=True, offline=False, query=None, content_type=None):
            cache.flushdb()
            assert not redis.dbsize()
            if not keep:
                emulator.clear()
                emulator.seed(
                    {k: MessageToDict(Document.pb(Document(fields=encode_dict(v)))) for k, v in (seed or {}).items()}
                )
            before = emulator.dump()
            headers = [['Authorization', 'Bearer ' + harness.TEST_ADMIN_KEY + UID]] if auth else []
            if auth == 'wrong':
                headers = [['Authorization', 'malformed']]
            if content_type:
                headers.append(['Content-Type', content_type])
            when = dict(method='POST', path='/v2/realtime/usage', headers=headers, query=query or [])
            if body is not None:
                when['text' if isinstance(body, str) else 'json'] = body
            cost.counts.clear()
            store = down if offline else redis
            baseline = set(threading.enumerate())
            with measure(cost), patch.object(redis_db, 'r', store), patch.object(
                redis_db, '_REQUEST_DEADLINE_REDIS_CLIENT', store
            ):
                response = client.request('POST', when['path'], **harness._request_args(when))
                assert harness._quiesce(cost, baseline)
            assert not stub.calls and not stub.unmatched and not blocked.attempts
            assert not redis.dbsize() and not cache.dbsize()
            outcome = dict(
                cost=cost.summary(),
                status=response.status_code,
                headers=harness._response_headers(response),
                body=harness._response_body(response),
                firestore_after=changed_documents(before, emulator.dump()),
                redis_changed={},
            )
            print(name, response.status_code, cost.summary())
            return dict(
                id='desktop-realtime-' + name,
                given=dict(clock=CLOCK, firestore=before, redis_down=offline),
                when=when,
                then=outcome,
            )

        rows = [record(name, body, **opts) for name, body, opts in scenarios()]
        path = Path(__file__).with_name('usage.json.gz')
        path.write_bytes(gzip.compress(json.dumps(rows, separators=(',', ':'), sort_keys=True).encode(), mtime=0))
    finally:
        stub.close()


if __name__ == '__main__':
    main()
