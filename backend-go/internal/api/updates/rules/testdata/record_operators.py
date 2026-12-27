"""Record stable promotions, operator validation, and beta incident scenarios against the local Python app."""

import json
import os
from pathlib import Path

from parity.port_goldens import app as harness
from parity.port_goldens.snapshot import Emulator, loopback_emulator_host


def record_stable(client, redis, emulator, vectors, offline):
    from database import redis_db
    from unittest.mock import patch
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

    def record(current, target, body, auth='ok', down=False):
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
        with patch.object(redis_db, 'r', offline if down else redis):
            response = client.post('/v2/desktop/channels/promote', json=body, headers=headers)
        after = emulator.dump()
        changes = {k: after.get(k) for k in before.keys() | after.keys() if after.get(k) != before.get(k)}
        deleted = [p for p, k in zip(paths, keys) if not redis.exists(k)]
        assert set(redis.keys()) == {k.encode() for k in keys if redis.exists(k)}
        assert all(redis.get(k) in (b'cached', None) for k in keys)
        result = dict(
            cost=response.extensions['cost'],
            status=response.status_code,
            body=response.json(),
            firestore_after=changes,
            headers=harness._response_headers(response),
            deleted=deleted,
        )
        assert response.headers['content-type'] == 'application/json'
        if result not in results:
            results.append(result)
        if body not in requests:
            requests.append(body)
        cases.setdefault((current, target, auth, down), []).append([requests.index(body), results.index(result)])
        return after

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
        {'serving_backends': dict(observation, captured_at='2026-01-01T12:00:00.003Z')},
        {'serving_backends': dict(observation, captured_at='2026-01-01T12:00:00')},
        {'serving_backends': dict(observation, desktop_backend={})},
        {'serving_backends': dict(observation, desktop_backend=dict(release_channel=None, health_url='x'))},
        {'serving_backends': dict(observation, api_backend=dict(health_url='', extra=4))},
        {'serving_backends': dict(observation, desktop_backend=dict(health_url='x', release_channel=''))},
        {'serving_backends': dict(observation, api_backend=None)},
        {'serving_backends': dict(observation, extra=True)},
        {'serving_backends': {}},
        {'serving_backends': dict(observation, captured_at='bad')},
        {'serving_backends': dict(observation, api_backend=dict(health_url='x', release_sha='bad'))},
    ):
        record('stored', 'newer', dict(default, **extra))
    for auth in ('missing', 'bad', 'alternate'):
        record('stored', 'newer', default, auth)
    record('stored', 'absent', default)
    record('stored', 'newer', {})
    moved = record('stored', 'newer', default, down=True)
    currents['after_down'] = moved['desktop_update_channels/macos-stable']
    record('after_down', 'newer', default)
    groups = [dict(current=c, target=t, auth=a, down=d, pairs=pairs) for (c, t, a, d), pairs in cases.items()]
    data = dict(currents=currents, manifests=manifests, results=results, groups=groups, requests=requests, paths=paths)
    import base64
    import gzip

    packed = gzip.compress(json.dumps(data, separators=(',', ':'), sort_keys=True).encode(), mtime=0)
    Path(__file__).with_name("stable.json").write_text(
        json.dumps({'encoding': 'gzip+base64', 'data': base64.b64encode(packed).decode()}) + '\n'
    )
    print(sum(map(len, cases.values())), 'stable promotion cases recorded')


def record_validation(client, redis, emulator):
    import base64
    import gzip

    redis.flushdb()
    emulator.clear()
    admin = ('Secret-Key', harness.TEST_ADMIN_KEY)
    rows = []
    for method, route, auth in [
        ('POST', 'channels/promote', admin),
        ('PUT', 'beta/admission', admin),
        ('POST', 'beta/breakglass', admin),
    ]:
        path = '/v2/desktop/' + route
        for key in [auth, None, (auth[0], 'invalid')]:
            headers = [['Content-Type', 'application/json']]
            if key:
                headers.append(list(key))
            bodies = [('application/json', text) for text in ('', '{', 'null', '[]', '{}', '{"junk":1}')]
            bodies.extend([('text/plain', '{}'), ('application/vnd.test+json', '{'), ('application/json', '\ufeff{}')])
            for media, text in bodies:
                headers = [['Content-Type', media], *headers[1:]]
                response = client.request(method, path, headers=headers, content=text)
                assert response.status_code == 422 and not redis.dbsize() and not emulator.dump()
                rows.append(
                    dict(
                        id='desktop-control-validation-' + str(len(rows)),
                        given=dict(clock='2026-12-26T03:04:05.125Z'),
                        when=dict(method=method, path=path, text=text, headers=headers),
                        then=dict(
                            cost=response.extensions['cost'],
                            status=response.status_code,
                            headers=harness._response_headers(response),
                            body=response.json(),
                            firestore_after={},
                            redis_changed={},
                        ),
                    )
                )
    from google.cloud.firestore_v1._helpers import encode_dict
    from google.cloud.firestore_v1.types import Document
    from google.protobuf.json_format import MessageToDict
    from record_beta import CONTROL, TAG

    def admission(name, enabled, seed, key=admin):
        emulator.clear()
        emulator.seed(seed)
        before = emulator.dump()
        headers = [list(key)] if key else []
        path = '/v2/desktop/beta/admission'
        body = dict(promotion_enabled=enabled)
        response = client.put(path, headers=headers, json=body)
        after = emulator.dump()
        assert not redis.dbsize()
        rows.append(dict(
            id='desktop-control-admission-' + name,
            given=dict(clock='2026-12-26T03:04:05.125Z', firestore=before),
            when=dict(method='PUT', path=path, headers=headers, json=body),
            then=dict(cost=response.extensions['cost'], status=response.status_code,
                      headers=harness._response_headers(response), body=response.json(),
                      firestore_after={k: v for k,v in after.items() if before.get(k)!=v}, redis_changed={}),
        ))
        return after

    paused = admission('empty', False, {})
    admission('retry', False, paused)
    admission('empty-enable', True, {})
    admission('no-tag', True, paused)
    admission('no-auth', True, {}, None)
    admission('wrong', True, {}, ('Secret-Key', 'wrong'))
    admission('alternate', False, {}, ('X-Admin-Key', harness.TEST_ADMIN_KEY))
    for n, value in enumerate([None, 0, 1, 'false', 'true', []]):
        admission('bad-' + str(n), value, {})
    admission('malformed', False, {CONTROL: MessageToDict(Document.pb(Document(fields=encode_dict(dict(hidden=True)))))})
    emulator.clear()
    response = client.post('/v2/desktop/beta/candidates/reserve', json=dict(tag=TAG),
                           headers={'Authorization': 'Bearer ' + harness.TEST_SECRETS['BETA_PROMOTION_TOKEN']})
    assert response.status_code == 200
    ready = admission('resume', True, emulator.dump())
    admission('active', True, ready)
    admission('pause', False, ready)
    packed = gzip.compress(json.dumps(rows, separators=(',', ':'), sort_keys=True).encode(), mtime=0)
    Path(__file__).with_name('operator_validation.json').write_text(
        json.dumps({'encoding': 'gzip+base64', 'data': base64.b64encode(packed).decode()}) + '\n'
    )
    print(len(rows), 'operator validation cases recorded')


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
        from fastapi.testclient import TestClient

        emulator = Emulator(host, project)
        emulator.clear()
        client = TestClient(app, raise_server_exceptions=True)
        from testing.firestore_operation_meter import install_firestore_meter, measure
        from record_incidents import record_incidents

        install_firestore_meter()
        cost = harness._Cost()
        harness._count_query_shape(cost)
        request = client.request

        def measured(*args, **kwargs):
            cost.counts.clear()
            with measure(cost):
                response = request(*args, **kwargs)
            response.extensions['cost'] = cost.summary()
            return response

        client.request = measured
        record_validation(client, redis, emulator)
        record_incidents(client, private, emulator, offline)
        record_stable(client, redis, emulator, vectors, offline)
        assert not blocked.attempts and not stub.calls
    finally:
        stub.close()


if __name__ == '__main__':
    main()
