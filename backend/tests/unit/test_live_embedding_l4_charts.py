"""SCA-5987: batch L4 pods serve live /v2/embedding; the diarizer release holds the one traffic switch."""

from pathlib import Path
import shutil
import subprocess

import pytest
import yaml

CHARTS = Path(__file__).resolve().parents[2] / 'charts'
BATCH = CHARTS / 'batch-pipeline-worker'
DIARIZER = CHARTS / 'diarizer'
BATCH_RELEASE = 'prod-omi-batch-pipeline-worker'
DIGEST = 'sha256:' + 'a' * 64


def render(chart, release, values, *arguments):
    helm = shutil.which('helm')
    if helm is None:
        pytest.skip('Helm unavailable; render check runs on the packaging host')
    result = subprocess.run(
        [helm, 'template', release, str(chart), '--namespace', 'prod-omi-backend', '-f', str(values), *arguments],
        capture_output=True,
        text=True,
    )
    return result


def documents(result):
    assert result.returncode == 0, result.stderr
    return [doc for doc in yaml.safe_load_all(result.stdout) if doc]


def by_kind(docs, kind):
    return {doc['metadata']['name']: doc for doc in docs if doc['kind'] == kind}


def batch(*arguments):
    return render(
        BATCH,
        BATCH_RELEASE,
        BATCH / 'prod_omi_batch-pipeline-worker_values.yaml',
        '--set',
        f'image.digest={DIGEST}',
        *arguments,
    )


def diarizer(percent):
    return render(
        DIARIZER,
        'prod-omi-diarizer',
        DIARIZER / 'prod_omi_diarizer_values.yaml',
        '--set',
        'image.tag=synthetic',
        '--set',
        f'liveEmbeddingL4.percent={percent}',
    )


def worker(deployment):
    return next(c for c in deployment['spec']['template']['spec']['containers'] if c['name'] == 'worker')


def test_prod_primary_serves_embedding_and_no_other_instance_does():
    deployments = by_kind(documents(batch()), 'Deployment')
    primary = deployments.pop(BATCH_RELEASE)
    labels = primary['spec']['template']['metadata']['labels']
    assert labels['omi.ai/live-embedding'] == BATCH_RELEASE
    container = worker(primary)
    assert {'name': 'embedding', 'containerPort': 8090} in container['ports']
    env = {e['name']: e.get('value') for e in container['env']}
    assert env['BATCH_PIPELINE_LIVE_EMBEDDING_PORT'] == '8090'
    assert env['BATCH_PIPELINE_LIVE_EMBEDDING_MEMORY_LIMIT'] == '2560M'
    assert int(env['BATCH_PIPELINE_WORKER_PROCESSES']) >= 2  # The MPS supervisor path.
    others = [
        d
        for d in deployments.values()
        if d['spec']['template']['metadata']['labels'].get('app.kubernetes.io/name') == 'batch-pipeline-worker'
    ]
    assert [d['metadata']['name'] for d in others] == [f'{BATCH_RELEASE}-t4']
    for other in others:  # The T4 fallback stays a pure batch worker.
        assert 'omi.ai/live-embedding' not in other['spec']['template']['metadata']['labels']
        assert not any(e['name'].startswith('BATCH_PIPELINE_LIVE_EMBEDDING') for e in worker(other)['env'])


def test_backend_service_pdb_and_gateway_policies_select_only_serving_pods():
    docs = documents(batch())
    name = f'{BATCH_RELEASE}-live-embedding'
    service = by_kind(docs, 'Service')[name]
    selector = {'app.kubernetes.io/name': 'batch-pipeline-worker', 'omi.ai/live-embedding': BATCH_RELEASE}
    assert service['spec']['selector'] == selector
    assert service['spec']['ports'] == [{'name': 'http', 'port': 8080, 'targetPort': 'embedding', 'protocol': 'TCP'}]
    assert by_kind(docs, 'PodDisruptionBudget')[name]['spec'] == {
        'maxUnavailable': 1,
        'selector': {'matchLabels': selector},
    }
    assert by_kind(docs, 'HealthCheckPolicy')[name]['spec']['targetRef']['name'] == name
    assert by_kind(docs, 'GCPBackendPolicy')[name]['spec']['default']['timeoutSec'] == 30


def test_switch_names_the_batch_service_and_pods_exactly():
    switch = yaml.safe_load((DIARIZER / 'prod_omi_diarizer_values.yaml').read_text())['liveEmbeddingL4']
    service = by_kind(documents(batch()), 'Service')[f'{BATCH_RELEASE}-live-embedding']
    assert switch['serviceName'] == service['metadata']['name']
    assert switch['servicePort'] == service['spec']['ports'][0]['port']
    assert switch['podSelector'] == service['spec']['selector']
    assert switch['targetPort'] == service['spec']['ports'][0]['targetPort']
    assert switch['percent'] == 100  # The end state; Release ramps 10 -> 100 with the T4 up first.


def test_disabled_renders_no_embedding_surface():
    docs = documents(batch('--set', 'liveEmbedding.enabled=false'))
    assert not any('live-embedding' in doc['metadata']['name'] for doc in docs)
    assert (
        'omi.ai/live-embedding'
        not in by_kind(docs, 'Deployment')[BATCH_RELEASE]['spec']['template']['metadata']['labels']
    )


@pytest.mark.parametrize(
    'arguments,message',
    [
        (('--set', 'worker.processes=1'), 'processes >= 2'),
        (('--set', 'liveEmbedding.mpsMemoryLimit='), 'cap the embedding client'),
        (('--set', 'liveEmbedding.port=8082'), '8084'),
    ],
)
def test_unsafe_embedding_settings_refuse_to_render(arguments, message):
    result = batch(*arguments)
    assert result.returncode != 0 and message in result.stderr


def route_rules(docs, name='prod-omi-diarizer-gw'):
    return by_kind(docs, 'HTTPRoute')[name]['spec']['rules']


def test_percent_zero_changes_nothing_for_callers():
    docs = documents(diarizer(0))
    assert len(route_rules(docs)) == 1
    service = by_kind(docs, 'Service')['prod-omi-diarizer']
    assert service['spec']['selector']['app.kubernetes.io/name'] == 'diarizer'
    assert service['spec']['ports'][0]['targetPort'] == 8080


def test_partial_percent_weights_only_the_gateway_embedding_route():
    docs = documents(diarizer(10))
    embedding, default = route_rules(docs)
    assert embedding['matches'] == [{'path': {'type': 'PathPrefix', 'value': '/diarizer/v2/embedding'}}]
    assert embedding['filters'][0]['urlRewrite']['path']['replacePrefixMatch'] == '/v2/embedding'
    assert [(ref['name'], ref['weight']) for ref in embedding['backendRefs']] == [
        ('prod-omi-diarizer-gw', 90),
        (f'{BATCH_RELEASE}-live-embedding', 10),
    ]
    assert default['backendRefs'] == [{'name': 'prod-omi-diarizer-gw', 'port': 8080}]
    # Plain Services cannot weight: in-cluster callers stay on the T4 pods below 100.
    assert by_kind(docs, 'Service')['prod-omi-diarizer']['spec']['selector']['app.kubernetes.io/name'] == 'diarizer'


def test_full_percent_moves_every_caller_and_keeps_the_t4_route_for_other_paths():
    docs = documents(diarizer(100))
    embedding, default = route_rules(docs)
    assert [(ref['name'], ref['weight']) for ref in embedding['backendRefs']] == [
        (f'{BATCH_RELEASE}-live-embedding', 100)
    ]
    assert default['backendRefs'][0]['name'] == 'prod-omi-diarizer-gw'
    service = by_kind(docs, 'Service')['prod-omi-diarizer']
    assert service['spec']['selector']['omi.ai/live-embedding'] == BATCH_RELEASE
    assert service['spec']['ports'][0]['targetPort'] == 'embedding'
    # The T4 Deployment and its Gateway Service stay for rollback and the SCA-5987 scale-to-zero follow-up.
    assert 'prod-omi-diarizer' in by_kind(docs, 'Deployment')
    assert by_kind(docs, 'Service')['prod-omi-diarizer-gw']['spec']['selector']['app.kubernetes.io/name'] == 'diarizer'


def test_out_of_range_percent_refuses_to_render():
    result = diarizer(101)
    assert result.returncode != 0 and '[0, 100]' in result.stderr


def test_prod_end_state_serves_every_caller_from_l4_with_the_t4_at_zero():
    docs = documents(
        render(
            DIARIZER, 'prod-omi-diarizer', DIARIZER / 'prod_omi_diarizer_values.yaml', '--set', 'image.tag=synthetic'
        )
    )
    embedding, default = route_rules(docs)
    assert [(ref['name'], ref['weight']) for ref in embedding['backendRefs']] == [
        (f'{BATCH_RELEASE}-live-embedding', 100)
    ]
    assert by_kind(docs, 'Service')['prod-omi-diarizer']['spec']['selector']['omi.ai/live-embedding'] == BATCH_RELEASE
    # No HPA: a positive-minimum HPA rescales an explicit zero (prod VAD, 2026-11-28).
    assert by_kind(docs, 'Deployment')['prod-omi-diarizer']['spec']['replicas'] == 0
    assert 'HorizontalPodAutoscaler' not in {doc['kind'] for doc in docs}
    # Every other path still routes to the T4 Gateway Service: 0 requests in 7 days (2026-12-19).
    assert default['backendRefs'][0]['name'] == 'prod-omi-diarizer-gw'


def test_diarizer_batch_release_never_takes_the_live_switch():
    docs = documents(
        render(
            DIARIZER,
            'prod-omi-diarizer-batch',
            DIARIZER / 'prod_omi_diarizer_values.yaml',
            '-f',
            str(DIARIZER / 'prod_omi_diarizer_batch_values.yaml'),
            '--set',
            'image.tag=synthetic',
        )
    )
    service = by_kind(docs, 'Service')['prod-omi-diarizer-batch']
    assert service['spec']['selector']['app.kubernetes.io/name'] == 'diarizer'
    assert service['spec']['ports'][0]['targetPort'] == 8080
    assert len(route_rules(docs, 'prod-omi-diarizer-batch-gw')) == 1


def test_service_fails_closed_on_a_live_install_without_ready_l4_endpoints():
    # helm template has no cluster, so lookup is empty and the guard is skipped offline; on a
    # live install a positive percent needs a ready endpoint behind the L4 Service (ro-prod
    # helm template --dry-run=server, 2026-12-19: percent 10 and 100 refused, 0 rendered).
    guard = (DIARIZER / 'templates' / 'service.yaml').read_text()
    assert 'lookup "discovery.k8s.io/v1" "EndpointSlice"' in guard
    assert 'lookup "v1" "Service" .Release.Namespace (include "diarizer.fullname" .)' in guard
    assert 'needs a ready endpoint behind' in guard
