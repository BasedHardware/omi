"""Exercise the production listener source gate with a simulated live route."""

import pytest

from scripts import pusher_prod_canary
from scripts.listen_canary_routes import HOST, INCUMBENT, PATHS, SECOND_SLOT, URL_MAP

NAMESPACE = 'prod-omi-backend'


def listen_route(**target):
    return {
        'name': URL_MAP,
        'fingerprint': 'live',
        'hostRules': [{'hosts': [HOST], 'pathMatcher': 'api'}],
        'pathMatchers': [{'name': 'api', 'pathRules': [{'paths': sorted(PATHS), **target}]}],
    }


def mock_reads(monkeypatch, route, *, ready=True):
    calls = []

    def run_json(command, *, stdin=None):
        assert stdin is None
        calls.append(command)
        if command[:4] == ['gcloud', 'compute', 'url-maps', 'describe']:
            return route
        assert command[:4] == ['kubectl', '-n', NAMESPACE, 'get']
        kind, target = command[4:6]
        if kind == 'deployment':
            return {
                'metadata': {'name': target},
                'spec': {'selector': {'matchLabels': {'release': target}}},
            }
        if kind == 'service':
            return {'metadata': {'name': target}, 'spec': {'selector': {'release': target}}}
        assert (kind, target) == ('pods', '-l')
        release = command[6].removeprefix('release=')
        return {
            'items': [
                {
                    'metadata': {'labels': {'release': release}},
                    'status': {'conditions': [{'type': 'Ready', 'status': 'True' if ready else 'False'}]},
                }
            ]
        }

    monkeypatch.setattr(pusher_prod_canary, '_run_json', run_json)
    return calls


@pytest.mark.parametrize(
    'backend,release', [(INCUMBENT, 'prod-omi-backend-listen'), (SECOND_SLOT, 'prod-omi-backend-listen-slot-b')]
)
def test_source_reads_the_active_deployment_and_service(monkeypatch, backend, release):
    calls = mock_reads(monkeypatch, listen_route(service=backend))

    assert pusher_prod_canary.main(['preflight-listener', '--namespace', NAMESPACE]) == 0
    assert calls[0][4] == URL_MAP
    assert [command[4:7] for command in calls[1:]] == [
        ['deployment', release, '-o'],
        ['service', release, '-o'],
        ['pods', '-l', f'release={release}'],
    ]


@pytest.mark.parametrize(
    'route,ready,read_count,message',
    [
        (
            listen_route(
                routeAction={
                    'weightedBackendServices': [
                        {'backendService': INCUMBENT, 'weight': 90},
                        {'backendService': SECOND_SLOT, 'weight': 10},
                    ]
                }
            ),
            True,
            1,
            'Listen route is split',
        ),
        ({'name': URL_MAP}, True, 1, 'cannot resolve active Listen slot'),
        (listen_route(service=SECOND_SLOT), False, 4, 'has no ready pod'),
    ],
    ids=['split', 'unreadable', 'unready'],
)
def test_listener_refuses_before_writing(monkeypatch, tmp_path, capsys, route, ready, read_count, message):
    calls = mock_reads(monkeypatch, route, ready=ready)
    receipt = tmp_path / 'listener.json'

    assert pusher_prod_canary.main(['preflight-listener', '--namespace', NAMESPACE]) == 1
    assert len(calls) == read_count
    calls.clear()
    assert (
        pusher_prod_canary.main(
            [
                'create-listener',
                '--namespace',
                NAMESPACE,
                '--name',
                'prod-omi-listener-canary-1',
                '--pusher-url',
                'http://isolated-pusher:8080',
                '--output',
                str(receipt),
            ]
        )
        == 1
    )
    assert len(calls) == read_count
    assert not receipt.exists()
    assert message in capsys.readouterr().out
