"""Record publisher validation and beta candidate scenarios against the local Python app."""

import json
import os
from pathlib import Path

from parity.port_goldens import app as harness
from parity.port_goldens.snapshot import Emulator, loopback_emulator_host


def record_validation(client, redis, emulator):
    import base64
    import gzip

    redis.flushdb()
    emulator.clear()
    beta = ('Authorization', 'Bearer ' + harness.TEST_SECRETS['BETA_PROMOTION_TOKEN'])
    preview = ('Secret-Key', harness.TEST_SECRETS['DESKTOP_PREVIEW_PUBLISH_KEY'])
    rows = []
    for method, route, auth in [
        ('POST', 'beta/candidates/reserve', beta),
        ('POST', 'beta/promote-candidate', beta),
        ('POST', 'previews/publish', preview),
        ('DELETE', 'previews/try-me', preview),
    ]:
        path = '/v2/desktop/' + route
        for key in [auth, None, (auth[0], 'invalid')]:
            auth_headers = [list(key)] if key else []
            bodies = [('application/json', text) for text in ('', '{', 'null', '[]', '{}', '{"junk":1}')]
            bodies.extend([('text/plain', '{}'), ('application/vnd.test+json', '{'), ('application/json', '\ufeff{}')])
            for media, text in bodies:
                headers = [['Content-Type', media], *auth_headers]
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
    packed = gzip.compress(json.dumps(rows, separators=(',', ':'), sort_keys=True).encode(), mtime=0)
    Path(__file__).with_name('validation.json').write_text(
        json.dumps({'encoding': 'gzip+base64', 'data': base64.b64encode(packed).decode()}) + '\n'
    )
    print(len(rows), 'publisher validation cases recorded')


def main():
    harness.freeze_clock(harness.parse_instant("2026-12-26T03:04:05.125Z"))
    host = loopback_emulator_host()
    project = 'demo-desktop-vectors'
    from redis import Redis

    addr, port = os.environ['REDIS_TEST_ADDR'].split(':')
    assert addr == '127.0.0.1' and os.environ['REDIS_TEST_PASSWORD'] == 'backend-go-test'
    private = Redis(host=addr, port=int(port), password='backend-go-test')
    assert private.ping() and not private.dbsize()
    blocked = harness._Blocked()
    stub = harness.ProviderStub([])
    try:
        app, _ = harness._hermetic_app(
            project,
            stub,
            blocked,
            'desktop-control',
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
        from record_beta import record_beta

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
        record_beta(client, private, emulator)
        assert not blocked.attempts and not stub.calls
    finally:
        stub.close()


if __name__ == '__main__':
    main()
