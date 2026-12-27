"""Beta publisher scenarios for record_control.py, using only the local provider stub."""

import base64
import gzip
import hashlib
import json
import os
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from parity.port_goldens import app as harness

TAG = 'v0.12.500+12500-macos'
SHA = 'a' * 40
API = '/repos/BasedHardware/omi/'
ASSETS = '/BasedHardware/omi/releases/download/' + TAG + '/'
STABLE = 'desktop-smoke-result.json'
BETA = 'desktop-smoke-result-beta.json'
CONTROL = 'desktop_beta_admission/control'
POINTER = 'desktop_update_channels/macos-beta'
MANIFEST = 'desktop_release_manifests/' + TAG


def smoke(beta):
    from utils.beta_breakglass_evidence import REQUIRED_STRUCTURAL_SMOKE_CHECKS, REQUIRED_BETA_BEHAVIORAL_SMOKE_CHECKS

    bundle = 'com.omi.computer-macos' + ('.beta' if beta else '')
    checks = REQUIRED_STRUCTURAL_SMOKE_CHECKS | (REQUIRED_BETA_BEHAVIORAL_SMOKE_CHECKS if beta else set())
    return dict(
        ok=True,
        release_tag=TAG,
        expected_channel='beta',
        bundle_id=bundle,
        version='0.12.500',
        build='12500',
        team_id='9536L8KLMP',
        checks=sorted(checks),
        source_sha=SHA,
        notification_callback_canary=dict(
            schema=1,
            event='user-notifications-settings-callback-completed',
            bundle_id=bundle,
            main_actor=True,
            validated=True,
            authorization_status=2,
        ),
        artifacts=[
            dict(label='sparkle_zip', sha256=('c' if beta else 'a') * 64),
            dict(label='dmg', sha256=('d' if beta else 'b') * 64),
        ],
    )


def evidence(variant):
    docs = {STABLE: smoke(False), BETA: smoke(True)}
    if variant in ('checks', 'stable_checks'):
        docs[BETA if variant == 'checks' else STABLE]['checks'].pop()
    if variant == 'canary':
        docs[BETA]['notification_callback_canary']['validated'] = False
    if variant == 'callback':
        docs[BETA]['notification_callback_canary'].pop('authorization_status')
    if variant == 'artifact':
        docs[BETA]['artifacts'][1]['sha256'] = 'a' * 64
    if variant == 'source':
        docs[STABLE]['source_sha'] = 'b' * 40
    if variant == 'team':
        docs[BETA]['team_id'] = 'other'
    if variant == 'bundle':
        docs[STABLE]['bundle_id'] += '.beta'

    assets = []
    for i, name in enumerate(('Omi.zip', 'omi.dmg', 'Omi.Beta.zip', 'omi-beta.dmg', STABLE, BETA)):
        digest = hashlib.sha256(json.dumps(docs[name]).encode()).hexdigest() if name in docs else 'abcd'[i] * 64
        assets.append(
            dict(name=name, digest='sha256:' + digest, browser_download_url='https://github.com' + ASSETS + name)
        )
    if variant == 'missing':
        assets.pop()
    if variant == 'duplicate':
        assets.append(assets[0])
    if variant == 'url':
        assets[0]['browser_download_url'] = 'https://example.org/Omi.zip'
    if variant == 'digest':
        assets[-1]['digest'] = None
    if variant == 'mismatch':
        assets[-1]['digest'] = 'sha256:' + 'e' * 64
    body = '<!-- KEY_VALUE_START\nchannel: candidate\nisLive: false\nedSignature: sig\nbetaEdSignature: beta\nmandatory: yes\nchangelog: one | two\nKEY_VALUE_END -->'
    published = {
        'stale': '2026-12-18T03:04:05Z',
        'future': '2026-12-26T03:04:06Z',
        'boundary': '2026-12-19T03:04:05.125Z',
        'date': 'invalid',
        'single_hour': '2026-12-26T1:00:00Z',
        'naive': '2026-12-26T01:00:00',
        'precision': '2026-12-26T01:00:00.0000001Z',
        'offset': '2026-12-26T01:00:00+00:00',
        'just_stale': '2026-12-19T03:04:05.124999Z',
        'now': '2026-12-26T03:04:05.125Z',
    }.get(variant, '2026-12-26T01:00:00Z')
    if variant == 'missing_signature':
        body = body.replace('edSignature: sig', '')
    if variant == 'signature':
        body = body.replace('betaEdSignature: beta', '')
    if variant == 'live':
        body = body.replace('false', 'true')
    if variant == 'channel':
        body = body.replace('candidate', 'stable')
    release = dict(
        tag_name=TAG,
        draft=variant == 'draft',
        prerelease=variant == 'prerelease',
        published_at=published,
        assets=assets,
        body=body,
    )
    rows = {
        API + 'releases/tags/' + TAG: release,
        API + 'git/ref/tags/' + TAG: dict(object=dict(type='commit', sha=SHA)),
        API + 'compare/' + SHA + '...main': dict(status='behind' if variant == 'unmerged' else 'ahead'),
        ASSETS + STABLE: docs[STABLE],
        ASSETS + BETA: docs[BETA],
    }
    if variant == 'annotated':
        rows[API + 'git/ref/tags/' + TAG] = dict(object=dict(type='tag', sha='f' * 40))
        rows[API + 'git/tags/' + 'f' * 40] = dict(object=dict(type='commit', sha=SHA))
    return rows


def record_beta(client, redis, emulator):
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
    paused = emulator.dump()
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

    def record(variant, seed=ready, body=None, auth=token):
        emulator.clear()
        emulator.seed(seed)
        before = emulator.dump()
        redis.delete(*keys)
        for key in keys:
            redis.set(key, 'cached')
        stub.calls.clear()
        stub.rows.clear()
        providers = {}
        for path, value in evidence(variant).items():
            status = 404 if variant == 'unavailable' and '/releases/tags/' in path else 200
            stub.rows.append(
                dict(match=dict(method='GET', path=path), lane='github', respond=dict(status=status, json=value))
            )
            providers[path] = idx(payloads, dict(status=status, text=json.dumps(value)))
        headers = [['Authorization', auth]] if auth else []
        path = '/v2/desktop/beta/promote-candidate'
        request = body if body is not None else dict(tag=TAG)
        with patch.dict(os.environ, GITHUB_TOKEN='' if variant.startswith('no_token') else 'local-github'):
            response = client.post(path, json=request, headers=dict(headers))
        after = emulator.dump()
        changes = {k: after.get(k) for k in before.keys() | after.keys() if after.get(k) != before.get(k)}
        deleted = [p for p, k in zip(paths, keys) if not redis.exists(k)]
        assert not stub.unmatched and response.headers['content-type'] == 'application/json'
        assert set(redis.keys()) == {k.encode() for k in keys if redis.exists(k)}
        assert all(redis.get(k) in (b'cached', None) for k in keys)
        outcome = dict(
            cost=response.extensions['cost'],
            status=response.status_code,
            body=response.json(),
            headers=harness._response_headers(response),
            firestore_after=changes,
            deleted=deleted,
        )
        calls = [c['path'] for c in stub.calls]
        if len(calls) >= 5:
            # Only the final pair of smoke reports runs concurrently.
            calls[-2:] = sorted(calls[-2:])
        cases.append(
            dict(
                name=variant,
                path=path,
                providers=providers if calls else {},
                calls=calls,
                headers=headers,
                body=request,
                docs={k: idx(documents, d) for k, d in before.items()},
                result=idx(outcomes, outcome),
            )
        )
        if variant == 'initial':
            assert response.status_code == 200, (response.text, stub.calls)
        return after

    try:
        with patch.object(httpx.AsyncHTTPTransport, 'handle_async_request', local):
            committed = record('initial')
            record('retry', committed)
            record('retained', {**ready, MANIFEST: committed[MANIFEST]})
            record('pointer_only', {**ready, POINTER: committed[POINTER]})
            for label, field, value in [
                ('older', 'build_number', '12000'),
                ('newer', 'build_number', '12600'),
                ('same_build', 'build_number', '12500'),
                ('bad_generation', 'generation', '-1'),
            ]:
                seed = deepcopy(committed)
                fields = seed[POINTER]['fields']
                fields['release_id']['stringValue'] = 'previous'
                fields[field]['integerValue'] = value
                record(label, seed)
            changed = deepcopy(committed)
            changed[MANIFEST]['fields']['mandatory']['booleanValue'] = False
            record('immutable', changed)
            record('absent', {})
            record('paused', paused)
            malformed = deepcopy(ready)
            malformed[CONTROL]['fields']['control_generation'] = {'stringValue': 'one'}
            record('malformed_control', malformed)
            record('wrong_scheme', auth='Basic wrong')
            record('wrong_case', auth=token.lower())
            record('wrong_input', body=dict(tag=42))
            record('wrong_platform', body=dict(tag='v0.12.500+12500-windows'))
            record('other_fields', body=dict(tag=TAG, version='1', promotion_enabled=True))
            record('other', body=dict(tag='v0.12.501+12501-macos'))
            record('invalid', body=dict(tag='bad'))
            record('extra', body=dict(tag=TAG, channel='beta'))
            record('missing_auth', auth=None)
            record('bad_auth', auth='Bearer wrong')
            for variant in (
                'draft prerelease stale boundary future date single_hour naive precision offset just_stale now '
                'channel live signature missing_signature checks stable_checks canary '
                'callback artifact source team bundle missing duplicate url digest mismatch annotated unmerged '
                'unavailable no_token'
            ).split():
                record(variant)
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
    packed = gzip.compress(json.dumps(data, separators=(',', ':')).encode(), mtime=0)
    Path(__file__).with_name('beta.json').write_text(
        json.dumps({'encoding': 'gzip+base64', 'data': base64.b64encode(packed).decode()}) + '\n'
    )
    emulator.clear()
    print(len(cases), 'beta cases recorded')
