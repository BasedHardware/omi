"""Beta publisher scenarios for check_desktop.py, using only the local provider stub."""

from copy import deepcopy
import hashlib
import json
import os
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
    rollout = variant.endswith('_rollout') or variant in ('rollout', 'collision', 'lower', 'rollout_existing')
    variant = variant.removesuffix('_rollout')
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
    if rollout:
        for asset in assets[:2]:
            docs[asset['name']] = dict(binary=asset['name'])
            asset['digest'] = 'sha256:' + hashlib.sha256(json.dumps(docs[asset['name']]).encode()).hexdigest()
        if variant == 'wrong_digest':
            assets[0]['digest'] = 'sha256:' + 'e' * 64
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
    if rollout:
        rows.update({ASSETS + key: docs[key] for key in ('Omi.zip', 'omi.dmg')})
    if variant == 'annotated':
        rows[API + 'git/ref/tags/' + TAG] = dict(object=dict(type='tag', sha='f' * 40))
        rows[API + 'git/tags/' + 'f' * 40] = dict(object=dict(type='commit', sha=SHA))
    return rows


def record_beta(client, redis, emulator, offline):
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
        record('empty_body', seed, {}, incident=True)
        rollout = dict(body, operation='rollout', normal_path_unavailable='incident')
        fresh = {CONTROL: ready[CONTROL], POINTER: seed[POINTER]}
        emergency = record('rollout', fresh, rollout, incident=True)
        record('repeat_rollout', emergency, rollout, incident=True)
        record('collision', seed, rollout, incident=True)
        higher = deepcopy(fresh)
        higher[POINTER]['fields']['build_number'] = dict(integerValue='12501')
        record('lower', higher, rollout, incident=True)
        record('emergency_target', {**fresh, MANIFEST: emergency[MANIFEST]}, body, incident=True)
        record('rollout_existing', {**fresh, MANIFEST: emergency[MANIFEST]}, rollout, incident=True)
        for name in ['draft', 'stable_checks', 'unmerged', 'missing_signature', 'wrong_digest', 'no_token']:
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
        for path, value in evidence(variant).items():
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
            status=response.status_code,
            body=response.json(),
            headers={'Content-Type': 'application/json'},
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
            record('other', body=dict(tag='v0.12.501+12501-macos'))
            record('invalid', body=dict(tag='bad'))
            record('extra', body=dict(tag=TAG, channel='beta'))
            record('missing_auth', auth=None)
            record('bad_auth', auth='Bearer wrong')
            for variant in (
                'draft prerelease stale boundary future date channel live signature checks stable_checks canary '
                'callback artifact source team bundle missing duplicate url digest mismatch annotated unmerged '
                'unavailable no_token'
            ).split():
                record(variant)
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
    Path(__file__).with_name('beta.json').write_text(
        json.dumps(data, separators=(',', ':'), sort_keys=True).replace('},{', '},\n{') + '\n'
    )
    emulator.clear()
    print(len(cases), 'beta cases recorded')
