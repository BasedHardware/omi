from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
import yaml

from scripts.listen_canary_routes import BACKEND_ROOT, HOST, INCUMBENT, RULE_PATHS, URL_MAP
from scripts.listend_routes import check_drain, drained, install, inverse, main

CHART = Path(__file__).resolve().parents[3] / 'backend-go/deploy/listend'
CIDRS = ['10.4.0.0/24', 'fd00::/64']
ROUTE = {
    'canaryPercent': 1,
    'backendService': 'listend-test',
    'podCIDRs': CIDRS,
    'receiverTrustedCIDRs': CIDRS,
}
RECEIVER = {'LISTEN_EDGE_TRUSTED_CIDRS': ','.join(CIDRS)}
BEFORE = {
    'name': URL_MAP,
    'fingerprint': 'before',
    'hostRules': [{'hosts': [HOST], 'pathMatcher': 'api'}],
    'pathMatchers': [
        {
            'name': 'api',
            'pathRules': [
                {'paths': sorted(RULE_PATHS), 'service': INCUMBENT, 'routeAction': {'timeout': {'seconds': '60'}}}
            ],
        },
        {'name': 'other', 'defaultService': 'unchanged'},
    ],
}


def test_inverse_restores_exact_rule_and_refuses_drift():
    original = deepcopy(BEFORE)
    patch = install(BEFORE, ROUTE, RECEIVER)
    assert BEFORE == original
    assert patch['fingerprint'] == 'before'
    old, new = patch['pathMatchers'][0]['pathRules']
    assert set(old['paths']) == RULE_PATHS - {'/v4/listen'}
    assert old['service'] == INCUMBENT
    assert new['paths'] == ['/v4/listen']
    assert new['routeAction']['weightedBackendServices'] == [
        {'backendService': INCUMBENT, 'weight': 99},
        {'backendService': BACKEND_ROOT + 'listend-test', 'weight': 1},
    ]
    live = {**BEFORE, **patch, 'fingerprint': 'installed'}
    restore = inverse(BEFORE, ROUTE, RECEIVER, live)
    assert restore == {'pathMatchers': original['pathMatchers'], 'fingerprint': 'installed'}
    for changed in ({'fingerprint': 'before'}, {'hostRules': []}, {'pathMatchers': []}):
        with pytest.raises(ValueError):
            inverse(BEFORE, ROUTE, RECEIVER, {**live, **changed})


@pytest.mark.parametrize('share', [0, -1, 101, True, '1', 1.5])
def test_invalid_share(share):
    with pytest.raises(ValueError):
        install(BEFORE, {**ROUTE, 'canaryPercent': share}, RECEIVER)


def test_cli_requires_live_map_to_promote(tmp_path, monkeypatch, capsys):
    target = {**ROUTE, 'canaryPercent': 25}
    admission = tmp_path / 'admission.json'
    admission.write_text(json.dumps({'before': BEFORE, 'route': target, 'receiver': RECEIVER}))
    argv = ['listend_routes', str(admission)]
    monkeypatch.setattr(sys, 'argv', argv)
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2
    assert '--advance' in capsys.readouterr().err
    live = tmp_path / 'live.json'
    live.write_text(json.dumps({**BEFORE, **install(BEFORE, ROUTE, RECEIVER), 'fingerprint': 'one'}))
    monkeypatch.setattr(sys, 'argv', [*argv, '--advance', str(live)])
    main()
    assert json.loads(capsys.readouterr().out) == {**install(BEFORE, target, RECEIVER), 'fingerprint': 'one'}


@pytest.mark.parametrize('cidrs', [[], ['0.0.0.0/0'], ['10.0.0.1/24'], ['10.4.0.0/33'], ['invalid'], CIDRS[:1]])
def test_receiver_refuses_malformed_or_different_networks(cidrs):
    with pytest.raises(ValueError):
        install(BEFORE, {**ROUTE, 'podCIDRs': cidrs, 'receiverTrustedCIDRs': cidrs}, RECEIVER)
    with pytest.raises(ValueError):
        install(BEFORE, ROUTE, {'LISTEN_EDGE_TRUSTED_CIDRS': ' '.join(cidrs)})


@pytest.mark.skipif(not shutil.which('helm'), reason='Helm required to render the chart')
def test_render_dark_and_canary():
    def render(values):
        return subprocess.run(
            ['helm', 'template', 'prod-omi-listend', str(CHART), '-f', '-'],
            input=json.dumps(values),
            capture_output=True,
            text=True,
            check=False,
        )

    def resources(values):
        output = render(values)
        assert output.returncode == 0, output.stderr
        return {doc['kind']: doc for doc in yaml.safe_load_all(output.stdout)}

    dark = resources({})
    annotations = dark['Service']['metadata']['annotations']
    assert json.loads(annotations['omi.me/listend-route'])['canaryPercent'] == 0
    assert 'cloud.google.com/neg' not in annotations
    assert dark['Deployment']['spec']['replicas'] == 0
    pod = dark['Deployment']['spec']['template']['spec']
    assert pod['terminationGracePeriodSeconds'] >= 120
    container = pod['containers'][0]
    assert container['lifecycle']['preStop']['sleep']['seconds'] + 110 < pod['terminationGracePeriodSeconds']
    assert {item['name']: item['value'] for item in container['env']}['LISTEND_EDGE_PERCENT'] == '0'
    canary = {
        'route': ROUTE,
        'negName': 'relay-neg',
        'replicaCount': 2,
        'firebaseProject': 'based-hardware',
        'upstream': 'ws://prod-omi-backend-listen:8080',
        'image': 'gcr.io/based-hardware/listend@sha256:' + 'a' * 64,
    }
    for share in (1, 25, 100):
        route = {**ROUTE, 'canaryPercent': share}
        rendered = resources({**canary, 'route': route})
        assert json.loads(rendered['Service']['metadata']['annotations']['omi.me/listend-route']) == route
        env = rendered['Deployment']['spec']['template']['spec']['containers'][0]['env']
        assert {item['name']: item['value'] for item in env}['LISTEND_EDGE_PERCENT'] == '0'
    for change in ({'canaryPercent': 101}, {'receiverTrustedCIDRs': []}, {'podCIDRs': ['10.0.0.0/8']}):
        assert render({**canary, 'route': {**ROUTE, **change}}).returncode != 0
    assert render({'edgePercent': 1}).returncode != 0
    assert render({'route': ROUTE}).returncode != 0


def test_teardown_requires_route_readback_and_every_pod_idle():
    labels = {'app.kubernetes.io/instance': 'prod-omi-listend', 'app.kubernetes.io/name': 'listend'}
    evidence = {
        'restored': {**BEFORE, 'fingerprint': 'restored'},
        'restoredAt': 100,
        'inventoryAt': 102,
        'deployment': {
            'metadata': {'name': 'prod-omi-listend', 'namespace': 'prod-omi-backend', 'generation': 3},
            'spec': {'replicas': 2},
            'status': {'observedGeneration': 3, 'replicas': 2, 'updatedReplicas': 2},
        },
        'pods': {
            'metadata': {'resourceVersion': '123'},
            'items': [
                {'metadata': {'uid': uid, 'namespace': 'prod-omi-backend', 'labels': labels}}
                for uid in ('relay-1', 'relay-2')
            ],
        },
        'active': {uid: {'count': 0, 'at': 105} for uid in ('relay-1', 'relay-2')},
    }
    assert drained(BEFORE, evidence, 110)['drained']
    # Restoring identical contents can restore the same hash. The fresh live read establishes recency.
    assert drained(BEFORE, {**evidence, 'restored': BEFORE}, 110)['drained']
    for sample in ({'count': 1}, {'count': False}, {'at': 99}, {'at': 111}):
        changed = deepcopy(evidence)
        changed['active']['relay-1'].update(sample)
        with pytest.raises(ValueError):
            drained(BEFORE, changed, 110)
    with pytest.raises(ValueError):
        drained(BEFORE, evidence, 131)
    with pytest.raises(ValueError):
        drained(BEFORE, {**evidence, 'restored': {**BEFORE, **install(BEFORE, ROUTE, RECEIVER)}}, 110)
    incomplete = deepcopy(evidence)
    del incomplete['active']['relay-2']
    with pytest.raises(ValueError):
        drained(BEFORE, incomplete, 110)
    incomplete['pods']['items'].pop()
    with pytest.raises(ValueError):
        drained(BEFORE, incomplete, 110)


def test_unrelated_backend_is_not_a_relay():
    with pytest.raises(ValueError):
        install(BEFORE, {**ROUTE, 'backendService': 'backend-sync'}, RECEIVER)


def test_drain_reads_live_inventory_and_refuses_a_replaced_pod(monkeypatch):
    restored = {**BEFORE, 'fingerprint': 'after'}
    deployment = {
        'metadata': {'name': 'prod-omi-listend', 'namespace': 'prod-omi-backend', 'generation': 2},
        'spec': {'replicas': 1},
        'status': {'observedGeneration': 2, 'replicas': 1, 'updatedReplicas': 1},
    }
    pod = {
        'metadata': {
            'uid': 'uid',
            'name': 'relay-1',
            'namespace': 'prod-omi-backend',
            'labels': {'app.kubernetes.io/instance': 'prod-omi-listend', 'app.kubernetes.io/name': 'listend'},
        }
    }
    pods = {'metadata': {'resourceVersion': '123'}, 'items': [pod]}
    replacement = deepcopy(pods)
    replacement['items'][0]['metadata']['uid'] = 'another'
    zero = 'omi_listend_active_sessions{admission="pass"} 0\n'

    def verify(gauge=zero, latest=pods, after=restored):
        replies = iter(
            [
                json.dumps(restored),
                json.dumps(deployment),
                json.dumps(pods),
                gauge,
                json.dumps(latest),
                json.dumps(after),
            ]
        )
        calls = []

        def read(command, **kwargs):
            calls.append(command)
            return next(replies)

        monkeypatch.setattr(subprocess, 'check_output', read)
        result = check_drain(BEFORE)
        assert calls[0][1:4] == ['compute', 'url-maps', 'describe']
        assert calls[3][-1].endswith('/pods/relay-1:8080/proxy/metrics')
        assert calls[2] == calls[4]
        return result

    assert verify()['drained']
    with pytest.raises(ValueError):
        verify(gauge='')
    with pytest.raises(ValueError):
        verify(gauge=zero + 'omi_listend_active_sessions{admission="edge"} 1\n')
    with pytest.raises(ValueError):
        verify(latest=replacement)
    with pytest.raises(ValueError):
        verify(after=BEFORE)
