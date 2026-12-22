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
    assert switch['percent'] == 100  # Step 1: the T4 stays up; the chart gates the ramp on live endpoints.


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


def test_prod_step_two_serves_every_caller_from_l4_with_the_t4_stopped():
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
    # Step 2 (step 1 served 2026-12-20 04:02Z): the T4 is at zero with no HPA, since a kept
    # HPA would scale the zero back to its minimum. The Deployment stays for rollback.
    assert by_kind(docs, 'Deployment')['prod-omi-diarizer']['spec']['replicas'] == 0
    assert 'prod-omi-diarizer' not in by_kind(docs, 'HorizontalPodAutoscaler')
    # Every other path still routes to the T4 Gateway Service: 0 requests in 7 days (2026-12-19).
    assert default['backendRefs'][0]['name'] == 'prod-omi-diarizer-gw'


def test_prod_step_two_rollback_renders_the_t4_back_in_one_values_change():
    docs = documents(
        render(
            DIARIZER,
            'prod-omi-diarizer',
            DIARIZER / 'prod_omi_diarizer_values.yaml',
            '--set',
            'image.tag=synthetic,replicaCount=1,autoscaling.enabled=true,liveEmbeddingL4.percent=0',
        )
    )
    (rule,) = route_rules(docs)
    assert [ref['name'] for ref in rule['backendRefs']] == ['prod-omi-diarizer-gw']
    assert by_kind(docs, 'Service')['prod-omi-diarizer']['spec']['selector']['app.kubernetes.io/name'] == 'diarizer'
    assert 'replicas' not in by_kind(docs, 'Deployment')['prod-omi-diarizer']['spec']
    assert by_kind(docs, 'HorizontalPodAutoscaler')['prod-omi-diarizer']['spec']['minReplicas'] >= 1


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


ZONES = ['us-central1-a', 'us-central1-b', 'us-central1-c']
L4 = f'{BATCH_RELEASE}-live-embedding'


def endpoint_slice(*zones, ready=True, service=L4):
    return {
        'metadata': {'labels': {'kubernetes.io/service-name': service}},
        'endpoints': [{'zone': zone, 'conditions': {'ready': ready}} for zone in zones],
    }


def guard(tmp_path, percent, live, t4_zero=False, slices=(), zones=ZONES):
    """Renders diarizer.liveEmbeddingL4Guard with what service.yaml reads from the cluster on a live install."""
    helm = shutil.which('helm')
    if helm is None:
        pytest.skip('Helm unavailable; render check runs on the packaging host')
    chart = tmp_path / 'guard'
    (chart / 'templates').mkdir(parents=True, exist_ok=True)
    (chart / 'Chart.yaml').write_text('apiVersion: v2\nname: guard\nversion: 0.0.0\n')
    (chart / 'templates' / '_helpers.tpl').write_text((DIARIZER / 'templates' / '_helpers.tpl').read_text())
    (chart / 'templates' / 'guard.yaml').write_text('{{- include "diarizer.liveEmbeddingL4Guard" .Values.guard }}\n')
    values = {
        'percent': percent,
        'livePercent': live,
        't4Zero': t4_zero,
        'slices': list(slices),
        'serviceName': L4,
        'requiredZones': list(zones),
    }
    (chart / 'values.yaml').write_text(yaml.safe_dump({'guard': values}))
    return subprocess.run([helm, 'template', 'g', str(chart)], capture_output=True, text=True)


def refused(result, message):
    return result.returncode != 0 and message in result.stderr


def test_service_reads_the_live_route_service_and_endpoints_into_the_guard():
    service = (DIARIZER / 'templates' / 'service.yaml').read_text()
    assert 'include "diarizer.liveEmbeddingL4Guard"' in service
    assert 'lookup "discovery.k8s.io/v1" "EndpointSlice"' in service
    assert 'lookup "gateway.networking.k8s.io/v1" "HTTPRoute"' in service
    assert 'lookup "v1" "Service" .Release.Namespace (include "diarizer.fullname" .)' in service


def test_ramp_is_refused_today_with_no_l4_endpoints(tmp_path):
    # ro-prod 2026-12-19 08:11Z: no live-embedding Service, zero EndpointSlices, route at 0.
    assert refused(guard(tmp_path, 100, 0), 'in us-central1-a')
    assert refused(guard(tmp_path, 10, 0), 'in us-central1-a')


def test_ramp_needs_a_ready_endpoint_in_every_zone_not_just_one(tmp_path):
    # Panel F2: one ready endpoint must not allow the cutover.
    assert refused(guard(tmp_path, 100, 0, slices=[endpoint_slice('us-central1-a')]), 'in us-central1-b')
    unready_c = [endpoint_slice('us-central1-a', 'us-central1-b'), endpoint_slice('us-central1-c', ready=False)]
    assert refused(guard(tmp_path, 100, 10, slices=unready_c), 'in us-central1-c')
    other_service = [endpoint_slice(*ZONES, service='prod-omi-diarizer')]
    assert refused(guard(tmp_path, 100, 10, slices=other_service), 'in us-central1-a')
    ready = [endpoint_slice('us-central1-a', 'us-central1-b'), endpoint_slice('us-central1-c')]
    assert guard(tmp_path, 100, 0, slices=ready).returncode == 0
    assert refused(guard(tmp_path, 100, 0, slices=ready, zones=()), 'requiredZones is required')


def test_rollback_and_hold_never_wait_on_the_l4(tmp_path):
    # Every L4 endpoint gone: percent 0 with the T4 restored renders, and so does restoring the
    # T4 while routing stays where it is live.
    assert guard(tmp_path, 0, 100).returncode == 0
    assert guard(tmp_path, 100, 100).returncode == 0
    assert guard(tmp_path, 10, 100).returncode == 0


def test_t4_stops_only_after_the_full_ramp_is_live(tmp_path):
    ready = [endpoint_slice(*ZONES)]
    # Never in the render that first moves callers, even with every zone ready.
    assert refused(guard(tmp_path, 100, 0, t4_zero=True, slices=ready), 'the live T4 stays up')
    assert refused(guard(tmp_path, 100, 10, t4_zero=True, slices=ready), 'the live T4 stays up')
    # Step 2: live at 100 and every zone ready.
    assert guard(tmp_path, 100, 100, t4_zero=True, slices=ready).returncode == 0
    # A T4 at zero with no L4 traffic (maintenance) is not this guard's business.
    assert guard(tmp_path, 0, 0, t4_zero=True).returncode == 0


def test_steady_state_needs_two_ready_zones_not_three(tmp_path):
    # A batch scale-down to the floor of 3 can empty one zone (zone-blind victim choice):
    # with the T4 at zero and percent held at the live 100, two zones keep deploys moving.
    two = [endpoint_slice('us-central1-a'), endpoint_slice('us-central1-c')]
    assert guard(tmp_path, 100, 100, t4_zero=True, slices=two).returncode == 0
    one = [endpoint_slice('us-central1-a'), endpoint_slice('us-central1-b', 'us-central1-c', ready=False)]
    assert refused(guard(tmp_path, 100, 100, t4_zero=True, slices=one), 'in at least 2 of')
    assert refused(guard(tmp_path, 100, 100, t4_zero=True), 'Restore the T4')
    # A zone outside requiredZones does not count toward the two.
    stray = [endpoint_slice('us-central1-a', 'us-central1-f')]
    assert refused(guard(tmp_path, 100, 100, t4_zero=True, slices=stray), 'in at least 2 of')


def test_raise_still_needs_every_zone_when_two_are_ready(tmp_path):
    two = [endpoint_slice('us-central1-a', 'us-central1-b')]
    assert refused(guard(tmp_path, 100, 0, slices=two), 'in us-central1-c')
    assert refused(guard(tmp_path, 100, 10, slices=two), 'in us-central1-c')
    assert refused(guard(tmp_path, 10, 0, t4_zero=False, slices=two), 'in us-central1-c')


def test_rollback_always_renders_with_no_l4_endpoints(tmp_path):
    # Every L4 endpoint gone, from either step: percent 0 with the T4 restored, and the T4
    # restored with routing held where it is live.
    for live in (0, 10, 100):
        assert guard(tmp_path, 0, live).returncode == 0
        assert guard(tmp_path, live, live).returncode == 0
    assert guard(tmp_path, 0, 100, t4_zero=True).returncode == 0
