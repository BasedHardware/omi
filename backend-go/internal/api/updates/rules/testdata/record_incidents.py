"""Beta publisher scenarios for record_operators.py, using only the local provider stub."""

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
from unittest.mock import patch

from parity.port_goldens import app as harness

from record_beta import API, ASSETS, CONTROL, MANIFEST, POINTER, TAG, evidence


def incident_evidence(variant):
    rollout = variant.endswith('_rollout') or variant in ('rollout', 'collision', 'lower', 'rollout_existing')
    variant = variant.removesuffix('_rollout')
    rows = evidence(variant)
    if rollout:
        for asset in rows[API + 'releases/tags/' + TAG]['assets'][:2]:
            name = asset['name']
            rows[ASSETS + name] = dict(binary=name)
            asset['digest'] = 'sha256:' + hashlib.sha256(json.dumps(rows[ASSETS + name]).encode()).hexdigest()
        if variant == 'wrong_digest':
            rows[API + 'releases/tags/' + TAG]['assets'][0]['digest'] = 'sha256:' + 'e' * 64
    return rows


def record_incidents(client, redis, emulator, offline):
    from database import redis_db
    import httpx
    from database.redis_db import _generic_cache_key

    stub = harness.ProviderStub([])
    target = httpx.URL(stub.url)
    send = httpx.AsyncHTTPTransport.handle_async_request

    async def local(self, request):
        assert request.url.host in ('github.com', 'api.github.com')
        assert request.headers['authorization'] == 'Bearer local-github'
        request.url = request.url.copy_with(scheme='http', host=target.host, port=target.port)
        return await send(self, request)

    paths = [
        'github_releases_desktop',
        'desktop_update_pointer:macos:beta',
        'desktop_update_pointer:macos:beta:lkg',
        'desktop_update_pointer:macos:stable',
    ]
    keys = [_generic_cache_key(path) for path in paths]
    token = 'Bearer ' + harness.TEST_SECRETS['BETA_PROMOTION_TOKEN']
    emulator.clear()
    assert (
        client.post(
            '/v2/desktop/beta/candidates/reserve', json=dict(tag=TAG), headers={'Authorization': token}
        ).status_code
        == 200
    )
    assert (
        client.put(
            '/v2/desktop/beta/admission',
            json=dict(promotion_enabled=True),
            headers={'secret-key': harness.TEST_ADMIN_KEY},
        ).status_code
        == 200
    )
    ready = emulator.dump()
    cases, documents, payloads, outcomes = [], [], [], []

    def idx(items, value):
        if value not in items:
            items.append(value)
        return items.index(value)

    def incidents(committed):
        prior = 'v0.12.499+12499-macos'
        body = dict(
            operation='rollback',
            current_release_id=prior,
            target_release_id=TAG,
            expected_generation=1,
            actor='operator',
            reason='recovery',
            incident_url='https://github.com/BasedHardware/omi/issues/123',
            request_id='https://github.com/BasedHardware/omi/actions/runs/456/attempts/1',
        )
        seed = deepcopy(committed)
        seed[POINTER]['fields'].update(release_id=dict(stringValue=prior), build_number=dict(integerValue='12499'))
        result = record('rollback', seed, body, incident=True)
        record('repeat', result, body, incident=True)
        record('redis_down', seed, body, incident=True)
        record('redis_down_retry', result, body, incident=True)
        record('higher_cached', seed, body, incident=True)
        record('equal_cached', seed, body, incident=True)
        record('pending_cached', seed, body, incident=True)
        lower = deepcopy(seed)
        lower[POINTER]['fields']['build_number'] = dict(integerValue='12600')
        record('downgrade', lower, body, incident=True)
        record('used', result, dict(body, actor='changed'), incident=True)
        record('missing_control', {POINTER: seed[POINTER]}, body, incident=True)
        record('same', committed, dict(body, current_release_id=TAG), incident=True)
        record('missing_target', {CONTROL: ready[CONTROL], POINTER: seed[POINTER]}, body, incident=True)
        record('missing_admin', seed, body, auth=None, incident=True)
        record('bad_admin', seed, body, auth='wrong', incident=True)
        for name, fields in [
            ('wrong_current', dict(current_release_id=TAG)),
            ('wrong_gen', dict(expected_generation=0)),
            ('generation_text', dict(expected_generation='1')),
            ('null_generation', dict(expected_generation=None)),
            ('array_generation', dict(expected_generation=[])),
            ('decimal_generation', dict(expected_generation=1.5)),
            ('negative', dict(expected_generation=-1)),
            ('padded', dict(actor=' user')),
            ('empty', dict(actor='', reason='')),
            ('long', dict(actor='x' * 129)),
            ('url', dict(request_id='invalid', incident_url='bad')),
            ('invalid_tag', dict(target_release_id='bad')),
            ('operation', dict(operation='promote')),
            ('extra_field', dict(channel='beta')),
            ('missing_reason', dict(operation='rollout')),
            ('pause_reason', dict(normal_path_unavailable='note')),
        ]:
            record(name, seed, dict(body, **fields), incident=True)
        for name, path in [('control', CONTROL), ('pointer', POINTER), ('manifest', MANIFEST)]:
            malformed = deepcopy(seed)
            malformed[path] = {'fields': {'hidden': {'booleanValue': True}}}
            record('malformed_' + name, malformed, body, incident=True)
        record('empty_body', seed, {}, incident=True)
        rollout = dict(body, operation='rollout', normal_path_unavailable='incident')
        fresh = {CONTROL: ready[CONTROL], POINTER: seed[POINTER]}
        emergency = record('rollout', fresh, rollout, incident=True)
        moved = record('redis_down_rollout', fresh, rollout, incident=True)
        record('retry_after_down_rollout', moved, rollout, incident=True)
        record('repeat_rollout', emergency, rollout, incident=True)
        record('collision', seed, rollout, incident=True)
        higher = deepcopy(fresh)
        higher[POINTER]['fields']['build_number'] = dict(integerValue='12501')
        record('lower', higher, rollout, incident=True)
        record('emergency_target', {**fresh, MANIFEST: emergency[MANIFEST]}, body, incident=True)
        record('rollout_existing', {**fresh, MANIFEST: emergency[MANIFEST]}, rollout, incident=True)
        for name in [
            'draft', 'stable_checks', 'unmerged', 'missing_signature', 'wrong_digest', 'no_token',
            'prerelease', 'live', 'channel', 'source', 'bundle', 'duplicate', 'url', 'stale',
            'future', 'boundary', 'just_stale', 'missing', 'signature', 'annotated',
        ]:
            record(name + '_rollout', fresh, rollout, incident=True)

    def record(variant, seed=ready, body=None, auth=token, incident=False):
        emulator.clear()
        emulator.seed(seed)
        before = emulator.dump()
        redis.delete(*keys)
        for key in keys:
            redis.set(key, 'cached')
        cached = {}
        if variant.endswith('_cached'):
            cached[paths[2]] = json.dumps(
                dict(
                    pointer=dict(generation=8 if variant == 'higher_cached' else 2), pending=variant == 'pending_cached'
                )
            )
            redis.set(keys[2], cached[paths[2]])
        stub.calls.clear()
        stub.rows.clear()
        providers = {}
        for path, value in incident_evidence(variant).items():
            status = 404 if variant == 'unavailable' and '/releases/tags/' in path else 200
            stub.rows.append(
                dict(match=dict(method='GET', path=path), lane='github', respond=dict(status=status, json=value))
            )
            providers[path] = idx(payloads, dict(status=status, text=json.dumps(value)))
        headers = [['Authorization', auth]] if auth else []
        path = '/v2/desktop/beta/promote-candidate'
        if incident:
            path = '/v2/desktop/beta/breakglass'
            headers = [['Secret-Key', harness.TEST_ADMIN_KEY if auth == token else auth]] if auth else []
        request = body if body is not None else dict(tag=TAG)
        down = variant.startswith('redis_down')
        with patch.object(redis_db, '_REQUEST_DEADLINE_REDIS_CLIENT', offline if down else redis), patch.object(
            redis_db, 'r', offline if down else redis
        ), patch.dict(os.environ, GITHUB_TOKEN='' if variant.startswith('no_token') else 'local-github'):
            response = client.post(path, json=request, headers=dict(headers))
        after = emulator.dump()
        changes = {k: after.get(k) for k in before.keys() | after.keys() if after.get(k) != before.get(k)}
        deleted = [p for p, k in zip(paths, keys) if not redis.exists(k)]
        assert not stub.unmatched and response.headers['content-type'] == 'application/json'
        assert set(redis.keys()) == {k.encode() for k in keys if redis.exists(k)}
        written = {
            p: dict(type='string', ttl=redis.ttl(k), value=json.loads(redis.get(k)))
            for p, k in zip(paths, keys)
            if redis.get(k) not in (cached.get(p, 'cached').encode(), None)
        }
        outcome = dict(
            cost=response.extensions['cost'],
            status=response.status_code,
            body=response.json(),
            headers=harness._response_headers(response),
            firestore_after=changes,
            deleted=deleted,
            written=written,
        )
        calls = [c['path'] for c in stub.calls]
        if not incident and len(calls) >= 5:
            # Only the final pair of smoke reports runs concurrently.
            calls[-2:] = sorted(calls[-2:])
        cases.append(
            dict(
                name=variant,
                path=path,
                cached=cached,
                down=down,
                providers=providers if calls else {},
                calls=calls,
                headers=headers,
                body=request,
                docs={k: idx(documents, d) for k, d in before.items()},
                result=idx(outcomes, outcome),
            )
        )
        if variant in ('initial', 'rollback', 'rollout'):
            assert response.status_code == 200, (response.text, stub.calls)
        return after

    try:
        with patch.object(httpx.AsyncHTTPTransport, 'handle_async_request', local):
            committed = record('initial')
            cases.clear()
            payloads.clear()
            outcomes.clear()
            documents.clear()
            published = record('redis_down_publish')
            record('retry_after_down_publish', published)
            incidents(committed)
    finally:
        stub.close()
    assets = []
    for payload in payloads:
        value = json.loads(payload['text'])
        for asset in value.get('assets', []):
            segment = json.dumps(asset)
            payload['text'] = payload['text'].replace(segment, json.dumps('$asset-' + str(idx(assets, segment))))
    data = dict(paths=paths, cases=cases, documents=documents, payloads=payloads, assets=assets, outcomes=outcomes)
    for field in ('docs', 'body', 'headers', 'providers', 'calls'):
        values = data[field] = []
        for case in cases:
            case[field] = idx(values, case[field])
    import base64
    import gzip

    packed = gzip.compress(json.dumps(data, separators=(',', ':'), sort_keys=True).encode(), mtime=0)
    Path(__file__).with_name("incidents.json").write_text(
        json.dumps({'encoding': 'gzip+base64', 'data': base64.b64encode(packed).decode()}) + '\n'
    )
    emulator.clear()
    print(len(cases), 'beta cases recorded')
