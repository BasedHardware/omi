"""SCA-11819: the Cohere GPU lane stays apart from Parakeet, in its languages, on its own two GPUs."""

import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest
import yaml

from config import stt_provider_policy as policy

BACKEND = Path(__file__).resolve().parents[2]
CHART = BACKEND / 'charts' / 'batch-pipeline-worker'
MONITORING = BACKEND / 'charts' / 'monitoring'
GO = BACKEND.parent / 'backend-go'
NAME = 'prod-omi-batch-pipeline-worker-cohere'
DIGEST = 'image.digest=sha256:' + 'b' * 64


def helm(*arguments, environment='prod'):
    binary = shutil.which('helm')
    if binary is None:
        pytest.skip('helm is not installed')
    values = CHART / f'{environment}_omi_batch-pipeline-worker_cohere_values.yaml'
    return subprocess.run(
        [binary, 'template', NAME.replace('prod', environment), str(CHART), '--namespace', f'{environment}-omi-backend']
        + ['-f', str(values), '--set', DIGEST, *arguments],
        capture_output=True,
        text=True,
    )


def objects(*arguments, environment='prod'):
    result = helm(*arguments, environment=environment)
    assert result.returncode == 0, result.stderr
    return {doc['kind']: doc for doc in yaml.safe_load_all(result.stdout) if doc}


def environment_of(deployment):
    (container,) = deployment['spec']['template']['spec']['containers']
    names = [entry['name'] for entry in container['env']]
    assert len(names) == len(set(names)), 'duplicate env names'
    return {entry['name']: entry.get('value') for entry in container['env']}


def test_go_and_python_agree_on_the_languages():
    source = (GO / 'internal/batch/rules/compute_routes.go').read_text()
    body = source[source.index('func CohereServes') : source.index('// VendorRouteConfig')]
    assert set(re.findall(r'"([a-z]{2})"', body)) == policy.COHERE_BATCH_LANGUAGES
    for code in ('ja', 'ko', 'zh', 'zh-TW', 'zh_CN', 'ar-EG', 'VI'):
        assert policy.cohere_batch_serves(code), code
    for code in (
        None,
        '',
        'multi',
        'und',
        'yue',
        'zh-HK',
        'zh-Hant-HK',
        'zh_MO',
        'he',
        'sr',
        'ta',
        'tr',
        'th',
        'hi',
        'en',
    ):
        assert not policy.cohere_batch_serves(code), code
    parakeet = policy.PARAKEET_SUPPORTED_LANGUAGES_BY_MODEL['nvidia/parakeet-tdt-0.6b-v3']
    assert parakeet.isdisjoint(policy.COHERE_BATCH_LANGUAGES)


def test_prod_release_is_a_separate_one_to_two_gpu_pool():
    rendered = objects()
    # The Parakeet release owns the service account and every CronJob; this one renders neither.
    assert set(rendered) == {'Deployment', 'HorizontalPodAutoscaler', 'PodMonitoring'}
    assert {doc['metadata']['name'] for doc in rendered.values()} == {NAME}
    pod = rendered['Deployment']['spec']['template']
    # The Parakeet HPA sums GPU time over pods with its name label, and its pool is fully used at peak.
    assert pod['metadata']['labels']['app.kubernetes.io/name'] == 'batch-pipeline-worker-cohere'
    assert pod['spec']['nodeSelector'] == {
        'cloud.google.com/gke-nodepool': 'batch-cohere-pool',
        'node.kubernetes.io/instance-type': 'g2-standard-8',
    }
    (container,) = pod['spec']['containers']
    assert container['resources']['limits']['nvidia.com/gpu'] == 1
    env = environment_of(rendered['Deployment'])
    assert env['BATCH_PIPELINE_PYTHON_SCHEDULER_ENABLED'] == 'false'
    assert (env['BATCH_PIPELINE_GO_COMPUTE_ENABLED'], env['BATCH_PIPELINE_GO_COMPUTE_ROUTE']) == ('1', 'cohere')
    assert (env['BATCH_PIPELINE_WORDS_PROVIDER'], env['BATCH_PIPELINE_POOL_KIND']) == ('cohere2', 'dedicated_batch')
    assert env['BATCH_PIPELINE_PARAKEET_PHRASE_BOOSTING_ENABLED'] == 'false'
    assert container['resources']['limits']['memory'] == '26Gi'
    assert 'command' not in container
    dockerfile = (BACKEND / 'diarizer/Dockerfile.batch-pipeline-cohere').read_text()
    assert 'CMD ["/opt/pumps-venv/bin/python", "-m", "diarizer.cohere2_pod"]' in dockerfile
    assert [port['containerPort'] for port in container['ports']] == [8080]
    assert env['BATCH_PIPELINE_COHERE2_VLLM_URL'] == 'http://127.0.0.1:8000/v1/audio/transcriptions'
    assert 'BATCH_PIPELINE_LIVE_EMBEDDING_PORT' not in env
    assert 'SONIOX_API_KEY' not in env
    assert env['BATCH_PIPELINE_STAGE_PROFILING_ENABLED'] == 'true'
    assert env['PYTORCH_CUDA_ALLOC_CONF'] == 'expandable_segments:True'
    for key, value in {
        'COHERE2_CONCURRENCY': '4',
        'WORKER_PROCESSES': '3',
        'WORKER_PIPELINE_DEPTH': '3',
        'MPS_CLIENT_MEMORY_LIMIT': '2500M',
        'WINDOW_SECONDS': '90',
        'CONTEXT_SECONDS': '5',
        'PADDED_SECONDS': '800',
        'MODEL_BATCH_SIZE': '8',
    }.items():
        assert env['BATCH_PIPELINE_' + key] == value
    hpa = rendered['HorizontalPodAutoscaler']['spec']
    assert (hpa['minReplicas'], hpa['maxReplicas']) == (1, 2)
    assert hpa['behavior']['scaleDown']['stabilizationWindowSeconds'] == 3600


def test_engine_env_reaches_the_worker_but_cannot_point_it_at_parakeet():
    env = environment_of(objects('--set-string', 'cohereWorker.env.BATCH_PIPELINE_MODEL_BATCH_SIZE=3')['Deployment'])
    assert env['BATCH_PIPELINE_MODEL_BATCH_SIZE'] == '3'
    for flag, message in (
        ('cohereWorker.env.BATCH_PIPELINE_GO_COMPUTE_ROUTE=parakeet', 'may not set'),
        ('enabled=true,gcpServiceAccount=x@example.invalid', 'separate release'),
        ('cohereWorker.maxReplicas=3', '1 to 2 GPUs'),
        ('cohereWorker.minReplicas=0', '1 to 2 GPUs'),
        ('image.digest=latest', 'pinned sha256'),
    ):
        result = helm('--set', flag)
        assert result.returncode != 0 and message in result.stderr, flag


def test_dev_release_names_the_workerd_it_tests():
    assert 'goComputeUrl is required' in helm(environment='dev').stderr
    url = 'https://workerd.example'
    rendered = objects('--set-string', f'worker.goComputeUrl={url},worker.goComputeAudience={url}', environment='dev')
    assert set(rendered) == {'Deployment', 'HorizontalPodAutoscaler', 'PodMonitoring'}
    env = environment_of(rendered['Deployment'])
    assert env['BATCH_PIPELINE_GO_COMPUTE_URL'] == url
    assert env['BATCH_PIPELINE_STAGE_PROFILING_ENABLED'] == 'true'


@pytest.mark.parametrize('environment', ['prod', 'dev', 'staging'])
def test_the_parakeet_release_renders_nothing_of_the_lane(environment):
    binary = shutil.which('helm')
    if binary is None:
        pytest.skip('helm is not installed')
    values = CHART / f'{environment}_omi_batch-pipeline-worker_values.yaml'
    command = [binary, 'template', 'x', str(CHART), '--namespace', 'prod-omi-backend', '-f', str(values)]
    result = subprocess.run([*command, '--set-string', DIGEST], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert 'cohere' not in result.stdout.lower()


def test_hpa_inputs_have_a_scrape_and_an_adapter_rule():
    adapter = yaml.safe_load((MONITORING / 'prometheus-adapter/prod_omi_prometheus_adapter.yaml').read_text())
    rules = {rule['name']['as']: rule for rule in adapter['rules']['external']}
    names = {m['external']['metric']['name'] for m in objects()['HorizontalPodAutoscaler']['spec']['metrics']}
    assert names == {'omi_batch_cohere_queue_age_seconds', 'omi_batch_cohere_gpu_busy_seconds'} <= rules.keys()
    text = (MONITORING / 'kube-prometheus-stack/prod_omi_monitoring_values.yaml').read_text()
    jobs = {job['job_name']: job for job in find_scrape_jobs(yaml.safe_load(text))}
    kept = [r for r in jobs['cohere-queue-metrics']['metric_relabel_configs'] if r.get('action') == 'keep']
    assert [r['regex'] for r in kept] == ['omi_go_batch_route_oldest_runnable_age_seconds;cohere']
    worker = jobs['cohere-worker-metrics']
    assert worker['relabel_configs'][0]['regex'] == 'batch-pipeline-worker-cohere'
    # Renamed at the scrape, so the Parakeet fleet's queries cannot see these pods.
    renamed = worker['metric_relabel_configs'][-1]
    assert (renamed['target_label'], renamed['replacement']) == ('__name__', 'omi_batch_cohere_stage_seconds_sum')
    assert renamed['replacement'] in rules['omi_batch_cohere_gpu_busy_seconds']['metricsQuery']
    assert 'max by (namespace, pod)' in rules['omi_batch_cohere_gpu_busy_seconds']['metricsQuery']
    # Prometheus anchors the relabel regex: the Parakeet job must not take these pods.
    parakeet = [r for r in jobs['batch-pipeline-worker-metrics']['relabel_configs'] if r.get('action') == 'keep'][0]
    assert not re.fullmatch(parakeet['regex'], 'batch-pipeline-worker-cohere')


def find_scrape_jobs(node):
    if isinstance(node, dict):
        if 'job_name' in node:
            yield node
        for value in node.values():
            yield from find_scrape_jobs(value)
    elif isinstance(node, list):
        for value in node:
            yield from find_scrape_jobs(value)


def test_alerts_read_what_workerd_and_the_chart_export():
    rules = {r['uid']: r for r in json.loads((MONITORING / 'alerts/go-batch.json').read_text())}
    source = (GO / 'cmd/workerd/cohere_lane.go').read_text() + (
        GO / 'internal/adapters/sessionstore/cohere.go'
    ).read_text()
    expr = {uid: r['data'][0]['model']['expr'] for uid, r in rules.items() if 'cohere' in uid}
    assert len(expr) == 4
    for uid in ('omi-go-batch-cohere-fallback-rate-high', 'omi-go-batch-cohere-pool-not-ready'):
        (metric,) = set(re.findall(r'omi_go_batch_cohere_\w+', expr[uid]))
        assert f'Name: "{metric}"' in source
    assert all(f'"{state}"' in source or f"'{state}'" in source for state in ('unhealthy', 'breaker'))
    # workerd moves a waiting chunk at five minutes, so the ticket has to come before that.
    assert 'CohereMaxWait = 5 * time.Minute' in source
    assert rules['omi-go-batch-cohere-queue-age-high']['data'][1]['model']['expression'] == '$A > 240'
    (container,) = objects()['Deployment']['spec']['template']['spec']['containers']
    assert f'container="{container["name"]}"' in expr['omi-go-batch-cohere-vram-high']
