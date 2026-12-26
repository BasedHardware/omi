"""Check the shared Go desktop vectors against the hermetic Python HTTP application."""

import hashlib
import json
import os
from pathlib import Path

from parity.port_goldens import app as harness
from parity.port_goldens.snapshot import Emulator, loopback_emulator_host

ROUTES = {
    'appcast': 'appcast.xml',
    'download_latest': 'download/latest',
    'download_beta': 'download/beta',
    'download_windows': 'download/windows',
    'feed': 'update-feed/windows',
}


def answer(response):
    result = {'status': response.status_code}
    if 'cache-control' in response.headers:
        result['cache_control'] = response.headers['cache-control']
    if response.status_code != 200:
        result['detail'] = response.json()['detail']
    elif 'application/json' in response.headers['content-type']:
        result['body'] = response.json()
    elif 'text/html' in response.headers['content-type']:
        result['digest'] = {'length': len(response.content), 'sha256': hashlib.sha256(response.content).hexdigest()}
    else:
        result['text'] = response.text
    return result


def record_bridge(client, seed):
    from database.redis_db import set_generic_cache

    def release(build, day, channel, name):
        return {
            'tag_name': f'v0.12.{build - 12000}+{build}-macos',
            'published_at': f'2027-01-{day:02}T00:00:00Z',
            'body': f'<!-- KEY_VALUE_START\nisLive: true\nchannel: {channel}\nedSignature: {name}-sig\nbetaEdSignature: {name}-beta-sig\nKEY_VALUE_END -->',
            'assets': [
                {'name': file, 'browser_download_url': f'https://example.com/{name}/{file}'}
                for file in ('Omi.zip', 'Omi.Beta.zip')
            ],
        }

    seed.flushdb()
    os.environ['DESKTOP_UPDATE_POINTERS_MODE'] = 'legacy'
    tag = 'v0.12.600+12600-macos'
    cases = []
    lists = {}
    for stable, build, variant in (
        (12620, '12600', ''),
        (12590, '12600', ''),
        (12620, '12601', ''),
        (12620, '', ''),
        (12622, '12600', 'draft'),
        (12623, '12600', 'unsigned'),
        (12624, '12600', 'no_assets'),
    ):
        os.environ['OMI_DESKTOP_SPARKLE_BRIDGE_BUILD'] = build
        os.environ['OMI_DESKTOP_SPARKLE_BRIDGE_TAG'] = tag if build else ''
        releases = [
            release(stable, 3, 'stable', 'latest'),
            release(12621, 4, 'beta', 'latest'),
            release(12600, 1, 'beta' if stable < 12600 else 'stable', 'bridge'),
        ]
        if variant == 'draft':
            releases[-1]['draft'] = True
        elif variant == 'unsigned':
            releases[-1]['body'] = ''
        elif variant == 'no_assets':
            releases[-1]['assets'] = []
        lists[stable] = releases
        set_generic_cache('github_releases_desktop', releases, 300)
        agents = ['Omi/0.12.585 Sparkle/2.9.4']
        if stable == 12620 and build == '12600':
            agents += [
                'Omi/12599 Sparkle/2',
                'Omi/0.12.600 Sparkle/2',
                'Omi/0.12.601 Sparkle/2',
                'Omi/1.0.0 Sparkle/2',
                'Omi/0.12.599 Sparkle/unknown',
                'curl/8.7.1',
                '',
                'Omi/0.12.599 Sparkle/2',
                'Omi/1.2.3.4 Sparkle/2',
            ]
        for identity in ('stable', 'beta'):
            for agent in agents:
                response = client.get(
                    '/v2/desktop/appcast.xml', params={'identity': identity}, headers={'User-Agent': agent}
                )
                assert response.status_code == 200 and response.headers['cache-control'] == 'max-age=300'
                cases.append(
                    dict(
                        stable=stable,
                        build=build,
                        identity=identity,
                        agent=agent,
                        sha256=hashlib.sha256(response.content).hexdigest(),
                    )
                )
    Path(__file__).with_name('bridge.json').write_text(json.dumps(dict(lists=lists, cases=cases), indent=2) + '\n')

    record_refresh(client, seed, lists)


def record_refresh(client, redis, lists):
    import httpx
    import time
    from unittest.mock import patch
    from database.redis_db import _generic_cache_key, set_generic_cache
    from utils.github_releases import _release_by_tag_cache

    stub = harness.ProviderStub([])
    target = httpx.URL(stub.url)
    send = httpx.AsyncHTTPTransport.handle_async_request
    live = 'github_releases_desktop'
    tag = 'v0.12.600+12600-macos'
    os.environ.update(
        DESKTOP_UPDATE_POINTERS_MODE='legacy',
        OMI_DESKTOP_SPARKLE_BRIDGE_BUILD='12600',
        OMI_DESKTOP_SPARKLE_BRIDGE_TAG=tag,
        GITHUB_TOKEN='',
    )
    latest, beta, bridge = lists[12620]
    prior = lists[12590][:2]
    payloads, cases, calls = [], [], []

    def save(value):
        if value not in payloads:
            payloads.append(value)
        return payloads.index(value)

    async def local(self, request):
        assert request.url.host == 'api.github.com' and request.method == 'GET'
        assert 'authorization' not in request.headers
        path = request.url.path
        if request.url.query:
            path += '?' + request.url.query.decode()
        calls.append(path)
        status, data = replies[len(calls) - 1]
        stub.rows[:] = [dict(lane='github', match=dict(method='GET'), respond=dict(status=status, json=data))]
        request.url = request.url.copy_with(scheme='http', host=target.host, port=target.port)
        return await send(self, request)

    def run(name, identity, old):
        redis.flushdb()
        _release_by_tag_cache.clear()
        calls.clear()
        if old:
            set_generic_cache(live + ':lkg', prior, 600)
        outcomes = []
        for _ in range(2):
            response = client.get(
                '/v2/desktop/appcast.xml',
                params=dict(identity=identity),
                headers={'User-Agent': 'Omi/0.12.590 Sparkle/2.9.4'},
            )
            outcomes.append(
                [
                    response.status_code,
                    response.headers['content-type'],
                    response.headers.get('cache-control', ''),
                    hashlib.sha256(response.content).hexdigest(),
                ]
            )
        assert len(calls) == len(replies), (name, identity, calls, len(replies))
        assert outcomes[0] == outcomes[1]
        cache = {}
        for key in [live, live + ':lkg']:
            physical = _generic_cache_key(key)
            value = redis.get(physical)
            if value is not None:
                cache[key] = [save(json.loads(value)), redis.ttl(physical)]
        assert len(cache) == redis.dbsize()
        if tag in _release_by_tag_cache:
            expiry, value = _release_by_tag_cache[tag]
            cache['github_release_by_tag:' + tag] = [save([value] if value else []), round(expiry - time.monotonic())]
        cases.append(
            dict(
                name=name,
                identity=identity,
                seed=save(prior) if old else None,
                response=outcomes[0],
                calls=[dict(path=p, status=s, reply=save(v)) for p, (s, v) in zip(calls, replies)],
                cache=cache,
            )
        )

    fresh = (200, [latest, beta])
    page = (200, [latest, beta] + [{'tag_name': 'other'}] * 98)
    try:
        with patch.object(httpx.AsyncHTTPTransport, 'handle_async_request', local):
            for identity in ['stable', 'beta']:
                for name, status, value in [
                    ('hit', 200, bridge),
                    ('draft', 200, dict(bridge, draft=True)),
                    ('unsigned', 200, dict(bridge, body='')),
                    ('absent', 404, {}),
                    ('limited', 429, {}),
                    ('broken', 503, {}),
                    ('not-object', 200, []),
                    ('empty-object', 200, {}),
                    ('null', 200, None),
                    ('string', 200, 'missing'),
                    ('no-assets', 200, dict(bridge, assets=[])),
                    ('partial-assets', 200, dict(bridge, assets=bridge['assets'][:1])),
                ]:
                    replies = [fresh, (status, value)]
                    run(name, identity, False)
                replies = [page, (200, [bridge])]
                run('second-page', identity, False)
                for name, pages in [
                    ('missing', [(404, [])]),
                    ('empty', [(200, [])]),
                    ('invalid', [(200, {'bad': True})]),
                    ('filtered', [(200, [{'tag_name': 'other'}])]),
                    ('truncated', [page, (503, {})]),
                    ('bad-second', [page, (200, {})]),
                ]:
                    for old in [False, True]:
                        replies = pages.copy()
                        if (old and identity == 'beta') or (not old and len(pages) == 2):
                            replies.append((200, bridge))
                        run(name + ('-backup' if old else ''), identity, old)
        assert not stub.unmatched
        data = dict(cases=cases, payloads=payloads)
        Path(__file__).with_name('refresh.json').write_text(
            json.dumps(data, separators=(',', ':')).replace('},{', '},\n{') + '\n'
        )
        print(len(cases), 'cold and warm appcast pairs checked')
    finally:
        stub.close()
        redis.flushdb()


def record_stable(client, redis, emulator, vectors):
    from database.redis_db import _generic_cache_key
    from google.cloud.firestore_v1._helpers import encode_dict
    from google.cloud.firestore_v1.types import Document
    from google.protobuf.json_format import MessageToDict

    def document(data):
        return MessageToDict(Document.pb(Document(fields=encode_dict(data))))

    pointers = vectors['pointers']
    manifests = {name: document(value) for name, value in pointers['targets'].items()}
    currents = {name: document(value) for name, value in pointers['currents'].items() if value}
    results, cases, requests = [], {}, []
    live = 'desktop_update_pointer:macos:stable'
    paths = [live, live + ':lkg', 'desktop_update_pointer:macos:beta', 'github_releases_desktop']
    keys = [_generic_cache_key(p) for p in paths]
    default = {'platform': 'macos', 'channel': 'stable', 'release_id': pointers['targets']['newer']['release_id']}

    def record(current, target, body, auth='ok'):
        emulator.clear()
        seed = {}
        if current in currents:
            seed['desktop_update_channels/macos-stable'] = currents[current]
        if target in manifests:
            rid = pointers['targets'][target]['release_id']
            seed['desktop_release_manifests/' + rid] = manifests[target]
        emulator.seed(seed)
        before = emulator.dump()
        redis.flushdb()
        for key in keys:
            redis.set(key, 'cached')
        headers = {
            'ok': {'secret-key': harness.TEST_ADMIN_KEY},
            'missing': {},
            'bad': {'secret-key': 'bad'},
            'alternate': {'x-admin-key': harness.TEST_ADMIN_KEY},
        }[auth]
        response = client.post('/v2/desktop/channels/promote', json=body, headers=headers)
        after = emulator.dump()
        changes = {k: after.get(k) for k in before.keys() | after.keys() if after.get(k) != before.get(k)}
        deleted = [p for p, k in zip(paths, keys) if not redis.exists(k)]
        assert set(redis.keys()) == {k.encode() for k in keys if redis.exists(k)}
        assert all(redis.get(k) in (b'cached', None) for k in keys)
        result = dict(
            status=response.status_code,
            body=response.json(),
            firestore_after=changes,
            headers={'Content-Type': response.headers['content-type']},
            deleted=deleted,
        )
        assert response.headers['content-type'] == 'application/json'
        if result not in results:
            results.append(result)
        if body not in requests:
            requests.append(body)
        cases.setdefault((current, target, auth), []).append([requests.index(body), results.index(result)])

    for op, current, target, gen, rid, _ in pointers['cases']:
        if op == 'breakglass':
            continue
        record(
            current,
            target,
            dict(
                default,
                operation=op,
                release_id=pointers['targets'][target]['release_id'],
                expected_generation=gen,
                expected_current_release_id=rid,
            ),
        )
    observation = dict(
        desktop_backend=dict(
            health_url='https://example.org/health',
            release_sha='a' * 40,
            release_channel='prod',
            chat_contract_version='1',
        ),
        api_backend=dict(health_url='https://example.net/health'),
        captured_at='2026-01-01T14:00:00+02:00',
    )
    for extra in (
        {},
        {'channel': 'beta'},
        {'channel': 'staging'},
        {'platform': 'linux'},
        {'platform': 'windows'},
        {'platform': 'other'},
        {'operation': 'rollback'},
        {'release_id': '  '},
        {'expected_generation': -1},
        {'expected_generation': '4'},
        {'expected_current_release_id': 3},
        {'extra': 0},
        {'serving_backends': observation},
        {'serving_backends': {}},
        {'serving_backends': dict(observation, captured_at='bad')},
        {'serving_backends': dict(observation, api_backend=dict(health_url='x', release_sha='bad'))},
    ):
        record('stored', 'newer', dict(default, **extra))
    for auth in ('missing', 'bad', 'alternate'):
        record('stored', 'newer', default, auth)
    record('stored', 'absent', default)
    record('stored', 'newer', {})
    groups = [dict(current=c, target=t, auth=a, pairs=pairs) for (c, t, a), pairs in cases.items()]
    data = dict(currents=currents, manifests=manifests, results=results, groups=groups, requests=requests, paths=paths)
    Path(__file__).with_name('stable.json').write_text(
        json.dumps(data, separators=(',', ':'), sort_keys=True).replace('},{', '},\n{') + '\n'
    )
    print(sum(map(len, cases.values())), 'stable promotion cases recorded')


def record_resolution(client, redis, emulator, vectors):
    from database.redis_db import _generic_cache_key, set_generic_cache
    from google.cloud.firestore_v1._helpers import encode_dict
    from google.cloud.firestore_v1.types import Document
    from google.protobuf.json_format import MessageToDict

    targets = vectors['pointers']['targets']
    payloads, states, replies, cases = [], [], [], []
    release_list = 'github_releases_desktop'
    os.environ.update(
        DESKTOP_UPDATE_POINTERS_MODE='primary', OMI_DESKTOP_SPARKLE_BRIDGE_BUILD='', OMI_DESKTOP_SPARKLE_BRIDGE_TAG=''
    )

    def intern(pool, value):
        if value not in pool:
            pool.append(value)
        return pool.index(value)

    def compact(value):
        if not value:
            return None
        data = value.copy()
        if 'manifest' in data:
            data['manifest'] = next(key for key, m in targets.items() if m == data['manifest'])
        return intern(payloads, data)

    def run(channel, stored, live, backup, mode):
        def entry(name):
            if name == '-':
                return None
            if name == 'pending':
                return dict(pending=True, pointer=dict(generation=9))
            m = targets.get(name, targets['newer'])
            p = {k: m[k] for k in ('platform', 'release_id', 'version', 'build_number')}
            p.update(
                channel=channel, generation=10 if name == 'older' else 8, updated_at='2026-11-01 12:00:00.125000+00:00'
            )
            if name == 'bad':
                p['release_id'] = 'unlisted'
            if name == 'sparse':
                p = dict(release_id=p['release_id'])
            return dict(pointer=p, manifest=m)

        emulator.clear()
        redis.flushdb()
        os.environ['DESKTOP_UPDATE_POINTERS_MODE'] = mode
        docs = entry(stored)
        if docs:
            pointer = docs['pointer']
            value = pointer.copy()
            if 'updated_at' in value:
                value['updated_at'] = harness.parse_instant(value['updated_at'])
            seed = {'desktop_update_channels/macos-' + channel: value}
            if stored != 'bad':
                seed['desktop_release_manifests/' + pointer['release_id']] = docs['manifest']
            emulator.seed({k: MessageToDict(Document.pb(Document(fields=encode_dict(v)))) for k, v in seed.items()})
        before = emulator.dump()
        path = 'desktop_update_pointer:macos:' + channel
        slots = [path, path + ':lkg']
        set_generic_cache(release_list, vectors['release_sets'][4], 300)
        for key, name in zip(slots, (live, backup)):
            if name != '-':
                set_generic_cache(key, entry(name), 600)
        response = client.get('/v2/desktop/appcast.xml', params={'identity': channel})
        assert emulator.dump() == before
        assert set(redis.keys()) <= {_generic_cache_key(k).encode() for k in slots + [release_list]}
        state = []
        for key in slots:
            physical = _generic_cache_key(key)
            raw = redis.get(physical)
            state.append([compact(json.loads(raw)) if raw else None, redis.ttl(physical)])
        reply = [
            response.status_code,
            response.headers['content-type'],
            response.headers.get('cache-control', ''),
            hashlib.sha256(response.content).hexdigest(),
        ]
        cases.append(
            dict(
                name='/'.join([channel, stored, live, backup, mode]),
                stored=compact(docs),
                live=compact(entry(live)),
                backup=compact(entry(backup)),
                state=intern(states, state),
                reply=intern(replies, reply),
            )
        )

    for channel in ('beta', 'stable'):
        for stored, live, backup in [
            ('-', '-', '-'),
            ('bad', '-', '-'),
            ('newer', '-', '-'),
            ('sparse', '-', '-'),
            ('newer', 'older', '-'),
            ('newer', 'bad', '-'),
            ('-', 'bad', '-'),
            ('-', '-', 'bad'),
            ('-', '-', 'newer'),
            ('bad', '-', 'newer'),
            ('older', '-', 'newer'),
            ('older', 'bad', 'bad'),
        ]:
            run(channel, stored, live, backup, 'primary')
        run(channel, 'older', 'newer', 'newer', 'legacy')
    for stored, live, backup in [
        ('-', 'pending', 'pending'),
        ('bad', 'pending', 'pending'),
        ('newer', 'pending', 'pending'),
        ('older', 'pending', 'pending'),
        ('newer', '-', 'older'),
        ('newer', '-', 'pending'),
        ('-', '-', 'pending'),
    ]:
        run('beta', stored, live, backup, 'primary')
    data = dict(payloads=payloads, states=states, replies=replies, cases=cases)
    Path(__file__).with_name('resolution.json').write_text(
        json.dumps(data, separators=(',', ':')).replace('},{', '},\n{') + '\n'
    )
    print(len(cases), 'pointer cache reads checked')
    emulator.clear()
    redis.flushdb()


def record_validation(client, redis, emulator):
    import base64
    import gzip

    redis.flushdb()
    emulator.clear()
    admin = ('Secret-Key', harness.TEST_ADMIN_KEY)
    beta = ('Authorization', 'Bearer ' + harness.TEST_SECRETS['BETA_PROMOTION_TOKEN'])
    preview = ('Secret-Key', harness.TEST_SECRETS['DESKTOP_PREVIEW_PUBLISH_KEY'])
    rows = []
    for method, route, auth in [
        ('POST', 'beta/candidates/reserve', beta),
        ('POST', 'beta/promote-candidate', beta),
        ('POST', 'previews/publish', preview),
        ('DELETE', 'previews/try-me', preview),
        ('POST', 'channels/promote', admin),
        ('PUT', 'beta/admission', admin),
        ('POST', 'beta/breakglass', admin),
    ]:
        path = '/v2/desktop/' + route
        for key in [auth] if auth == admin else [auth, None, (auth[0], 'invalid')]:
            headers = [['Content-Type', 'application/json']]
            if key:
                headers.append(list(key))
            for text in ['', 'null', '[]', '{}', '{"junk":1}']:
                response = client.request(method, path, headers=headers, content=text)
                assert response.status_code == 422 and not redis.dbsize() and not emulator.dump()
                rows.append(
                    dict(
                        given=dict(clock='2026-12-26T03:04:05.125Z'),
                        when=dict(method=method, path=path, text=text, headers=headers),
                        then=dict(
                            status=response.status_code,
                            headers=harness._response_headers(response),
                            body=response.json(),
                            firestore_after={},
                            redis_changed={},
                        ),
                    )
                )
    packed = gzip.compress(json.dumps(rows, separators=(',', ':'), sort_keys=True).encode(), mtime=0)
    Path(__file__).with_name('validation.json').write_text(
        json.dumps({'encoding': 'gzip+base64', 'data': base64.b64encode(packed).decode()}) + '\n'
    )
    print(len(rows), 'publisher validation cases recorded')


def record_public(client, redis, emulator):
    from redis.exceptions import ConnectionError
    from unittest.mock import patch

    redis.flushdb()
    cases = []
    for path in ('/ready', '/.well-known/apple-developer-domain-association.txt', '/', '/health'):
        variants = ['default']
        if path == '/ready':
            variants = ['ready', 'unconfigured', 'down']
        elif path in ('/', '/health'):
            variants += ['fallback', 'all']
        for variant in variants:
            env = dict(REDIS_DB_HOST='localhost' if variant != 'unconfigured' else '')
            if variant in ('fallback', 'all'):
                env['OMI_BACKEND_RELEASE_SHA'] = 'fallback'
            if variant == 'all':
                env.update(
                    OMI_DESKTOP_RELEASE_TAG='tag',
                    OMI_DESKTOP_RELEASE_SHA='sha',
                    OMI_DESKTOP_RELEASE_CHANNEL='',
                    OMI_DESKTOP_BACKEND_RELEASE_SHA='override',
                    OMI_DESKTOP_BACKEND_RELEASE_CHANNEL='stable',
                )
            with patch.dict(os.environ, env):
                if variant == 'down':
                    with patch.object(redis, 'ping', side_effect=ConnectionError('offline')):
                        response = client.get(path)
                else:
                    response = client.get(path)
            kind = response.headers['content-type']
            body = response.json() if kind == 'application/json' else response.text
            cases.append(dict(path=path, variant=variant, env=env, body=body, status=response.status_code, kind=kind))
    assert not redis.keys() and not emulator.dump()
    Path(__file__).with_name('desktop_public.json').write_text(json.dumps(cases, indent=2) + '\n')


def main():
    harness.freeze_clock(harness.parse_instant("2026-12-26T03:04:05.125Z"))
    host = loopback_emulator_host()
    project = 'demo-desktop-vectors'
    vectors = json.loads(Path(__file__).with_name('vectors.json').read_text())
    from redis import Redis

    addr, port = os.environ['REDIS_TEST_ADDR'].split(':')
    assert addr == '127.0.0.1' and os.environ['REDIS_TEST_PASSWORD'] == 'backend-go-test'
    private = Redis(host=addr, port=int(port), password='backend-go-test')
    assert private.ping() and not private.dbsize()
    offline = Redis(host=addr, port=1, socket_connect_timeout=0.1, retry_on_error=[])
    blocked = harness._Blocked()
    stub = harness.ProviderStub([])
    try:
        app, _ = harness._hermetic_app(
            project,
            stub,
            blocked,
            'updates-releases',
            {
                'DESKTOP_UPDATE_RECONCILE_SAMPLE_RATE': '0',
                'OMI_DESKTOP_SPARKLE_BRIDGE_BUILD': '',
                'OMI_DESKTOP_SPARKLE_BRIDGE_TAG': '',
            },
        )
        from database import redis_db

        redis = redis_db.r = redis_db._REQUEST_DEADLINE_REDIS_CLIENT = private
        from database.desktop_update_cache import live_cache_key
        from database.redis_db import set_generic_cache
        from fastapi.testclient import TestClient

        emulator = Emulator(host, project)
        emulator.clear()
        client = TestClient(app, raise_server_exceptions=True)
        failed = []
        headers = {}
        for case in vectors['desktop']:
            os.environ['DESKTOP_UPDATE_POINTERS_MODE'] = case['mode']
            redis.flushdb()
            set_generic_cache('github_releases_desktop', vectors['release_sets'][case['releases']], 300)
            for channel, manifest in case['pointers'].items():
                pointer = {'platform': 'macos', 'channel': channel, 'release_id': manifest['release_id']}
                set_generic_cache(live_cache_key('macos', channel), {'pointer': pointer, 'manifest': manifest}, 300)
            query = {key: value for key, value in case['params'].items() if value is not None}
            response = client.get('/v2/desktop/' + ROUTES[case['route']], params=query, follow_redirects=False)
            got = answer(response)
            headers[case['name']] = got.get('cache_control', '')
            if 'cache_control' not in case['want']:
                got.pop('cache_control', None)
            if got != case['want']:
                print(case['name'], str(got)[:200], str(case['want'])[:200])
                failed.append(case['name'])
        record_bridge(client, redis)
        assert not blocked.attempts and not stub.calls and not emulator.dump()
        record_public(client, redis, emulator)
        record_validation(client, redis, emulator)
        from record_beta import record_beta

        record_beta(client, private, emulator, offline)
        record_resolution(client, private, emulator, vectors)
        record_stable(client, redis, emulator, vectors)
        assert not blocked.attempts and not stub.calls
        print(len(vectors['desktop']), 'desktop vectors checked, differences', len(failed))
        Path(__file__).with_name('desktop_cache.json').write_text(json.dumps(headers, indent=2, sort_keys=True) + '\n')
        if failed:
            raise SystemExit(1)
    finally:
        stub.close()


if __name__ == '__main__':
    main()
