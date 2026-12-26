"""Exercise the production listener source gate with a simulated live route."""

import json

import pytest

from scripts import pusher_prod_canary
from scripts.listen_canary_routes import BACKEND_ROOT, HOST, INCUMBENT, PATHS, RULE_PATHS, SECOND_SLOT, URL_MAP

NAMESPACE = 'prod-omi-backend'
LISTEND_BACKEND = BACKEND_ROOT + 'custom-domains-api-omi-me-listend-49a4-be'
LISTEN_IMAGE = 'us-central1-docker.pkg.dev/project/repo/listen@sha256:' + 'a' * 64


def listen_pod(*, name='ready', ready=True, terminating=False):
    metadata = {'name': name}
    if terminating:
        metadata['deletionTimestamp'] = '2026-12-21T01:57:00Z'
    return {
        'metadata': metadata,
        'status': {
            'containerStatuses': [
                {
                    'name': 'backend-listen',
                    'ready': ready,
                    'imageID': 'docker-pullable://' + LISTEN_IMAGE,
                }
            ]
        },
    }


def test_runtime_digest_image_skips_terminating_not_ready_pods():
    pods = {
        'items': [
            listen_pod(name='ready-1'),
            listen_pod(name='ready-2'),
            listen_pod(name='old', ready=False, terminating=True),
        ]
    }

    assert pusher_prod_canary._runtime_digest_image(pods, 'backend-listen') == LISTEN_IMAGE


def test_runtime_digest_image_refuses_live_not_ready_pod():
    pods = {'items': [listen_pod(name='ready'), listen_pod(name='live-unready', ready=False)]}

    with pytest.raises(pusher_prod_canary.CanaryError, match='non-ready or unidentified'):
        pusher_prod_canary._runtime_digest_image(pods, 'backend-listen')


def route_rules_with_listend(listen_service=INCUMBENT, *, v3_override=None):
    rules = []
    for priority, path in enumerate(sorted(RULE_PATHS), start=10):
        if path == '/v4/listen':
            target = {'service': LISTEND_BACKEND}
        elif path == '/v3/listen' and v3_override is not None:
            target = v3_override
        else:
            target = {'service': listen_service}
        rules.append({'priority': priority, 'matchRules': [{'fullPathMatch': path}], **target})
    return {
        'name': URL_MAP,
        'fingerprint': 'live',
        'hostRules': [{'hosts': [HOST], 'pathMatcher': 'api'}],
        'pathMatchers': [{'name': 'api', 'routeRules': rules}],
    }


def listen_route(**target):
    return {
        'name': URL_MAP,
        'fingerprint': 'live',
        'hostRules': [{'hosts': [HOST], 'pathMatcher': 'api'}],
        'pathMatchers': [{'name': 'api', 'pathRules': [{'paths': sorted(PATHS), **target}]}],
    }


def split_listen_route():
    return listen_route(
        routeAction={
            'weightedBackendServices': [
                {'backendService': INCUMBENT, 'weight': 90},
                {'backendService': SECOND_SLOT, 'weight': 10},
            ]
        }
    )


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
        (split_listen_route(), True, 1, 'Listen route is split'),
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


@pytest.mark.parametrize(
    'route,refusal',
    [
        (listen_route(service=INCUMBENT), None),
        (split_listen_route(), 'Listen route is split'),
        (listen_route(service=SECOND_SLOT), 'active Listen slot changed during qualification'),
    ],
    ids=['unchanged', 'split-after-clone', 'other-slot-after-clone'],
)
def test_record_canary_rechecks_listener_source_before_writing(monkeypatch, tmp_path, capsys, route, refusal):
    calls = mock_reads(monkeypatch, route)
    digest = 'sha256:' + 'a' * 64
    source_sha = 'b' * 40
    pusher = {
        'environment': 'prod',
        'source_sha': source_sha,
        'image': {'digest': digest},
        'expected_pod_template_sha256': digest,
        'live_pod_template_sha256': digest,
        'live_identity': {'replicas': 1, 'ready_replicas': 1},
    }
    semantic = {
        'status': 'PASS',
        'candidate': {
            'source_sha': source_sha,
            'image_digest': digest,
            'deployment_receipt_sha256': pusher_prod_canary.canonical_sha256(pusher),
        },
    }
    listener = {
        'source_deployment_name': 'prod-omi-backend-listen',
        'source_deployment_uid': 'source',
        'deployment_uid': 'listener',
        'pod_uid': 'pod',
        'runtime_image': f'listen@{digest}',
        'pusher_url_class': 'isolated_cluster_service',
        'ordinary_service_selector_excluded': True,
        'service_selectors_evaluated': 1,
        'service_selector_snapshot_sha256': digest,
    }
    output = tmp_path / 'evidence.json'
    command = [
        'record-canary',
        '--source-sha',
        source_sha,
        '--digest',
        digest,
        '--run-id',
        '1',
        '--output',
        str(output),
    ]
    for flag, receipt in {
        'semantic-evidence': semantic,
        'pusher-receipt': pusher,
        'listener-receipt': listener,
        'qualification-deployment-receipt': {},
    }.items():
        path = tmp_path / f'{flag}.json'
        path.write_text(json.dumps(receipt), encoding='utf-8')
        command.extend([f'--{flag}', str(path)])

    result = pusher_prod_canary.main(command)

    assert len(calls) == 1
    assert calls[0][:5] == ['gcloud', 'compute', 'url-maps', 'describe', URL_MAP]
    if refusal:
        assert result == 1
        assert refusal in capsys.readouterr().out
        assert not output.exists()
    else:
        assert result == 0
        assert json.loads(output.read_text(encoding='utf-8'))['status'] == 'PASS'


@pytest.mark.parametrize(
    'backend,release', [(INCUMBENT, 'prod-omi-backend-listen'), (SECOND_SLOT, 'prod-omi-backend-listen-slot-b')]
)
def test_preflight_resolves_active_slot_when_v4_listen_uses_listend(monkeypatch, backend, release):
    calls = mock_reads(monkeypatch, route_rules_with_listend(backend))

    assert pusher_prod_canary.main(['preflight-listener', '--namespace', NAMESPACE]) == 0
    assert [command[4:7] for command in calls[1:]] == [
        ['deployment', release, '-o'],
        ['service', release, '-o'],
        ['pods', '-l', f'release={release}'],
    ]


def test_preflight_still_refuses_split_listen_rules_when_v4_listen_uses_listend(monkeypatch, capsys):
    drifted = route_rules_with_listend(INCUMBENT, v3_override={'service': SECOND_SLOT})
    calls = mock_reads(monkeypatch, drifted)

    assert pusher_prod_canary.main(['preflight-listener', '--namespace', NAMESPACE]) == 1
    assert len(calls) == 1
    assert 'Listen route rules are not routed alike' in capsys.readouterr().out
