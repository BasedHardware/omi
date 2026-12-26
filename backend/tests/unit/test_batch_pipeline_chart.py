"""Offline Helm contract: no deployment, dedicated pool and scoped queue age."""

from pathlib import Path
import base64
import json
import os
import re
import shutil
import subprocess

import pytest
import yaml

CHART = Path(__file__).resolve().parents[2] / 'charts' / 'batch-pipeline-worker'
# Rolls replace pods in place: no surge GPU, and no GPU node left empty mid-roll (SCA-3274).
NO_SURGE_ROLL = {'type': 'RollingUpdate', 'rollingUpdate': {'maxSurge': 0, 'maxUnavailable': '50%'}}
# Production stops one worker, then starts its replacement on the freed GPU (David, 2026-12-02).
PROD_ONE_AT_A_TIME_ROLL = {'type': 'RollingUpdate', 'rollingUpdate': {'maxSurge': 0, 'maxUnavailable': 1}}


def render(*arguments, namespace='synthetic'):
    helm = shutil.which('helm')
    if helm is None:
        pytest.skip('Helm unavailable; render check runs on the packaging host')
    # Production sweeps require their real namespace even in offline templates.
    if namespace == 'synthetic' and any('prod_omi_' in arg for arg in arguments):
        namespace = 'prod-omi-backend'
    return subprocess.run(
        [helm, 'template', 'synthetic-worker', str(CHART), '--namespace', namespace, *arguments],
        capture_output=True,
        text=True,
    )


def enabled_arguments():
    return [
        '--set',
        'enabled=true',
        '--set',
        'image.repository=synthetic/worker',
        '--set',
        'image.digest=sha256:' + 'a' * 64,
        '--set',
        'serviceAccountName=synthetic-worker',
        '--set',
        'gcpServiceAccount=synthetic-worker@example.invalid',
        '--set',
        'nodeSelector.env=dev',
        '--set',
        'stage=dev',
        '--set',
        'namespace=batch_pipeline_dev',
        '--set',
        'bucket=synthetic-batch',
        '--set',
        'secretName=synthetic-secret',
        '--set',
        'dataPlaneProject=demo-synthetic',
    ]


@pytest.mark.parametrize('percent,cap', [(0, 200), (10, 17)])
def test_shadow_settings_render_for_the_leads_activation(percent, cap):
    result = render(
        *enabled_arguments(),
        '--set',
        f'worker.shadowPercent={percent}',
        '--set',
        f'worker.shadowPaidRecoveryPerHour={cap}',
    )
    assert result.returncode == 0, result.stderr
    deployment = next(doc for doc in yaml.safe_load_all(result.stdout) if doc and doc.get('kind') == 'Deployment')
    env = {
        entry['name']: entry.get('value') for entry in deployment['spec']['template']['spec']['containers'][0]['env']
    }
    assert env['BATCH_PIPELINE_SHADOW_PERCENT'] == str(percent)
    assert env['BATCH_PIPELINE_SHADOW_PAID_RECOVERY_PER_HOUR'] == str(cap)


def test_privacy_redis_username_is_an_optional_key_of_the_same_secret():
    def bindings(*extra):
        result = render(*enabled_arguments(), *extra)
        assert result.returncode == 0, result.stderr
        deployment = next(doc for doc in yaml.safe_load_all(result.stdout) if doc and doc.get('kind') == 'Deployment')
        return {
            entry['name']: entry['valueFrom']['secretKeyRef']
            for entry in deployment['spec']['template']['spec']['containers'][0]['env']
            if entry['name'].startswith('BPP_WRITE_REDIS_')
        }

    # No secret named: the worker gets no dedicated-store binding at all.
    assert bindings() == {}
    assert bindings('--set', 'privacyDecisionRedisSecret=synthetic-redis') == {
        f'BPP_WRITE_REDIS_{suffix}': {'name': 'synthetic-redis', 'key': f'REDIS_DB_{suffix}', 'optional': True}
        for suffix in ('HOST', 'PORT', 'USERNAME', 'PASSWORD')
    }


def test_default_chart_has_no_resources_or_admission():
    values = yaml.safe_load((CHART / 'values.yaml').read_text())
    assert values['enabled'] is False and values['autoscaling']['minReplicas'] == 1
    assert values['autoscaling']['enabled'] is False
    assert values['autoscaling']['useClaimableReady'] is False
    assert values['autoscaling']['claimableExcludesDeep'] is False
    assert values['podMonitoring']['enabled'] is True
    assert values['worker']['batchSize'] == 8
    assert values['worker']['shardSpreadEnabled'] is True
    assert values['worker']['workerSilenceDispositionEnabled'] is False
    assert values['worker']['workerValidationDispositionEnabled'] is True
    assert values['worker']['diarizeSpeechOnlyEnabled'] is True
    assert 'shortSpeechSingleEnabled' not in values['worker']
    assert values['resources']['requests']['memory'] == '12Gi'
    assert values['resources']['limits']['memory'] == '14Gi'
    result = render()
    assert result.returncode == 0 and list(yaml.safe_load_all(result.stdout)) == []


def test_enabled_chart_pins_gpu_pool_image_and_age_autoscaling():
    result = render(*enabled_arguments(), '--set', 'autoscaling.enabled=true')
    assert result.returncode == 0, result.stderr
    manifests = {doc['kind']: doc for doc in yaml.safe_load_all(result.stdout) if doc}
    pod = manifests['Deployment']['spec']['template']['spec']
    assert pod['nodeSelector'] == {
        'cloud.google.com/gke-nodepool': 'batch-pipeline-pool',
        'service': 'batch-pipeline',
        'env': 'dev',
    }
    assert manifests['Deployment']['spec']['replicas'] == 1
    assert {(item['key'], item['operator'], item['value'], item['effect']) for item in pod['tolerations']} == {
        ('omi.ai/batch-pipeline', 'Equal', 'true', 'NoSchedule'),
        ('nvidia.com/gpu', 'Equal', 'present', 'NoSchedule'),
    }
    assert manifests['ServiceAccount']['metadata']['annotations'] == {
        'iam.gke.io/gcp-service-account': 'synthetic-worker@example.invalid'
    }
    container = pod['containers'][0]
    assert '@sha256:' in container['image']
    assert container['resources']['limits']['nvidia.com/gpu'] == '1'
    env = {v['name']: v.get('value') for v in container['env']}
    soniox = next(v for v in container['env'] if v['name'] == 'SONIOX_API_KEY')
    assert soniox['valueFrom']['secretKeyRef'] == {
        'name': 'synthetic-secret',
        'key': 'SONIOX_API_KEY',
        'optional': True,
    }
    assert env['BATCH_PIPELINE_MODEL_BATCH_SIZE'] == '8'
    assert env['BATCH_PIPELINE_WORKER_IO_CONCURRENCY'] == '5'
    assert env['BATCH_PIPELINE_FLIGHT_BATCHING_ENABLED'] == 'false'
    assert env['BATCH_PIPELINE_FLIGHT_BATCH_SECONDS'] == '1800'
    assert env['BATCH_PIPELINE_ENABLED'] == 'false' and env['BATCH_PIPELINE_PERCENT'] == '0'
    assert env['BATCH_PIPELINE_POOL_KIND'] == 'dedicated_batch'
    assert env['BATCH_PIPELINE_WORKER_VALIDATION_DISPOSITION_ENABLED'] == 'true'
    assert env['BATCH_PIPELINE_DIARIZE_SPEECH_ONLY_ENABLED'] == 'true'
    assert 'BATCH_PIPELINE_SHORT_SPEECH_SINGLE_ENABLED' not in env
    hpa = manifests['HorizontalPodAutoscaler']['spec']
    assert hpa['minReplicas'] == 1 and hpa['behavior']['scaleDown']['stabilizationWindowSeconds'] == 1800
    assert hpa['behavior']['scaleDown']['policies'] == [{'type': 'Pods', 'value': 1, 'periodSeconds': 600}]
    assert len(hpa['metrics']) == 2
    ready, chain = hpa['metrics']
    assert ready['external']['metric']['name'] == 'omi_batch_pipeline_admissible_ready_units'
    assert ready['external']['metric']['selector']['matchLabels'] == {
        'worker_release': 'synthetic-worker',
        'namespace': 'synthetic',
    }
    assert ready['external']['target'] == {'type': 'AverageValue', 'averageValue': '41'}
    assert chain['external']['metric']['name'] == 'omi_batch_pipeline_gpu_chain_busy_seconds'
    assert chain['external']['metric']['selector']['matchLabels'] == {'namespace': 'synthetic'}
    assert chain['external']['target'] == {'type': 'AverageValue', 'averageValue': '0.56'}


def test_enabled_chart_refuses_unpinned_image_and_unsampled_scale_to_zero():
    assert render('--set', 'enabled=true').returncode != 0
    result = render(*enabled_arguments(), '--set', 'autoscaling.enabled=true', '--set', 'autoscaling.minReplicas=0')
    assert result.returncode != 0 and 'independent sampler' in result.stderr


def test_enabled_release_scrapes_but_waits_for_live_series_before_autoscaling():
    result = render(*enabled_arguments())
    assert result.returncode == 0, result.stderr
    manifests = {doc['kind']: doc for doc in yaml.safe_load_all(result.stdout) if doc}
    assert 'HorizontalPodAutoscaler' not in manifests
    assert manifests['Deployment']['spec']['replicas'] == 1
    monitor = manifests['PodMonitoring']['spec']
    assert monitor['selector']['matchLabels']['app.kubernetes.io/instance'] == 'synthetic-worker'
    assert monitor['endpoints'] == [{'port': 'http', 'path': '/metrics', 'interval': '15s'}]
    env = {v['name']: v for v in manifests['Deployment']['spec']['template']['spec']['containers'][0]['env']}
    assert env['BATCH_PIPELINE_WORKER_RELEASE']['value'] == 'synthetic-worker'
    assert env['POD_NAMESPACE']['valueFrom']['fieldRef']['fieldPath'] == 'metadata.namespace'
    assert render(*enabled_arguments(), '--set', 'replicaCount=0').returncode != 0


def test_worker_metrics_are_scraped_into_the_hpa_prometheus():
    """The adapter reads the in-cluster Prometheus, not GMP; without this job
    the omi_batch_pipeline_* external rules match zero series and the worker
    HPA cannot scale (#23891). Mirrors the diarizer-batch-metrics contract."""
    monitoring = CHART.parents[0] / 'monitoring'
    values = yaml.safe_load((monitoring / 'kube-prometheus-stack/prod_omi_monitoring_values.yaml').read_text())
    scrape = next(
        s
        for s in values['prometheus']['prometheusSpec']['additionalScrapeConfigs']
        if s['job_name'] == 'batch-pipeline-worker-metrics'
    )
    keeps = {r['source_labels'][0]: r['regex'] for r in scrape['relabel_configs'] if r.get('action') == 'keep'}
    assert keeps == {
        '__meta_kubernetes_pod_label_app_kubernetes_io_name': 'batch-pipeline-worker',
        '__meta_kubernetes_pod_container_port_name': 'http',
        '__meta_kubernetes_pod_phase': 'Running',
    }
    # The adapter joins freshness on (namespace, worker_release, pod): relabels
    # must preserve namespace+pod, never touch priority/worker_release.
    labels = {r['target_label']: r['source_labels'] for r in scrape['relabel_configs'] if 'target_label' in r}
    assert labels == {
        'namespace': ['__meta_kubernetes_namespace'],
        'pod': ['__meta_kubernetes_pod_name'],
        'service_name': ['__meta_kubernetes_pod_label_service_name'],
    }
    assert 'metric_relabel_configs' not in scrape
    # Freshness cutoff is 60s; 15s keeps two samples in window for the HPA.
    # The prod GMP PodMonitoring scrapes at 60s (SCA-3881); nothing reads it for HPA.
    assert scrape['scrape_interval'] == '15s'
    assert scrape['kubernetes_sd_configs'][0]['namespaces']['names'] == ['prod-omi-backend']
    inventory = yaml.safe_load((monitoring / 'expected-targets.prod.yaml').read_text())['scrape_jobs']
    entry = next(job for job in inventory if job['name'] == 'batch-pipeline-worker-metrics')
    assert entry['mechanism'] == 'additionalScrapeConfigs'
    assert entry['namespace'] == 'prod-omi-backend'
    assert entry['auth'] is None and entry['coverage_status'] == 'enforced'
    assert entry['coverage_alert'] == 'omi-scrape-batch-pipeline-worker-metrics'
    assert entry['coverage_modes'] == ['down', 'empty']


@pytest.mark.parametrize(
    'environment,stage,namespace,project,bucket,gsa,secret',
    [
        (
            'dev',
            'dev',
            'batch_pipeline_dev',
            'based-hardware',
            'based-hardware-dev-batch-pipeline-staging',
            'batch-pipeline-worker@based-hardware-dev.iam.gserviceaccount.com',
            'dev-omi-backend-secrets',
        ),
        (
            'prod',
            'prod',
            'batch_pipeline_prod',
            'based-hardware',
            'based-hardware-batch-pipeline-staging',
            'batch-pipeline-worker@based-hardware.iam.gserviceaccount.com',
            'prod-omi-backend-secrets',
        ),
    ],
)
def test_environment_values_render_worker_identity_and_gpu_pool(
    environment, stage, namespace, project, bucket, gsa, secret
):
    values = CHART / f'{environment}_omi_batch-pipeline-worker_values.yaml'
    result = render('-f', str(values), '--set-string', 'image.digest=sha256:' + 'b' * 64)
    assert result.returncode == 0, result.stderr
    manifests = {doc['kind']: doc for doc in yaml.safe_load_all(result.stdout) if doc}
    account = manifests['ServiceAccount']['metadata']
    assert account['name'] == 'batch-pipeline-worker'
    assert account['annotations']['iam.gke.io/gcp-service-account'] == gsa

    deployments = [doc for doc in yaml.safe_load_all(result.stdout) if doc and doc['kind'] == 'Deployment']
    deployment = next(doc for doc in deployments if doc['metadata']['name'] == 'synthetic-worker')
    assert deployment['spec']['progressDeadlineSeconds'] == 3000
    pod = deployment['spec']['template']['spec']
    if environment == 'prod':
        # Borrowing stays off in prod so Parakeet's freed L4s go back to GCE; the
        # T4 sibling ships at zero replicas next to the CPU record-seal worker.
        assert sorted(d['metadata']['name'] for d in deployments) == [
            'record-seal-worker',
            'synthetic-worker',
            'synthetic-worker-t4',
        ]
        assert deployment['spec']['replicas'] == 3  # Preserve the approved live floor for HPA.
        hpa = next(
            doc['spec']
            for doc in yaml.safe_load_all(result.stdout)
            if doc and doc['kind'] == 'HorizontalPodAutoscaler' and doc['metadata']['name'] == 'synthetic-worker'
        )
        assert hpa['minReplicas'] == 3 and hpa['maxReplicas'] == 12
        assert 'omi.ai/required-companion-deployment' not in deployment['metadata'].get('annotations', {})
    else:
        assert len(deployments) == 1 and deployment['spec']['replicas'] == 1
    assert pod['serviceAccountName'] == 'batch-pipeline-worker'
    assert pod['terminationGracePeriodSeconds'] == 480 and 'priorityClassName' not in pod
    expected_selector = {'service': 'batch-pipeline', 'env': stage}
    if environment in ('dev', 'prod'):  # prod pins OD-first (f05065); dev keeps its pool pin
        expected_selector['cloud.google.com/gke-nodepool'] = 'batch-pipeline-pool'
    assert pod['nodeSelector'] == expected_selector
    assert {(item['key'], item['operator'], item['value'], item['effect']) for item in pod['tolerations']} == {
        ('omi.ai/batch-pipeline', 'Equal', 'true', 'NoSchedule'),
        ('nvidia.com/gpu', 'Equal', 'present', 'NoSchedule'),
    }
    container = pod['containers'][0]
    project_env = {item['name']: item for item in container['env']}
    lever_manifest = json.loads((CHART.parents[1] / 'deploy/firestore_read_levers_manifest.json').read_text())
    integration_levers = lever_manifest['surfaces']['runtime/prod/cloud_run/services/backend-integration']['explicit']
    for candidate in deployments:
        for worker in candidate['spec']['template']['spec']['containers']:
            if worker['name'] != 'worker':
                continue
            worker_env = {item['name']: item.get('value') for item in worker['env']}
            # SCA-3503: neither retired batch flag belongs on a worker.
            assert 'BATCH_HELD_POLL_SKIP_ENABLED' not in worker_env
            assert 'BATCH_PROJECTION_FINISH_BACKOFF_ENABLED' not in worker_env
            assert 'BATCH_PIPELINE_UPLOAD_COALESCING_ENABLED' not in worker_env
            if environment == 'prod':
                assert 'BATCH_PROJECTION_OUTBOX' not in worker_env
                assert worker_env['RECORD_SEAL_REPAIR_FRESH_ENABLED'] == 'true'
                assert 'RECORD_FRESH_MERGE_ENABLED' not in worker_env
                assert 'BATCH_PIPELINE_MERGE_STALE_HEAD_UID_ALLOWLIST' not in worker_env
                assert 'BATCH_PIPELINE_PACKING_SAMPLE_RATE' not in worker_env
                assert worker_env['BATCH_PIPELINE_SHADOW_LANGUAGE_ONLY'] == 'false'
                assert worker_env['BUCKET_AUDIO_DERIVED'] == 'omi-audio-derived-uc1'
                assert json.loads(worker_env['FIRESTORE_READ_LEVERS']) == dict(
                    integration_levers,
                    usage_month_cache=0,
                    usage_month_total=0,
                    bpp_decision_cache=0,
                    privacy_checks_shadow=0,
                    bpp_owner_memo_enforce=0,
                )
            else:
                assert worker_env['FIRESTORE_READ_LEVERS'] == '{}'
    assert project_env['OMI_FIRESTORE_DATA_PLANE_PROJECT']['value'] == project
    assert project_env['OMI_ENV_STAGE']['value'] == stage
    assert project_env['BATCH_PIPELINE_NAMESPACE']['value'] == namespace
    assert project_env['BUCKET_BATCH_PIPELINE']['value'] == bucket
    defaults = yaml.safe_load((CHART / 'values.yaml').read_text())
    environment_values = yaml.safe_load(values.read_text())
    head_priority_enabled = environment_values.get('worker', {}).get(
        'headPriorityEnabled', defaults['worker']['headPriorityEnabled']
    )
    assert project_env['BATCH_PIPELINE_HEAD_PRIORITY_ENABLED']['value'] == str(head_priority_enabled).lower()
    batch_size = environment_values.get('worker', {}).get('batchSize', defaults['worker']['batchSize'])
    assert batch_size == 8
    assert project_env['BATCH_PIPELINE_MODEL_BATCH_SIZE']['value'] == str(batch_size)
    processes = environment_values.get('worker', {}).get('processes', defaults['worker']['processes'])
    assert project_env['BATCH_PIPELINE_WORKER_PROCESSES']['value'] == str(processes)
    # Two processes double the one-process host sizing, inside g2-standard-8.
    sized = ('12Gi', '14Gi', '4') if processes == 1 else ('24Gi', '26Gi', '6')
    assert (
        container['resources']['requests']['memory'],
        container['resources']['limits']['memory'],
        container['resources']['requests']['cpu'],
    ) == sized
    assert container['resources']['limits']['cpu'] == '8'
    assert container['resources']['requests']['nvidia.com/gpu'] == '1'
    assert container['resources']['limits']['nvidia.com/gpu'] == '1'
    for name in ('ENCRYPTION_SECRET', 'HUGGINGFACE_TOKEN'):
        assert project_env[name]['valueFrom']['secretKeyRef']['name'] == secret
    project_id = 'based-hardware-dev' if environment == 'dev' else 'based-hardware'
    assert container['image'] == f"gcr.io/{project_id}/batch-pipeline-worker@sha256:{'b' * 64}"
    assert ('HorizontalPodAutoscaler' in manifests) == (environment == 'prod')


def test_balanced_pools_have_distinct_ownership_and_shared_fresh_queue_scope():
    result = render(
        *enabled_arguments(),
        '--set',
        'autoscaling.enabled=true,autoscaling.balancedPools.enabled=true,autoscaling.minReplicas=2,autoscaling.maxReplicas=24,worker.stageProfilingEnabled=true',
    )
    assert result.returncode == 0, result.stderr
    docs = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
    deployments = {d['metadata']['name']: d for d in docs if d['kind'] == 'Deployment'}
    hpas = {d['metadata']['name']: d for d in docs if d['kind'] == 'HorizontalPodAutoscaler'}
    monitors = {d['metadata']['name']: d for d in docs if d['kind'] == 'PodMonitoring'}
    assert deployments.keys() == hpas.keys() == monitors.keys() == {'synthetic-worker', 'synthetic-worker-spot'}
    for name, pool in [
        ('synthetic-worker', 'batch-pipeline-pool'),
        ('synthetic-worker-spot', 'batch-pipeline-pool-spot'),
    ]:
        d, h, monitor = deployments[name], hpas[name]['spec'], monitors[name]['spec']
        pod = d['spec']['template']
        assert d['spec']['selector']['matchLabels'] == monitor['selector']['matchLabels']
        assert pod['metadata']['labels'] == {
            **d['spec']['selector']['matchLabels'],
            'service_name': 'batch-pipeline-worker',
            'omi_image_revision': 'a' * 40,
        }
        assert pod['metadata']['labels']['app.kubernetes.io/instance'] == name
        assert pod['spec']['nodeSelector']['cloud.google.com/gke-nodepool'] == pool
        # No hard spread: a zonal stockout must never hold a pool's scale-up Pending.
        assert {c['whenUnsatisfiable'] for c in pod['spec']['topologySpreadConstraints']} == {'ScheduleAnyway'}
        assert d['spec']['strategy'] == NO_SURGE_ROLL
        assert pod['spec']['terminationGracePeriodSeconds'] == 480
        env = {v['name']: v.get('value') for v in pod['spec']['containers'][0]['env']}
        assert env['BATCH_PIPELINE_WORKER_RELEASE'] == 'synthetic-worker'
        assert env['BATCH_PIPELINE_STAGE_PROFILING_ENABLED'] == 'true'
        assert env['BATCH_PIPELINE_PERCENT'] == '0'
        assert h['scaleTargetRef']['name'] == name
        assert h['minReplicas'] == 1 and h['maxReplicas'] == 12
        assert h['behavior']['scaleDown']['stabilizationWindowSeconds'] == 1800
        assert len(h['metrics']) == 2
        ready, chain = h['metrics']
        ready_labels = ready['external']['metric']['selector']['matchLabels']
        assert ready_labels == {'worker_release': 'synthetic-worker', 'namespace': 'synthetic'}
        assert ready['external']['metric']['name'] == 'omi_batch_pipeline_admissible_ready_units'
        chain_labels = chain['external']['metric']['selector']['matchLabels']
        # Stage timers export only the stage label, so the chain metric scopes
        # by namespace alone; requiring worker_release would match zero series.
        assert chain_labels == {'namespace': 'synthetic'}
        assert chain['external']['metric']['name'] == 'omi_batch_pipeline_gpu_chain_busy_seconds'
        # Both pool deployments export the same worker_release and one
        # namespace's chain metric covers the whole fleet, so both targets
        # double: each pool HPA buys half of either demand instead of buying
        # it twice.
        assert ready['external']['target'] == {'type': 'AverageValue', 'averageValue': '82'}
        assert chain['external']['target'] == {'type': 'AverageValue', 'averageValue': '1.12'}
    assert (
        deployments['synthetic-worker']['metadata']['annotations']['omi.ai/required-companion-deployment']
        == 'synthetic-worker-spot'
    )


@pytest.mark.parametrize(
    'setting',
    [
        'autoscaling.enabled=false',
        'autoscaling.minReplicas=1',
        'autoscaling.minReplicas=3',
        'autoscaling.maxReplicas=23',
        'autoscaling.maxReplicas=0',
        'autoscaling.balancedPools.spotNodePool=batch-pipeline-pool',
        'autoscaling.targetQueuedUnitsPerWorker=0',
        'autoscaling.targetChainBusyPerWorker=0',
        'autoscaling.targetChainBusyPerWorker=1.5',
    ],
)
def test_balanced_pools_refuse_unsafe_or_ambiguous_budgets(setting):
    result = render(
        *enabled_arguments(),
        '--set',
        'autoscaling.enabled=true,autoscaling.balancedPools.enabled=true',
        '--set',
        setting,
    )
    assert result.returncode != 0


@pytest.mark.parametrize('min_replicas', [3, 4])
def test_production_values_refuse_balanced_pools_even_with_replica_override(min_replicas):
    # Lead f05065 (10-28): production only uses one OD-pinned HPA. The explicit
    # production guard must also reject an even min override that would split
    # the OD floor below three when Spot is unavailable.
    result = render(
        '-f',
        str(CHART / 'prod_omi_batch-pipeline-worker_values.yaml'),
        '--set-string',
        'image.digest=sha256:' + 'b' * 64,
        '--set',
        f'autoscaling.enabled=true,autoscaling.balancedPools.enabled=true,autoscaling.minReplicas={min_replicas}',
    )
    assert result.returncode != 0
    assert 'production requires a single OD-pinned HPA' in result.stderr


def test_production_release_namespace_refuses_balanced_pools_with_dev_values():
    # The deploy workflow installs production releases into prod-omi-backend;
    # changing both chart values to dev must not bypass the release namespace guard.
    result = render(
        *enabled_arguments(),
        '--set',
        'autoscaling.enabled=true,autoscaling.balancedPools.enabled=true,autoscaling.minReplicas=4',
        namespace='prod-omi-backend',
    )
    assert result.returncode != 0
    assert 'production requires a single OD-pinned HPA' in result.stderr


def render_prod(*extra):
    return render(
        '-f',
        str(CHART / 'prod_omi_batch-pipeline-worker_values.yaml'),
        '--set-string',
        'image.digest=sha256:' + 'b' * 64,
        '--set',
        'borrowedNodePools.enabled=true',
        *extra,
    )


def test_chart_source_commit_only_adds_workload_and_pod_annotations():
    source = '1' * 40
    key = 'omi.ai/chart-source-commit'
    original = render_prod()
    stamped = render_prod('--set-string', f'chartSourceCommit={source}')
    assert original.returncode == stamped.returncode == 0, stamped.stderr
    docs = list(yaml.safe_load_all(stamped.stdout))
    names = set()
    for doc in docs:
        if not doc or doc['kind'] not in ('Deployment', 'CronJob'):
            continue
        names.add(doc['metadata']['name'])
        job = doc['spec'].get('jobTemplate', doc)
        for obj in (doc, job['spec']['template']):
            metadata = obj['metadata']
            assert metadata['annotations'].pop(key) == source
            if not metadata['annotations']:
                del metadata['annotations']
    assert {'synthetic-worker', 'synthetic-worker-t4', 'record-seal-worker', 'record-seal-repair'} <= names
    assert docs == list(yaml.safe_load_all(original.stdout))


def by_name(docs, kind):
    return {d['metadata']['name']: d for d in docs if d['kind'] == kind}


def test_production_projection_jobs_discover_regional_audio_without_assigning_writes():
    result = render_prod(
        '-f', str(CHART / 'prod_projection_jobs_values.yaml'), '--set', 'recordProjectionRebuild.sweepEnabled=true'
    )
    assert result.returncode == 0, result.stderr
    jobs = by_name(yaml.safe_load_all(result.stdout), 'CronJob')
    for mode in ('consume', 'census', 'sweep'):
        pod = jobs[f'record-projection-{mode}']['spec']['jobTemplate']['spec']['template']['spec']
        container = next(c for c in pod['containers'] if c['name'] == 'projection')
        env = {entry['name']: entry.get('value') for entry in container['env']}
        assert env['BUCKET_AUDIO_CANONICAL_REGIONAL'] == 'omi-audio-canonical-uc1'
        assert env['AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED'] == 'true'
        assert env['AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT'] == '0'
        assert env['AUDIO_CANONICAL_REGIONAL_WAL_PERCENT'] == '0'


def test_every_batch_container_names_the_private_archive_bucket():
    projection = ('-f', str(CHART / 'prod_projection_jobs_values.yaml'))
    dev = (
        '-f',
        str(CHART / 'dev_omi_batch-pipeline-worker_values.yaml'),
        '--set-string',
        'image.digest=sha256:' + 'b' * 64,
    )
    for result, expected in ((render_prod(*projection), 7), (render(*dev), 1)):
        assert result.returncode == 0, result.stderr
        checked = 0
        for doc in yaml.safe_load_all(result.stdout):
            if not doc or doc['kind'] not in ('Deployment', 'CronJob'):
                continue
            spec = doc['spec'] if doc['kind'] == 'Deployment' else doc['spec']['jobTemplate']['spec']
            for container in spec['template']['spec']['containers']:
                env = [(entry['name'], entry.get('value')) for entry in container['env']]
                if any(name == 'BUCKET_BATCH_PIPELINE' for name, _ in env):
                    assert env.count(('BUCKET_PRIVATE_CLOUD_SYNC', 'omi-private-cloud-sync')) == 1, doc['metadata']
                    checked += 1
        assert checked >= expected


def test_production_gmp_trims_stage_buckets_but_keeps_hpa_inputs():
    result = render_prod()
    assert result.returncode == 0, result.stderr
    monitors = by_name([d for d in yaml.safe_load_all(result.stdout) if d], 'PodMonitoring')
    for name in ('synthetic-worker', 'synthetic-worker-t4', 'synthetic-worker-borrow'):
        (endpoint,) = monitors[name]['spec']['endpoints']
        assert endpoint['interval'] == '60s'
        (rule,) = endpoint['metricRelabeling']
        assert rule['action'] == 'drop' and rule['sourceLabels'] == ['__name__']
        drops = re.compile(rule['regex']).fullmatch
        assert drops('omi_batch_pipeline_stage_seconds_bucket')
        for suffix in ('sum', 'count'):
            assert not drops('omi_batch_pipeline_stage_seconds_' + suffix)
        for suffix in ('bucket', 'sum', 'count'):
            assert drops('omi_batch_pipeline_inter_upload_gap_seconds_' + suffix)
            assert not drops('omi_batch_pipeline_upload_hold_age_seconds_' + suffix)
        assert not drops('omi_batch_pipeline_sampler_observed_at_seconds')
        assert not drops('omi_batch_pipeline_metrics_refreshed_at_seconds')


def test_production_hpa_reads_the_scheduled_floor_and_rolls_back_without_it():
    """SCA-5987: prod adds the adapter's time-of-day floor as a third HPA signal at
    target 1 (the value is the replica count); false is the HPA-only rollback."""
    metrics = {}
    for setting in ('true', 'false'):
        result = render_prod('--set', f'autoscaling.scheduledFloor={setting}')
        assert result.returncode == 0, result.stderr
        hpa = by_name([doc for doc in yaml.safe_load_all(result.stdout) if doc], 'HorizontalPodAutoscaler')
        metrics[setting] = hpa['synthetic-worker']['spec']['metrics']
    assert metrics['true'][:2] == metrics['false'] and len(metrics['false']) == 2
    floor = metrics['true'][2]['external']
    assert floor['metric']['name'] == 'omi_batch_pipeline_scheduled_floor_replicas'
    # Same release scope as the backlog signal, so the one fleet floor is read once.
    assert floor['metric']['selector'] == metrics['true'][0]['external']['metric']['selector']
    assert floor['target'] == {'type': 'AverageValue', 'averageValue': '1'}
    borrow = by_name([d for d in yaml.safe_load_all(render_prod().stdout) if d], 'HorizontalPodAutoscaler')
    assert len(borrow['synthetic-worker-borrow']['spec']['metrics']) == 2  # one fleet floor, read once
    assert (
        yaml.safe_load((CHART / 'prod_omi_batch-pipeline-worker_values.yaml').read_text())['autoscaling'][
            'scheduledFloor'
        ]
        is True
    )
    assert yaml.safe_load((CHART / 'values.yaml').read_text())['autoscaling']['scheduledFloor'] is False


def test_scheduled_floor_refuses_balanced_pools():
    result = render(
        *enabled_arguments(),
        '--set',
        'autoscaling.enabled=true,autoscaling.scheduledFloor=true,autoscaling.balancedPools.enabled=true,'
        'autoscaling.minReplicas=2,autoscaling.maxReplicas=24',
    )
    assert result.returncode != 0 and 'scheduledFloor' in result.stderr


def test_production_cutover_preserves_single_od_hpa_min3_max12():
    # Production uses one HPA on the on-demand pool, with a floor of 3 (one L4 per zone) and ceiling of 12.
    # The floor is config: replicaCount and minReplicas move together.
    # The stockout borrower (below) is extra and never part of this floor.
    values = yaml.safe_load((CHART / 'prod_omi_batch-pipeline-worker_values.yaml').read_text())
    assert values['replicaCount'] == values['autoscaling']['minReplicas'] == 3
    # The floor keeps one worker per zone (a/b/c) and alone carries the 7-day live /v2/embedding
    # peak (16.05 req/s, ro-prod 2026-12-19) inside the 6 req/s per-L4 Bench B proof (SCA-5987).
    assert values['autoscaling']['minReplicas'] >= len(('us-central1-a', 'us-central1-b', 'us-central1-c'))
    assert values['liveEmbedding']['enabled'] is True
    assert 16.05 / values['autoscaling']['minReplicas'] <= 6.0
    result = render_prod()
    assert result.returncode == 0, result.stderr
    docs = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
    hpas = by_name(docs, 'HorizontalPodAutoscaler')
    assert hpas['synthetic-worker']['spec']['minReplicas'] == 3
    assert hpas['synthetic-worker']['spec']['maxReplicas'] == 12
    assert not [name for name in hpas if name.endswith('-spot')]
    pod = by_name(docs, 'Deployment')['synthetic-worker']['spec']['template']['spec']
    assert pod['nodeSelector']['cloud.google.com/gke-nodepool'] == 'batch-pipeline-pool'
    assert pod['terminationGracePeriodSeconds'] == 480
    assert 'affinity' not in pod and 'priorityClassName' not in pod
    # The T4 stockout fallback ships at zero replicas with no HPA.
    assert by_name(docs, 'Deployment')['synthetic-worker-t4']['spec']['replicas'] == 0
    assert 'synthetic-worker-t4' not in hpas
    # Prod L4 workers run two pump processes; the T4 sibling stays at one.
    for name, processes in (('synthetic-worker', '2'), ('synthetic-worker-t4', '1')):
        container = by_name(docs, 'Deployment')[name]['spec']['template']['spec']['containers'][0]
        env = {v['name']: v.get('value') for v in container['env']}
        assert env['BATCH_PIPELINE_WORKER_PROCESSES'] == processes
        # Three pump lanes per process on L4; the slower T4 sibling keeps two.
        assert env['BATCH_PIPELINE_WORKER_PIPELINE_DEPTH'] == ('3' if processes == '2' else '2')


def worker_envs(result):
    """Env of every GPU pump deployment (primary, T4 fallback, borrower); the record-seal worker is another program."""
    docs = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
    envs = {}
    for name, doc in by_name(docs, 'Deployment').items():
        container = doc['spec']['template']['spec']['containers'][0]
        if container['name'] == 'worker':
            envs[name] = {v['name']: v.get('value') for v in container['env']}
    assert envs
    return envs


def test_production_workers_send_only_admission_to_the_integration_audience_it_serves():
    # SCA-5987 Track 1A: authorize-compute on backend-integration, whose admission audience is its own URL;
    # every other worker RPC stays on backend-sync.
    result = render_prod()
    assert result.returncode == 0, result.stderr
    overlay = yaml.safe_load((CHART.parents[1] / 'deploy/runtime_env/prod.overlay.yaml').read_text())['overlay']
    integration = overlay['cloud_run']['services']['backend-integration']['env']
    admission = 'https://backend-integration-hhibjajaja-uc.a.run.app'
    for name, env in worker_envs(result).items():
        assert env['BATCH_PIPELINE_ADMISSION_API_URL'] == admission, name
        assert env['BATCH_PIPELINE_API_URL'] == 'https://backend-sync-hhibjajaja-uc.a.run.app', name
    assert integration['BATCH_PIPELINE_ADMISSION_AUDIENCE']['value'] == admission
    unset = render_prod('--set-string', 'admissionApiUrl=')
    assert unset.returncode == 0, unset.stderr
    assert all(not env['BATCH_PIPELINE_ADMISSION_API_URL'] for env in worker_envs(unset).values())
    plain = render_prod('--set-string', 'admissionApiUrl=http://backend-integration.invalid')
    assert plain.returncode != 0 and 'admissionApiUrl must be an HTTPS service base' in plain.stderr


def test_dispatch_grant_window_reviewed_at_60_in_production_and_only_the_cas_writer_moves_it():
    # SCA-5987 PR C: David's recorded window is 60 s. A fresh render carries it; a live Deployment keeps
    # its own value (preserveLiveEnv), so only worker-env-primary moves it. Unset rechecks every submit.
    key = 'BATCH_PIPELINE_DISPATCH_GRANT_MAX_AGE_SECONDS'
    result = render_prod()
    assert result.returncode == 0, result.stderr
    assert {env[key] for env in worker_envs(result).values()} == {'60'}
    unset = render_prod('--set-string', 'dispatchGrantMaxAgeSeconds=')
    assert unset.returncode == 0, unset.stderr
    assert {env[key] for env in worker_envs(unset).values()} == {''}
    base = yaml.safe_load((CHART / 'values.yaml').read_text())
    assert base['dispatchGrantMaxAgeSeconds'] == ''
    prod = yaml.safe_load((CHART / 'prod_omi_batch-pipeline-worker_values.yaml').read_text())
    assert prod['dispatchGrantMaxAgeSeconds'] == '60'
    assert key in prod['worker']['preserveLiveEnv']
    template = (CHART / 'templates/deployment.yaml').read_text()
    assert '{{- if not (has "BATCH_PIPELINE_DISPATCH_GRANT_MAX_AGE_SECONDS" $preserveLiveEnv) }}' in template


def test_production_workers_read_the_flag_store_the_serving_roles_read():
    # commit_wake is decided per owner on the worker and on the serving backend: both must read one store.
    result = render_prod()
    assert result.returncode == 0, result.stderr
    overlay = yaml.safe_load((CHART.parents[1] / 'deploy/runtime_env/prod.overlay.yaml').read_text())['overlay']
    serving = overlay['cloud_run']['services']['backend-integration']['env']
    for name, env in worker_envs(result).items():
        assert env['OMI_FLAGS_FIRESTORE_PROJECT'] == serving['OMI_FLAGS_FIRESTORE_PROJECT']['value'], name
        assert env['OMI_FLAGS_FIRESTORE_DATABASE'] == serving['OMI_FLAGS_FIRESTORE_DATABASE']['value'], name


def test_worker_without_a_flag_store_renders_no_flag_store_binding():
    result = render(*enabled_arguments())
    assert result.returncode == 0, result.stderr
    for name, env in worker_envs(result).items():
        assert not [key for key in env if key.startswith('OMI_FLAGS_')], name


def firestore_database_by_workload(result):
    """FIRESTORE_DATABASE_ID of every container that binds the data plane: workers, record-seal Deployment and CronJobs."""
    docs = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
    found = {}
    for doc in docs:
        spec = doc.get('spec') or {}
        pod = (spec.get('jobTemplate') or {}).get('spec', spec).get('template', {}).get('spec', {})
        for container in pod.get('containers', []):
            env = {v['name']: v.get('value') for v in container.get('env', [])}
            if 'OMI_FIRESTORE_DATA_PLANE_PROJECT' in env:
                found[(doc['kind'], doc['metadata']['name'])] = env.get('FIRESTORE_DATABASE_ID')
    assert found
    return found


def test_production_workloads_are_on_the_regional_database():
    # SCA-6184 cutover: the committed prod values select omi-uc1 for every data-plane workload.
    result = render_prod()
    assert result.returncode == 0, result.stderr
    assert set(firestore_database_by_workload(result).values()) == {'omi-uc1'}


@pytest.mark.parametrize('replicas', [0, 1])
def test_prod_t4_uses_the_primary_firestore_binding_even_while_dormant(replicas):
    result = render_prod('--set', f't4Fallback.replicas={replicas}')
    assert result.returncode == 0, result.stderr
    deployments = by_name([doc for doc in yaml.safe_load_all(result.stdout) if doc], 'Deployment')
    assert deployments['synthetic-worker-t4']['spec']['replicas'] == replicas
    for name in ('synthetic-worker', 'synthetic-worker-t4'):
        [worker] = [c for c in deployments[name]['spec']['template']['spec']['containers'] if c['name'] == 'worker']
        for key, value in [('FIRESTORE_DATABASE_ID', 'omi-uc1'), ('OMI_CUSTOMER_DATA_PROJECT', 'based-hardware')]:
            assert [entry.get('value') for entry in worker['env'] if entry['name'] == key] == [value], name


@pytest.mark.parametrize('database', ['', '(default)', '  '])
def test_active_prod_t4_refuses_default_firestore(database):
    result = render_prod('--set', 't4Fallback.replicas=1', '--set-string', f'firestoreDatabaseId={database}')
    assert result.returncode != 0
    assert 'active production T4 requires a named firestoreDatabaseId' in result.stderr


def test_rollback_value_returns_every_workload_to_the_default_database():
    result = render_prod('--set-string', 'firestoreDatabaseId=')
    assert result.returncode == 0, result.stderr
    assert set(firestore_database_by_workload(result).values()) == {None}


def test_cutover_moves_every_data_plane_workload_to_the_regional_database():
    # One value moves the pump workers, the record-seal worker and both record-seal CronJobs together.
    result = render_prod('--set-string', 'firestoreDatabaseId=omi-uc1')
    assert result.returncode == 0, result.stderr
    found = firestore_database_by_workload(result)
    assert {kind for kind, _ in found} == {'Deployment', 'CronJob'}
    assert set(found.values()) == {'omi-uc1'}, found


PROD_BORROWED = ['parakeet-pool', 'parakeet-pool-b', 'parakeet-pool-v2']


def test_prod_borrower_runs_only_on_parakeet_nodes_and_yields_fast():
    # L4 stockout (l4capacity 2026-11-01): nodes Parakeet frees go to borrower
    # workers instead of back to GCE. Parakeet (no class, priority 0) preempts a
    # borrower, which must release the GPU in minutes, not the OD 480s drain.
    result = render_prod()
    assert result.returncode == 0, result.stderr
    docs = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
    [priority_class] = [d for d in docs if d['kind'] == 'PriorityClass']
    assert -10 <= priority_class['value'] < 0  # Below default pods; not autoscaler-expendable.
    assert priority_class['preemptionPolicy'] == 'Never' and priority_class['globalDefault'] is False

    borrow = by_name(docs, 'Deployment')['synthetic-worker-borrow']
    pod = borrow['spec']['template']['spec']
    assert borrow['spec']['strategy'] == PROD_ONE_AT_A_TIME_ROLL and borrow['spec']['replicas'] == 1
    assert pod['priorityClassName'] == priority_class['metadata']['name'] == 'synthetic-worker-borrower'
    assert pod['terminationGracePeriodSeconds'] == 120
    [term] = pod['affinity']['nodeAffinity']['requiredDuringSchedulingIgnoredDuringExecution']['nodeSelectorTerms']
    assert term['matchExpressions'] == [
        {'key': 'cloud.google.com/gke-nodepool', 'operator': 'In', 'values': PROD_BORROWED}
    ]
    assert pod['nodeSelector'] == {'env': 'prod'}
    # Parakeet nodes carry only the nvidia.com/gpu taint, which the worker already tolerates.
    assert ('nvidia.com/gpu', 'present') in {(t['key'], t['value']) for t in pod['tolerations']}
    env = {v['name']: v.get('value') for v in pod['containers'][0]['env']}
    assert env['BATCH_PIPELINE_WORKER_RELEASE'] == 'synthetic-worker'  # Same queue metric scope as OD.

    hpa = by_name(docs, 'HorizontalPodAutoscaler')['synthetic-worker-borrow']['spec']
    od_hpa = by_name(docs, 'HorizontalPodAutoscaler')['synthetic-worker']['spec']
    assert (hpa['minReplicas'], hpa['maxReplicas']) == (1, 3)
    # Same demand signals as OD; the scheduled floor stays on the OD HPA only.
    assert hpa['metrics'] == od_hpa['metrics'][:2]
    assert 'synthetic-worker-borrow' in by_name(docs, 'PodMonitoring')
    # Parakeet itself never gets a class, so it keeps priority 0 over borrowers.
    parakeet = yaml.safe_load((CHART.parent / 'parakeet' / 'prod_omi_parakeet_values.yaml').read_text())
    assert not parakeet.get('priorityClassName')


def test_prod_workers_prefer_zone_spread_but_never_wait_on_a_zonal_stockout():
    # SCA-5987: workers lean toward an even a/b/c spread, but a zonal L4 stockout
    # must never hold a scale-up or a roll replacement Pending, so the spread is soft.
    result = render_prod()
    assert result.returncode == 0, result.stderr
    workers = {
        name: d
        for name, d in by_name([doc for doc in yaml.safe_load_all(result.stdout) if doc], 'Deployment').items()
        if d['spec']['template']['spec']['containers'][0]['name'] == 'worker'
    }
    assert set(workers) == {'synthetic-worker', 'synthetic-worker-t4', 'synthetic-worker-borrow'}
    for name, deployment in workers.items():
        assert deployment['spec']['template']['spec']['topologySpreadConstraints'] == [
            {
                'maxSkew': 1,
                'topologyKey': 'topology.kubernetes.io/zone',
                'whenUnsatisfiable': 'ScheduleAnyway',
                'labelSelector': {
                    'matchLabels': {
                        'app.kubernetes.io/name': 'batch-pipeline-worker',
                        'app.kubernetes.io/instance': name,
                    }
                },
                'matchLabelKeys': ['pod-template-hash'],
            }
        ]
        assert deployment['spec']['selector']['matchLabels'] == {
            'app.kubernetes.io/name': 'batch-pipeline-worker',
            'app.kubernetes.io/instance': name,
        }


def test_borrowing_off_renders_exactly_the_od_worker():
    on = [doc for doc in yaml.safe_load_all(render_prod().stdout) if doc]
    result = render_prod('--set', 'borrowedNodePools.enabled=false')
    assert result.returncode == 0, result.stderr
    off = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
    assert not [d for d in off if d['kind'] == 'PriorityClass']
    assert set(by_name(off, 'Deployment')) == {'synthetic-worker', 'synthetic-worker-t4', 'record-seal-worker'}
    assert set(by_name(off, 'HorizontalPodAutoscaler')) == {'synthetic-worker', 'record-seal-worker'}
    assert by_name(off, 'Deployment')['synthetic-worker'] == by_name(on, 'Deployment')['synthetic-worker']


@pytest.mark.parametrize(
    'overrides,message',
    [
        (['borrowedNodePools.pools={batch-pipeline-pool-spot}'], 'other on-demand pools'),
        (['borrowedNodePools.pools={batch-pipeline-pool}'], 'other on-demand pools'),
        (['borrowedNodePools.pools=null'], 'non-empty pools list'),
        (['autoscaling.enabled=false'], 'needs autoscaling'),
        (['borrowedNodePools.terminationGracePeriodSeconds=1500'], 'must be in [1, 300]'),
        (['borrowedNodePools.maxReplicas=0'], 'maxReplicas must be >= 1'),
        (['borrowedNodePools.priority=0'], 'must be in [-10, 0)'),
        (['borrowedNodePools.priority=-11'], 'must be in [-10, 0)'),
    ],
)
def test_borrowing_rejects_unsafe_shapes(overrides, message):
    arguments = []
    for override in overrides:
        arguments += ['--set', override]
    result = render_prod(*arguments)
    assert result.returncode != 0 and message in result.stderr


# Run offline on hosts without GNU timeout. The subprocess timeout bounds the whole step.
ROLLOUT_TIMEOUT_STUB = 'timeout() { shift; "$@"; }\n'
ROLLOUT_STUBS = ROLLOUT_TIMEOUT_STUB + 'sleep() { SECONDS=$rollout_deadline; }\n'


@pytest.mark.parametrize(
    'service,budget', [('batch-pipeline-worker', 5400), ('diarizer-batch', 900), ('diarizer', 600)]
)
@pytest.mark.parametrize('ready', [True, False])
def test_rollout_wait_covers_worker_startup_and_still_fails_on_timeout(tmp_path, service, budget, ready):
    workflow = yaml.safe_load((CHART.parents[2] / '.github/workflows/gcp_diarizer.yml').read_text())
    step = next(step for step in workflow['jobs']['deploy']['steps'] if step.get('name') == 'Verify rollout')
    receipt = tmp_path / 'kubectl-arguments'
    kubectl = tmp_path / 'kubectl'
    kubectl.write_text(
        '#!/bin/sh\n'
        '[ "$4" = rollout ] || exit 0\n'
        'echo "$*" >> "$RECEIPT"\n'
        'if [ "$READY" = True ] && [ -f "$RECEIPT.polled" ]; then\n'
        '  echo "$6 successfully rolled out"\n'
        'else echo "Waiting for deployment"; fi\n'
    )
    kubectl.chmod(0o755)
    # Advance the shell clock after the first pending read, then either succeed or exhaust the budget.
    script = ROLLOUT_TIMEOUT_STUB + """
sleep() {
    echo "budget=$rollout_budget"
    touch "$RECEIPT.polled"
    if [[ "$READY" = True ]]; then SECONDS=$((SECONDS + $1)); else SECONDS=$rollout_deadline; fi
}
""" + step['run']
    reporter = tmp_path / 'python3'
    reporter.write_text('#!/bin/sh\nexit 0\n')
    reporter.chmod(0o755)
    result = subprocess.run(
        ['bash', '-e', '-c', script],
        env={
            **os.environ,
            'PATH': f'{tmp_path}:{os.environ["PATH"]}',
            'SERVICE': service,
            'DEPLOY_NAMESPACE': 'synthetic',
            'DEPLOY_ENV': 'dev',
            'TARGET_RELEASE': f'synthetic-{service}',
            'RECEIPT': str(receipt),
            'READY': str(ready),
        },
        timeout=10,
        capture_output=True,
        text=True,
    )
    assert result.returncode == (0 if ready else 1), result.stderr
    assert f'budget={budget}' in result.stdout.splitlines()
    if not ready:
        assert f'timed out waiting for deploy/synthetic-{service}' in result.stderr
    call = f'-n synthetic --request-timeout=30s rollout status deploy/synthetic-{service} --watch=false --timeout=30s'
    assert receipt.read_text().splitlines() == [call] * (2 if ready else 1)


@pytest.mark.parametrize('deployed_digest,expected_exit', [('a' * 64, 0), ('f' * 64, 1)])
def test_rollout_verify_requires_the_built_digest(tmp_path, deployed_digest, expected_exit):
    workflow = yaml.safe_load((CHART.parents[2] / '.github/workflows/gcp_diarizer.yml').read_text())
    deploy = workflow['jobs']['deploy']
    step = next(step for step in deploy['steps'] if step.get('name') == 'Verify rollout')
    # 2026-10-20: the job ran 47 min with no verdict; every layer must now be bounded.
    assert deploy['timeout-minutes'] >= step['timeout-minutes'] > 5400 / 60
    kubectl = tmp_path / 'kubectl'
    kubectl.write_text(
        '#!/bin/sh\ncase "$4" in rollout) echo "$6 successfully rolled out";; get) printf "gcr.io/p/w@sha256:%s" "$DEPLOYED";; esac\n'
    )
    kubectl.chmod(0o755)
    reporter = tmp_path / 'python3'
    reporter.write_text('#!/bin/sh\nexit 0\n')
    reporter.chmod(0o755)
    result = subprocess.run(
        ['bash', '-e', '-c', ROLLOUT_STUBS + step['run']],
        env={
            **os.environ,
            'PATH': f'{tmp_path}:{os.environ["PATH"]}',
            'SERVICE': 'batch-pipeline-worker',
            'DEPLOY_NAMESPACE': 'synthetic',
            'DEPLOY_ENV': 'dev',
            'TARGET_RELEASE': 'synthetic-batch-pipeline-worker',
            'EXPECTED_DIGEST': 'sha256:' + 'a' * 64,
            'DEPLOYED': deployed_digest,
        },
        timeout=10,
        capture_output=True,
        text=True,
    )
    assert result.returncode == expected_exit, result.stdout + result.stderr
    if expected_exit:
        assert 'not the expected digest' in result.stdout


def test_production_worker_refuses_missing_or_mismatched_policy_binding():
    values = CHART / 'prod_omi_batch-pipeline-worker_values.yaml'
    args = ['-f', str(values), '--set-string', 'image.digest=sha256:' + 'c' * 64]
    for override in ['worker.apiUrl=', 'worker.apiUrl=http://insecure.invalid', 'worker.audience=wrong']:
        result = render(*args, '--set-string', override)
        assert result.returncode != 0 and 'matching OIDC audience' in result.stderr


def test_production_worker_policy_binding_matches_accepted_identity():
    values = CHART / 'prod_omi_batch-pipeline-worker_values.yaml'
    config = yaml.safe_load(values.read_text())
    assert config['image']['digest'] == ''  # Workflow supplies the built prod digest.
    result = render('-f', str(values), '--set-string', 'image.digest=sha256:' + 'c' * 64)
    assert result.returncode == 0, result.stderr
    # The OD worker: the stockout borrower is a second `-borrow` Deployment/HPA
    # and the T4 fallback a zero-replica `-t4` Deployment.
    docs = {
        doc['kind']: doc
        for doc in yaml.safe_load_all(result.stdout)
        if doc
        and not doc['metadata']['name'].endswith(('-borrow', '-t4'))
        and doc['metadata']['name'] != 'record-seal-worker'
    }
    env = {e['name']: e.get('value') for e in docs['Deployment']['spec']['template']['spec']['containers'][0]['env']}
    assert env['BATCH_PIPELINE_WORKER_ENABLED'] == 'true'
    assert env['BATCH_PIPELINE_ENABLED'] == 'false'
    assert env['BATCH_PIPELINE_API_URL'] == config['worker']['apiUrl'] == config['worker']['audience']
    assert env['BATCH_PIPELINE_WORKER_AUDIENCE'] == config['worker']['audience']
    assert docs['Deployment']['spec']['replicas'] == 3  # Keep the HPA floor through Helm upgrades.
    hpa = docs['HorizontalPodAutoscaler']['spec']
    assert hpa['minReplicas'] == 3 and hpa['maxReplicas'] == 12


@pytest.mark.parametrize('enabled', [False, True])
def test_empty_asr_disposition_is_explicitly_dark_and_operator_enabled(enabled):
    result = render(*enabled_arguments(), '--set', f'worker.emptyAsrDispositionEnabled={str(enabled).lower()}')
    assert result.returncode == 0, result.stderr
    deployment = next(doc for doc in yaml.safe_load_all(result.stdout) if doc and doc['kind'] == 'Deployment')
    env = {row['name']: row.get('value') for row in deployment['spec']['template']['spec']['containers'][0]['env']}
    assert env['BATCH_PIPELINE_EMPTY_ASR_DISPOSITION_ENABLED'] == str(enabled).lower()


@pytest.mark.parametrize('enabled', [False, True])
def test_worker_silence_disposition_flag_renders_explicitly(enabled):
    result = render(*enabled_arguments(), '--set', f'worker.workerSilenceDispositionEnabled={str(enabled).lower()}')
    assert result.returncode == 0, result.stderr
    deployment = next(doc for doc in yaml.safe_load_all(result.stdout) if doc and doc['kind'] == 'Deployment')
    env = {v['name']: v.get('value') for v in deployment['spec']['template']['spec']['containers'][0]['env']}
    assert env['BATCH_PIPELINE_WORKER_SILENCE_DISPOSITION_ENABLED'] == str(enabled).lower()


@pytest.mark.parametrize('arguments,expected', [((), 'true'), (('--set', 'worker.splitLoggingEnabled=false'), 'false')])
def test_worker_split_logging_kill_switch_renders(arguments, expected):
    result = render(*enabled_arguments(), *arguments)
    assert result.returncode == 0, result.stderr
    deployment = next(doc for doc in yaml.safe_load_all(result.stdout) if doc and doc['kind'] == 'Deployment')
    env = {v['name']: v.get('value') for v in deployment['spec']['template']['spec']['containers'][0]['env']}
    assert env['BATCH_WORKER_SPLIT_LOGGING_ENABLED'] == expected


def test_worker_validation_disposition_kill_switch_renders_false():
    result = render(*enabled_arguments(), '--set', 'worker.workerValidationDispositionEnabled=false')
    assert result.returncode == 0, result.stderr
    deployment = next(doc for doc in yaml.safe_load_all(result.stdout) if doc and doc['kind'] == 'Deployment')
    env = {v['name']: v.get('value') for v in deployment['spec']['template']['spec']['containers'][0]['env']}
    assert env['BATCH_PIPELINE_WORKER_VALIDATION_DISPOSITION_ENABLED'] == 'false'


@pytest.mark.parametrize(
    'arguments,expected', [((), 'true'), (('--set', 'worker.sharedEmbeddingTrunkEnabled=false'), 'false')]
)
def test_shared_embedding_trunk_ships_on_with_helm_kill_switch(arguments, expected):
    result = render(*enabled_arguments(), *arguments)
    assert result.returncode == 0, result.stderr
    deployment = next(doc for doc in yaml.safe_load_all(result.stdout) if doc and doc['kind'] == 'Deployment')
    env = {v['name']: v.get('value') for v in deployment['spec']['template']['spec']['containers'][0]['env']}
    assert env['BATCH_PIPELINE_SHARED_EMBEDDING_TRUNK_ENABLED'] == expected


@pytest.mark.parametrize(
    'value,env_name',
    [
        ('vadSegmentationReuseEnabled', 'BATCH_PIPELINE_VAD_SEGMENTATION_REUSE_ENABLED'),
        ('prepareFlightEnabled', 'BATCH_PIPELINE_PREPARE_FLIGHT_ENABLED'),
        ('asrCudaGraphsEnabled', 'BATCH_PIPELINE_ASR_CUDA_GRAPHS_ENABLED'),
        ('kernelFastpathEnabled', 'BATCH_PIPELINE_KERNEL_FASTPATH_ENABLED'),
    ],
)
@pytest.mark.parametrize('kill', [False, True])
def test_gpu_efficiency_levers_ship_on_with_helm_kill_switches(value, env_name, kill):
    arguments = ('--set', f'worker.{value}=false') if kill else ()
    result = render(*enabled_arguments(), *arguments)
    assert result.returncode == 0, result.stderr
    deployment = next(doc for doc in yaml.safe_load_all(result.stdout) if doc and doc['kind'] == 'Deployment')
    env = {v['name']: v.get('value') for v in deployment['spec']['template']['spec']['containers'][0]['env']}
    assert env[env_name] == ('false' if kill else 'true')


@pytest.mark.parametrize('arguments,expected', [((), ''), (('--set', 'parakeetPhraseBoostingEnabled=true'), 'true')])
def test_phrase_boosting_ships_unset_and_arms_only_from_the_top_level_value(arguments, expected):
    # SCA-9157: unset is off; worker-env-primary moves the top-level value on the primary only.
    result = render(*enabled_arguments(), *arguments)
    assert result.returncode == 0, result.stderr
    deployment = next(doc for doc in yaml.safe_load_all(result.stdout) if doc and doc['kind'] == 'Deployment')
    env = {v['name']: v.get('value') for v in deployment['spec']['template']['spec']['containers'][0]['env']}
    assert env['BATCH_PIPELINE_PARAKEET_PHRASE_BOOSTING_ENABLED'] == expected


@pytest.mark.parametrize(
    'arguments,expected', [((), 'true'), (('--set', 'worker.dispatchOverlapEnabled=false'), 'false')]
)
def test_dispatch_overlap_ships_on_with_helm_kill_switch(arguments, expected):
    result = render(*enabled_arguments(), *arguments)
    assert result.returncode == 0, result.stderr
    deployment = next(doc for doc in yaml.safe_load_all(result.stdout) if doc and doc['kind'] == 'Deployment')
    env = {v['name']: v.get('value') for v in deployment['spec']['template']['spec']['containers'][0]['env']}
    assert env['BATCH_PIPELINE_DISPATCH_OVERLAP_ENABLED'] == expected


@pytest.mark.parametrize(
    'arguments,expected', [((), 'true'), (('--set', 'worker.dispatchOverlapEnabled=false'), 'false')]
)
def test_production_dispatch_overlap_and_rollback(arguments, expected):
    result = render_prod(*arguments)
    assert result.returncode == 0, result.stderr
    primary = by_name([doc for doc in yaml.safe_load_all(result.stdout) if doc], 'Deployment')['synthetic-worker']
    env = {v['name']: v.get('value') for v in primary['spec']['template']['spec']['containers'][0]['env']}
    assert env['BATCH_PIPELINE_DISPATCH_OVERLAP_ENABLED'] == expected


@pytest.mark.parametrize('arguments,expected', [((), 'true'), (('--set', 'worker.shardSpreadEnabled=false'), 'false')])
def test_shard_spread_ships_on_with_helm_kill_switch(arguments, expected):
    result = render(*enabled_arguments(), *arguments)
    assert result.returncode == 0, result.stderr
    deployment = next(doc for doc in yaml.safe_load_all(result.stdout) if doc and doc['kind'] == 'Deployment')
    env = {v['name']: v.get('value') for v in deployment['spec']['template']['spec']['containers'][0]['env']}
    assert env['BATCH_SHARD_SPREAD_ENABLED'] == expected


@pytest.mark.parametrize(
    'arguments,expected', [((), 'true'), (('--set', 'worker.pullMultiLeaseEnabled=false'), 'false')]
)
def test_pull_multi_lease_ships_on_with_helm_kill_switch(arguments, expected):
    result = render(*enabled_arguments(), *arguments)
    assert result.returncode == 0, result.stderr
    deployment = next(doc for doc in yaml.safe_load_all(result.stdout) if doc and doc['kind'] == 'Deployment')
    env = {v['name']: v.get('value') for v in deployment['spec']['template']['spec']['containers'][0]['env']}
    assert env['BATCH_PULL_MULTI_LEASE_ENABLED'] == expected


@pytest.mark.parametrize(
    'arguments,expected', [((), 'true'), (('--set', 'worker.pullBusyBorrowEnabled=false'), 'false')]
)
def test_pull_busy_borrow_ships_on_with_helm_kill_switch(arguments, expected):
    result = render(*enabled_arguments(), *arguments)
    assert result.returncode == 0, result.stderr
    deployment = next(doc for doc in yaml.safe_load_all(result.stdout) if doc and doc['kind'] == 'Deployment')
    env = {v['name']: v.get('value') for v in deployment['spec']['template']['spec']['containers'][0]['env']}
    assert env['BATCH_PULL_BUSY_BORROW_ENABLED'] == expected


@pytest.mark.parametrize('arguments,expected', [((), '2'), (('--set', 'worker.pipelineDepth=1'), '1')])
def test_worker_pipeline_depth_ships_on_with_serial_kill_switch(arguments, expected):
    result = render(*enabled_arguments(), *arguments)
    assert result.returncode == 0, result.stderr
    deployment = next(doc for doc in yaml.safe_load_all(result.stdout) if doc and doc['kind'] == 'Deployment')
    env = {v['name']: v.get('value') for v in deployment['spec']['template']['spec']['containers'][0]['env']}
    assert env['BATCH_PIPELINE_WORKER_PIPELINE_DEPTH'] == expected


@pytest.mark.parametrize(
    'arguments,expected,memory',
    [
        ((), '1', ('12Gi', '14Gi')),
        (('--set', 'worker.processes=2'), '2', ('24Gi', '26Gi')),
        (('--set', 'worker.processes=3', '--set-string', 'worker.mpsClientMemoryLimit=7G'), '3', ('24Gi', '26Gi')),
    ],
)
def test_worker_processes_size_the_pod(arguments, expected, memory):
    result = render(*enabled_arguments(), *arguments)
    assert result.returncode == 0, result.stderr
    deployment = next(doc for doc in yaml.safe_load_all(result.stdout) if doc and doc['kind'] == 'Deployment')
    container = deployment['spec']['template']['spec']['containers'][0]
    env = {v['name']: v.get('value') for v in container['env']}
    assert env['BATCH_PIPELINE_WORKER_PROCESSES'] == expected
    assert (container['resources']['requests']['memory'], container['resources']['limits']['memory']) == memory
    assert container['resources']['limits']['nvidia.com/gpu'] == '1'  # Processes share one GPU.
    assert container['ports'] == [{'name': 'http', 'containerPort': 8080}]  # Children stay on loopback.


@pytest.mark.parametrize('count,message', [(0, 'must be in'), (4, 'must be in')])
def test_worker_processes_refuse_unsized_counts(count, message):
    result = render(*enabled_arguments(), '--set', f'worker.processes={count}')
    assert result.returncode != 0 and message in result.stderr


def test_gpu_skip_switches_render_overrides():
    result = render(
        *enabled_arguments(),
        '--set',
        'worker.diarizeSpeechOnlyEnabled=false',
        '--set',
        'worker.shortSpeechSingleEnabled=true',
    )
    assert result.returncode == 0, result.stderr
    deployment = next(doc for doc in yaml.safe_load_all(result.stdout) if doc and doc['kind'] == 'Deployment')
    env = {v['name']: v.get('value') for v in deployment['spec']['template']['spec']['containers'][0]['env']}
    assert env['BATCH_PIPELINE_DIARIZE_SPEECH_ONLY_ENABLED'] == 'false'
    assert 'BATCH_PIPELINE_SHORT_SPEECH_SINGLE_ENABLED' not in env


@pytest.mark.parametrize('environment', ['dev', 'prod'])
def test_worker_dispatch_rollout_defaults_are_dark_and_live_only(environment):
    values = CHART / f'{environment}_omi_batch-pipeline-worker_values.yaml'
    result = render('-f', str(values), '--set-string', 'image.digest=sha256:' + 'd' * 64)
    assert result.returncode == 0, result.stderr
    deployment = next(doc for doc in yaml.safe_load_all(result.stdout) if doc and doc['kind'] == 'Deployment')
    env = {row['name']: row.get('value') for row in deployment['spec']['template']['spec']['containers'][0]['env']}
    assert env['STT_CAP_DISPATCH_ENFORCEMENT'] == 'false'
    assert 'LADDER_V1_BUDGET_ENFORCEMENT_ENABLED' not in env
    if environment == 'prod':
        assert 'STT_CAP_DISPATCH_COHORT' not in env
    else:
        assert env['STT_CAP_DISPATCH_COHORT'] == ''
    assert env['STT_CAP_DISPATCH_LANES'] == 'live'


def test_worker_dispatch_scope_can_be_bound_without_changing_other_admission():
    result = render(
        *enabled_arguments(),
        '--set',
        'worker.capDispatchEnforcement=true',
        '--set-string',
        'worker.capDispatchCohort=uid:synthetic',
        '--set-string',
        'worker.capDispatchLanes=batch',
        '--set',
        'worker.ladderBudgetEnforcement=true',
    )
    assert result.returncode == 0, result.stderr
    deployment = next(doc for doc in yaml.safe_load_all(result.stdout) if doc and doc['kind'] == 'Deployment')
    env = {row['name']: row.get('value') for row in deployment['spec']['template']['spec']['containers'][0]['env']}
    assert env['STT_CAP_DISPATCH_ENFORCEMENT'] == 'true'
    assert 'LADDER_V1_BUDGET_ENFORCEMENT_ENABLED' not in env
    assert env['STT_CAP_DISPATCH_COHORT'] == 'uid:synthetic'
    assert env['STT_CAP_DISPATCH_LANES'] == 'batch'
    assert env['BATCH_PIPELINE_ENABLED'] == 'false'


def test_fresh_production_render_arms_phrase_boosting_only_on_primary():
    result = render_prod()
    assert result.returncode == 0, result.stderr
    key = 'BATCH_PIPELINE_PARAKEET_PHRASE_BOOSTING_ENABLED'
    assert {name: env[key] for name, env in worker_envs(result).items()} == {
        'synthetic-worker': 'true',
        'synthetic-worker-t4': '',
        'synthetic-worker-borrow': '',
    }


def test_t4_fallback_is_a_zero_replica_t4_sibling_without_hpa():
    result = render(
        *enabled_arguments(),
        '--set',
        'autoscaling.enabled=true,autoscaling.minReplicas=4,autoscaling.maxReplicas=16,t4Fallback.enabled=true',
    )
    assert result.returncode == 0, result.stderr
    docs = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
    deployments = {d['metadata']['name']: d for d in docs if d['kind'] == 'Deployment'}
    hpas = {d['metadata']['name'] for d in docs if d['kind'] == 'HorizontalPodAutoscaler'}
    monitors = {d['metadata']['name'] for d in docs if d['kind'] == 'PodMonitoring'}
    assert set(deployments) == monitors == {'synthetic-worker', 'synthetic-worker-t4'}
    assert hpas == {'synthetic-worker'}
    primary, t4 = deployments['synthetic-worker'], deployments['synthetic-worker-t4']
    assert t4['spec']['replicas'] == 0
    pod = t4['spec']['template']
    assert pod['metadata']['labels']['app.kubernetes.io/instance'] == 'synthetic-worker-t4'
    assert pod['metadata']['labels'] == {
        **t4['spec']['selector']['matchLabels'],
        'service_name': 'batch-pipeline-worker',
        'omi_image_revision': 'a' * 40,
    }
    assert pod['spec']['nodeSelector'] == {
        **primary['spec']['template']['spec']['nodeSelector'],
        'cloud.google.com/gke-nodepool': 'batch-pipeline-t4-pool',
    }
    assert pod['spec']['tolerations'] == primary['spec']['template']['spec']['tolerations']
    assert pod['spec']['containers'][0]['image'] == primary['spec']['template']['spec']['containers'][0]['image']
    assert t4['spec']['strategy'] == NO_SURGE_ROLL


@pytest.mark.parametrize(
    't4_setting,t4_expected,t4_memory', [((), '1', '14Gi'), (('--set', 't4Fallback.processes=2'), '2', '26Gi')]
)
def test_t4_fallback_keeps_its_own_process_count(t4_setting, t4_expected, t4_memory):
    # Two model chains are qualified on a 24 GB L4, not a 16 GB T4: the
    # sibling takes t4Fallback.processes, never worker.processes.
    result = render(*enabled_arguments(), '--set', 'worker.processes=2,t4Fallback.enabled=true', *t4_setting)
    assert result.returncode == 0, result.stderr
    deployments = by_name([doc for doc in yaml.safe_load_all(result.stdout) if doc], 'Deployment')

    def shape(name):
        container = deployments[name]['spec']['template']['spec']['containers'][0]
        env = {v['name']: v.get('value') for v in container['env']}
        return env['BATCH_PIPELINE_WORKER_PROCESSES'], container['resources']['limits']['memory']

    assert shape('synthetic-worker') == ('2', '26Gi')
    assert shape('synthetic-worker-t4') == (t4_expected, t4_memory)


def test_t4_fallback_refuses_an_out_of_range_process_count():
    result = render(*enabled_arguments(), '--set', 't4Fallback.enabled=true,t4Fallback.processes=0')
    assert result.returncode != 0 and 'must be in' in result.stderr


@pytest.mark.parametrize('setting', ['t4Fallback.nodePool=batch-pipeline-pool', 't4Fallback.replicas=-1'])
def test_t4_fallback_refuses_the_primary_pool_or_negative_replicas(setting):
    result = render(*enabled_arguments(), '--set', 't4Fallback.enabled=true', '--set', setting)
    assert result.returncode != 0


@pytest.mark.parametrize('pool,accepted', [('primary-od', False), ('primary-spot', False), ('fallback-t4', True)])
def test_t4_fallback_is_distinct_from_every_resolved_balanced_pool(pool, accepted):
    result = render(
        *enabled_arguments(),
        '--set',
        'autoscaling.enabled=true,autoscaling.balancedPools.enabled=true,'
        'autoscaling.minReplicas=4,autoscaling.maxReplicas=16,'
        'autoscaling.balancedPools.onDemandNodePool=primary-od,'
        'autoscaling.balancedPools.spotNodePool=primary-spot,'
        f't4Fallback.enabled=true,t4Fallback.nodePool={pool}',
    )
    if accepted:
        assert result.returncode == 0, result.stderr
        docs = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
        pod = by_name(docs, 'Deployment')['synthetic-worker-t4']['spec']['template']['spec']
        assert pod['nodeSelector']['cloud.google.com/gke-nodepool'] == pool
    else:
        assert result.returncode != 0
        assert 'must differ from all primary pools' in result.stderr


def test_t4_fallback_is_off_outside_production_values():
    result = render(*enabled_arguments())
    assert result.returncode == 0, result.stderr
    names = [d['metadata']['name'] for d in yaml.safe_load_all(result.stdout) if d and d['kind'] == 'Deployment']
    assert names == ['synthetic-worker']


def test_t4_kill_switch_removes_only_the_sibling():
    on = [doc for doc in yaml.safe_load_all(render_prod().stdout) if doc]
    result = render_prod('--set', 't4Fallback.enabled=false')
    assert result.returncode == 0, result.stderr
    off = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
    for kind in ('Deployment', 'PodMonitoring'):
        assert 'synthetic-worker-t4' not in by_name(off, kind)
        assert by_name(off, kind) == {
            name: doc for name, doc in by_name(on, kind).items() if name != 'synthetic-worker-t4'
        }
    assert by_name(on, 'HorizontalPodAutoscaler') == by_name(off, 'HorizontalPodAutoscaler')


@pytest.mark.parametrize(
    'fallback_replicas,expected', [('', []), ('0', []), ('2', ['synthetic-batch-pipeline-worker-t4'])]
)
@pytest.mark.parametrize('failure', ['', 'lookup', 'rollout', 'digest', 'budget'])
def test_rollout_verify_waits_for_a_serving_t4_fallback(tmp_path, fallback_replicas, expected, failure):
    workflow = yaml.safe_load((CHART.parents[2] / '.github/workflows/gcp_diarizer.yml').read_text())
    step = next(step for step in workflow['jobs']['deploy']['steps'] if step.get('name') == 'Verify rollout')
    log = tmp_path / 'rollouts'
    reported = tmp_path / 'reported'
    kubectl = tmp_path / 'kubectl'
    kubectl.write_text(
        '#!/bin/sh\n'
        'case "$4 $5" in\n'
        '  "rollout status") echo "${6#deploy/}" >> "$LOG";\n'
        '    case "$6" in *-t4)\n'
        '      [ "$FAILURE" = rollout ] && exit 1\n'
        '      if [ "$FAILURE" = budget ]; then echo "Waiting for deployment"; exit 0; fi;; esac\n'
        '    echo "$6 successfully rolled out";;\n'
        '  get*) case "$*" in\n'
        '    *spec.replicas*) [ "$FAILURE" = lookup ] && exit 1; printf "%s" "$FALLBACK";;\n'
        '    *-t4*) [ "$FAILURE" = digest ] && printf "wrong-image" || printf "img@sha256:%s" "$DIGEST";;\n'
        '    *) printf "img@sha256:%s" "$DIGEST";; esac;;\n'
        'esac\n'
        'exit 0\n'
    )
    kubectl.chmod(0o755)
    (tmp_path / 'python3').write_text('#!/bin/sh\ntouch "$REPORTED"\n')
    (tmp_path / 'python3').chmod(0o755)
    script = ROLLOUT_STUBS + step['run']
    result = subprocess.run(
        ['bash', '-e', '-c', script],
        env={
            **os.environ,
            'PATH': f'{tmp_path}:{os.environ["PATH"]}',
            'SERVICE': 'batch-pipeline-worker',
            'DEPLOY_NAMESPACE': 'synthetic',
            'DEPLOY_ENV': 'dev',
            'TARGET_RELEASE': 'synthetic-batch-pipeline-worker',
            'EXPECTED_DIGEST': 'sha256:' + 'a' * 64,
            'DIGEST': 'a' * 64,
            'FALLBACK': fallback_replicas,
            'LOG': str(log),
            'FAILURE': failure,
            'REPORTED': str(reported),
        },
        timeout=10,
        capture_output=True,
        text=True,
    )
    should_fail = failure == 'lookup' or (fallback_replicas == '2' and bool(failure))
    assert result.returncode == int(should_fail), result.stdout + result.stderr
    assert reported.exists() == (not should_fail or failure in ('rollout', 'budget'))
    if fallback_replicas == '2' and failure == 'budget':
        assert 'timed out waiting for deploy/synthetic-batch-pipeline-worker-t4' in result.stderr
    if failure == 'lookup':
        expected = []
    assert log.read_text().splitlines() == ['synthetic-batch-pipeline-worker', *expected]


@pytest.mark.parametrize('rollback', [False, True])
def test_control_loop_defaults_and_value_only_rollback_render(tmp_path, rollback):
    # JSON is a string: Helm cannot deep-merge the enabled key into an empty map.
    overrides = tmp_path / 'rollback.yaml'
    overrides.write_text(
        "worker:\n  controlCandidateFanout: 64\n  admissionParallelCalls: false\n  idlePollMaxSeconds: 2\n  firestoreReadLevers: '{}'\n"
    )
    arguments = ['-f', str(overrides)] if rollback else []
    result = render(*enabled_arguments(), *arguments)
    assert result.returncode == 0, result.stderr
    deployment = next(doc for doc in yaml.safe_load_all(result.stdout) if doc and doc.get('kind') == 'Deployment')
    env = {
        entry['name']: entry.get('value') for entry in deployment['spec']['template']['spec']['containers'][0]['env']
    }
    expected = ('64', 'false', '2', '{}') if rollback else ('16', 'true', '10', '{}')
    assert (
        tuple(
            env[key]
            for key in (
                'BATCH_CONTROL_CANDIDATE_FANOUT',
                'BATCH_ADMISSION_PARALLEL_CALLS',
                'BATCH_PIPELINE_IDLE_POLL_MAX_SECONDS',
                'FIRESTORE_READ_LEVERS',
            )
        )
        == expected
    )


@pytest.mark.parametrize('enabled', ['true', 'false'])
def test_held_dead_letter_kill_switch_renders_literal_worker_setting(enabled):
    result = render(*enabled_arguments(), '--set', f'worker.heldDeadLetterEnabled={enabled}')
    assert result.returncode == 0, result.stderr
    deployments = [v for v in yaml.safe_load_all(result.stdout) if v and v.get('kind') == 'Deployment']
    assert deployments
    for deployment in deployments:
        env = deployment['spec']['template']['spec']['containers'][0]['env']
        assert next(v['value'] for v in env if v['name'] == 'BATCH_HELD_DEAD_LETTER_ENABLED') == enabled


@pytest.mark.parametrize('environment', ['default', 'dev'])
def test_worker_default_inheritance_is_reviewed_and_unresolved(environment):
    manifest = json.loads((CHART.parents[1] / 'deploy/firestore_read_levers_manifest.json').read_text())
    surface = manifest['surfaces'][f'chart/{environment}/batch-pipeline-worker']
    assert surface['explicit'] == {}
    assert surface['inheritance']['reason'] == 'intentionally inherits code defaults'
    assert surface['inheritance']['status'] == 'UNRESOLVED'
    assert surface['effective']['batch_timeliness_leader'] == 100


def test_prod_worker_levers_match_backend_integration_with_worker_overrides():
    manifest = json.loads((CHART.parents[1] / 'deploy/firestore_read_levers_manifest.json').read_text())
    worker = manifest['surfaces']['chart/prod/batch-pipeline-worker']
    integration = manifest['surfaces']['runtime/prod/cloud_run/services/backend-integration']
    assert worker['explicit'] == dict(
        integration['explicit'],
        usage_month_cache=0,
        usage_month_total=0,
        bpp_decision_cache=0,
        privacy_checks_shadow=0,
        bpp_owner_memo_enforce=0,
    )
    assert worker['effective'] == dict(
        integration['effective'],
        usage_month_cache=0,
        usage_month_total=0,
        bpp_decision_cache=0,
        privacy_checks_shadow=0,
        bpp_owner_memo_enforce=0,
    )
    assert 'inheritance' not in worker


def test_worker_rolls_never_surge_and_reject_unbounded_unavailability():
    """SCA-3274: maxSurge is fixed at 0 (never a surge GPU); maxUnavailable is a bounded pod count or
    percentage. Production rolls one pod at a time; the chart default stays two 50% waves."""
    result = render_prod()
    assert result.returncode == 0, result.stderr
    docs = [doc for doc in yaml.safe_load_all(result.stdout) if doc]
    workers = {name: d for name, d in by_name(docs, 'Deployment').items() if name.startswith('synthetic-worker')}
    assert sorted(workers) == ['synthetic-worker', 'synthetic-worker-borrow', 'synthetic-worker-t4']
    for d in workers.values():
        assert d['spec']['strategy'] == PROD_ONE_AT_A_TIME_ROLL
    # An integer pod count renders as an integer: Kubernetes rejects a quoted '1' as an invalid percent.
    assert type(workers['synthetic-worker']['spec']['strategy']['rollingUpdate']['maxUnavailable']) is int
    default = render(*enabled_arguments())
    assert default.returncode == 0, default.stderr
    [chart_default] = [
        d
        for d in yaml.safe_load_all(default.stdout)
        if d and d['kind'] == 'Deployment' and d['metadata']['name'] == 'synthetic-worker'
    ]
    assert chart_default['spec']['strategy'] == NO_SURGE_ROLL
    whole = render_prod('--set-string', 'rollout.maxUnavailable=100%')
    assert whole.returncode == 0, whole.stderr
    [primary] = [
        d
        for d in yaml.safe_load_all(whole.stdout)
        if d and d['kind'] == 'Deployment' and d['metadata']['name'] == 'synthetic-worker'
    ]
    assert primary['spec']['strategy']['rollingUpdate'] == {'maxSurge': 0, 'maxUnavailable': '100%'}
    for bad in ('0%', '0', '150%', '100', '-1', '1.5', 'all'):
        rendered = render_prod('--set-string', 'rollout.maxUnavailable=' + bad)
        assert rendered.returncode != 0, bad
        assert 'rollout.maxUnavailable must be a pod count' in rendered.stderr, bad
    # A null or missing rollout map reaches the same message, not a nil-pointer render error.
    for missing in (('--set', 'rollout=null'), ('--set', 'rollout.maxUnavailable=null')):
        rendered = render_prod(*missing)
        assert rendered.returncode != 0, missing
        assert 'rollout.maxUnavailable must be a pod count' in rendered.stderr, missing


@pytest.mark.parametrize(
    'processes,setting,expected',
    [
        ('2', (), None),
        ('2', ('--set-string', 'worker.mpsClientMemoryLimit=7G'), '7G'),
        ('3', ('--set-string', 'worker.mpsClientMemoryLimit=7G'), '7G'),
    ],
)
def test_mps_client_memory_limit_renders_only_when_set(processes, setting, expected):
    result = render(*enabled_arguments(), '--set', f'worker.processes={processes}', *setting)
    assert result.returncode == 0, result.stderr
    deployment = next(doc for doc in yaml.safe_load_all(result.stdout) if doc and doc['kind'] == 'Deployment')
    env = {v['name']: v.get('value') for v in deployment['spec']['template']['spec']['containers'][0]['env']}
    assert env.get('BATCH_PIPELINE_MPS_CLIENT_MEMORY_LIMIT') == expected


@pytest.mark.parametrize('cap', [None, '7Gi', '7000Mi', '7', '0G', '7 G'])
def test_three_processes_without_a_valid_mps_memory_cap_do_not_render(cap):
    # The worker refuses to start three MPS clients without a confirmed cap (batch_pipeline_mps);
    # the chart refuses the same shape at render time so a roll cannot ship it.
    setting = () if cap is None else ('--set-string', f'worker.mpsClientMemoryLimit={cap}')
    result = render(*enabled_arguments(), '--set', 'worker.processes=3', *setting)
    assert result.returncode != 0
    assert 'requires worker.mpsClientMemoryLimit' in result.stderr


def test_three_processes_require_a_process_resources_entry():
    result = render(
        *enabled_arguments(),
        '--set',
        'worker.processes=3,processResources.3=null',
        '--set-string',
        'worker.mpsClientMemoryLimit=7G',
    )
    assert result.returncode != 0 and 'processResources.3 must size the pod' in result.stderr


def test_t4_fallback_refuses_three_processes():
    result = render(
        *enabled_arguments(),
        '--set',
        't4Fallback.enabled=true,t4Fallback.processes=3',
        '--set-string',
        'worker.mpsClientMemoryLimit=7G',
    )
    assert result.returncode != 0 and 't4Fallback.processes must be in [1,2]' in result.stderr


# SCA-6800: one fixed-size 3-core sibling of the primary GPU worker, default off.
CPU_CANARY_ON = ('--set', 'cpuCanary.enabled=true,cpuCanary.mainReplicasWhenEnabled=2')
PROD_PRESERVED = yaml.safe_load((CHART / 'prod_omi_batch-pipeline-worker_values.yaml').read_text())['worker'][
    'preserveLiveEnv'
]
# What the live primary carries for each preserved name: values the chart would never render itself.
LIVE_PRIMARY_ENV = {
    'BATCH_PIPELINE_PROTECTED_CAPTURED_SINCE': {'value': '1790000000'},
    'BATCH_PIPELINE_UID_ALLOWLIST': {
        'valueFrom': {'secretKeyRef': {'name': 'live-allowlist-secret', 'key': 'BATCH_PIPELINE_UID_ALLOWLIST_LIVE'}}
    },
    'BATCH_PIPELINE_SHADOW_PERCENT': {'value': '25'},
    'FIRESTORE_READ_LEVERS': {'value': '{"conversation_list_bookmark":0}'},
    'BATCH_PIPELINE_MERGE_STALE_HEAD_UID_ALLOWLIST': {'value': 'fixture-uid'},
    'RECORD_SEAL_REPAIR_FRESH_ENABLED': {'value': 'false'},
    'BATCH_PIPELINE_PROTECTED_SHARE_ENABLED': {'value': 'true'},
    'BATCH_PIPELINE_PROTECTED_SHARE_PERCENT': {'value': '50'},
    'ROLLOUT_POD_TEMPLATE_HASH': {'valueFrom': {'fieldRef': {'fieldPath': "metadata.labels['pod-template-hash']"}}},
    'BATCH_PIPELINE_DISPATCH_GRANT_MAX_AGE_SECONDS': {'value': '0'},
    'BATCH_PIPELINE_PARAKEET_PHRASE_BOOSTING_ENABLED': {'value': 'true'},
}


def documents(result):
    """The rendered YAML documents as text, in order, so equality is byte-level."""
    return [part.strip('\n') for part in result.stdout.split('\n---\n') if part.strip() and part.strip() != '---']


def document_text(result, kind, name):
    matches = [
        text
        for text in documents(result)
        if (doc := yaml.safe_load(text)) and doc.get('kind') == kind and doc['metadata']['name'] == name
    ]
    assert len(matches) == 1, (kind, name)
    return matches[0]


def live_primary(live_env=None):
    """The primary as the cluster holds it: the chart's render with each preserved name's live binding."""
    primary = by_name([d for d in yaml.safe_load_all(render_prod().stdout) if d], 'Deployment')['synthetic-worker']
    live_env = LIVE_PRIMARY_ENV if live_env is None else live_env
    container = primary['spec']['template']['spec']['containers'][0]
    container['env'] = [entry for entry in container['env'] if entry['name'] not in PROD_PRESERVED] + [
        {'name': name, **binding} for name, binding in live_env.items()
    ]
    return primary


def render_with_live(tmp_path, *arguments, primary=None, upgrade=False):
    """Render a copy of the chart whose cluster lookup sees `primary` as the live synthetic-worker."""
    chart = tmp_path / 'chart'
    shutil.copytree(CHART, chart)
    payload = base64.b64encode(json.dumps(primary if primary is not None else {}).encode()).decode()
    (chart / 'templates' / '_live-deployment.tpl').write_text(
        '{{- define "batch-pipeline-worker.liveDeployment" -}}'
        '{{- if eq .name "synthetic-worker" -}}{{- "' + payload + '" | b64dec -}}'
        '{{- else -}}{}{{- end -}}{{- end -}}\n'
    )
    if upgrade:
        # Use the same fixture for the per-instance lookup as for the canary's source.
        deployment = chart / 'templates' / 'deployment.yaml'
        deployment.write_text(
            deployment.read_text().replace(
                'lookup "apps/v1" "Deployment" .Release.Namespace .instance.name',
                'include "batch-pipeline-worker.liveDeployment" (dict "name" .instance.name) | fromYaml',
            )
        )
    helm = shutil.which('helm')
    if helm is None:
        pytest.skip('Helm unavailable; render check runs on the packaging host')
    return subprocess.run(
        [
            helm,
            'template',
            'synthetic-worker',
            str(chart),
            '--namespace',
            'prod-omi-backend',
            '-f',
            str(CHART / 'prod_omi_batch-pipeline-worker_values.yaml'),
            '--set-string',
            'image.digest=sha256:' + 'b' * 64,
            '--set',
            'borrowedNodePools.enabled=true',
            *(['--is-upgrade'] if upgrade else []),
            *arguments,
        ],
        capture_output=True,
        text=True,
    )


def env_by_name(deployment):
    return {entry['name']: entry for entry in deployment['spec']['template']['spec']['containers'][0]['env']}


def test_prod_upgrade_keeps_worker_references_and_stamps_chart_source(tmp_path):
    source = 'c' * 40
    primary = live_primary(
        {
            **LIVE_PRIMARY_ENV,
            'STT_CAP_DISPATCH_COHORT': {'valueFrom': {'secretKeyRef': {'name': 'private', 'key': 'scope'}}},
        }
    )
    by_key = env_by_name(primary)
    by_key['SONIOX_API_KEY']['valueFrom']['secretKeyRef']['name'] = 'rotated-secret'
    flag = by_key['BATCH_PULL_MULTI_LEASE_ENABLED']
    del flag['value']
    flag['valueFrom'] = {'configMapKeyRef': {'name': 'cfg', 'key': 'on'}}

    result = render_with_live(tmp_path, '--set-string', f'chartSourceCommit={source}', primary=primary, upgrade=True)
    assert result.returncode == 0, result.stderr
    deployments = by_name([doc for doc in yaml.safe_load_all(result.stdout) if doc], 'Deployment')
    worker = deployments['synthetic-worker']
    for obj in (worker, worker['spec']['template']):
        assert obj['metadata']['annotations']['omi.ai/chart-source-commit'] == source
    rendered = worker['spec']['template']['spec']['containers'][0]['env']
    assert len(rendered) == len(by_key)  # No duplicate literals alongside references.
    assert env_by_name(worker) == by_key
    assert 'STT_CAP_DISPATCH_COHORT' not in env_by_name(deployments['synthetic-worker-t4'])


def test_prod_upgrade_refuses_a_literal_live_cohort(tmp_path):
    primary = live_primary({**LIVE_PRIMARY_ENV, 'STT_CAP_DISPATCH_COHORT': {'value': 'private-sentinel'}})
    result = render_with_live(tmp_path, primary=primary, upgrade=True)
    assert result.returncode != 0 and 'literal live cohort' in result.stderr
    assert 'private-sentinel' not in result.stderr + result.stdout


def test_cpu_canary_ships_off_in_every_environment():
    assert yaml.safe_load((CHART / 'values.yaml').read_text())['cpuCanary'] == {
        'enabled': False,
        'replicas': 1,
        'cpu': '3',
        'mainReplicasWhenEnabled': None,
    }
    for path in CHART.glob('*_values.yaml'):
        assert 'cpuCanary' not in yaml.safe_load(path.read_text()), path.name


@pytest.mark.parametrize('environment', ['prod', 'dev', 'staging'])
def test_cpu_canary_off_renders_exactly_the_chart_without_it(environment):
    # Off, or with the whole block absent, the release is byte-identical: no canary objects and the
    # primary Deployment, HPA and PodMonitoring untouched. (The PR also records a byte diff against
    # the pre-change chart for all three environments.)
    arguments = [
        '-f',
        str(CHART / f'{environment}_omi_batch-pipeline-worker_values.yaml'),
        '--set-string',
        'image.digest=sha256:' + 'b' * 64,
    ]
    off = render(*arguments)
    absent = render(*arguments, '--set', 'cpuCanary=null')
    explicit = render(*arguments, '--set', 'cpuCanary.enabled=false,cpuCanary.mainReplicasWhenEnabled=3')
    assert off.returncode == absent.returncode == explicit.returncode == 0, off.stderr + absent.stderr
    assert off.stdout == absent.stdout == explicit.stdout
    assert '-cpu3' not in off.stdout and 'canary: cpu3' not in off.stdout


def test_cpu_canary_without_a_live_primary_refuses_to_render(tmp_path):
    # A fresh install has no primary to copy live env from; defaults would drop the live scope.
    for result in (render_prod(*CPU_CANARY_ON), render_with_live(tmp_path, *CPU_CANARY_ON)):
        assert result.returncode != 0
        assert 'live env of Deployment synthetic-worker, which does not exist' in result.stderr


def test_cpu_canary_runs_the_live_primarys_preserved_env(tmp_path):
    result = render_with_live(tmp_path, *CPU_CANARY_ON, primary=live_primary())
    assert result.returncode == 0, result.stderr
    canary = by_name([d for d in yaml.safe_load_all(result.stdout) if d], 'Deployment')['synthetic-worker-cpu3']
    canary_env, live_env = env_by_name(canary), env_by_name(live_primary())
    assert set(LIVE_PRIMARY_ENV) == set(PROD_PRESERVED)
    for name in PROD_PRESERVED:
        assert canary_env[name] == live_env[name], name
    # Includes the SCA-6173 protected share and exactly one allowlist binding: the live Secret reference.
    assert canary_env['BATCH_PIPELINE_PROTECTED_SHARE_PERCENT']['value'] == '50'
    bindings = [
        e
        for e in canary['spec']['template']['spec']['containers'][0]['env']
        if e['name'] == 'BATCH_PIPELINE_UID_ALLOWLIST'
    ]
    assert bindings == [{'name': 'BATCH_PIPELINE_UID_ALLOWLIST', **LIVE_PRIMARY_ENV['BATCH_PIPELINE_UID_ALLOWLIST']}]
    assert canary['metadata']['annotations']['omi.ai/worker-allowlist-binding-kind'] == 'reference'
    # Every other env entry is the chart's, as on the primary.
    assert {n: e for n, e in canary_env.items() if n not in PROD_PRESERVED} == {
        n: e for n, e in live_env.items() if n not in PROD_PRESERVED
    }


def test_cpu_canary_refuses_to_copy_a_literal_live_allowlist(tmp_path):
    literal = {**LIVE_PRIMARY_ENV, 'BATCH_PIPELINE_UID_ALLOWLIST': {'value': 'uid-a,uid-b'}}
    result = render_with_live(tmp_path, *CPU_CANARY_ON, primary=live_primary(literal))
    assert result.returncode != 0 and 'literal live allowlist' in result.stderr


def test_cpu_canary_is_the_primary_pod_with_three_cores_and_its_own_selector(tmp_path):
    off = render_prod()
    on = render_with_live(tmp_path, *CPU_CANARY_ON, primary=live_primary())
    assert off.returncode == 0 and on.returncode == 0, on.stderr
    docs = [doc for doc in yaml.safe_load_all(on.stdout) if doc]
    deployments = by_name(docs, 'Deployment')
    primary, canary = deployments['synthetic-worker'], deployments['synthetic-worker-cpu3']
    # Exactly one extra Deployment and one extra PodMonitoring; no HPA for the canary.
    off_docs = [doc for doc in yaml.safe_load_all(off.stdout) if doc]
    assert set(deployments) - set(by_name(off_docs, 'Deployment')) == {'synthetic-worker-cpu3'}
    assert 'synthetic-worker-cpu3' not in by_name(docs, 'HorizontalPodAutoscaler')
    monitor = by_name(docs, 'PodMonitoring')['synthetic-worker-cpu3']
    assert monitor['spec']['selector']['matchLabels'] == canary['spec']['selector']['matchLabels']
    assert monitor['spec']['endpoints'] == by_name(docs, 'PodMonitoring')['synthetic-worker']['spec']['endpoints']

    assert canary['spec']['replicas'] == 1
    container = canary['spec']['template']['spec']['containers'][0]
    assert container['resources']['requests']['cpu'] == container['resources']['limits']['cpu'] == '3'

    labels = canary['spec']['template']['metadata']['labels']
    assert labels['canary'] == 'cpu3'
    assert 'canary' not in primary['spec']['template']['metadata']['labels']
    # Selectors do not overlap in either direction, and the primary's (immutable) selector is unchanged.
    primary_selector = primary['spec']['selector']['matchLabels']
    canary_selector = canary['spec']['selector']['matchLabels']
    assert primary_selector == by_name(off_docs, 'Deployment')['synthetic-worker']['spec']['selector']['matchLabels']
    assert not set(primary_selector.items()) <= set(labels.items())
    assert not set(canary_selector.items()) <= set(primary['spec']['template']['metadata']['labels'].items())

    # Everything else is the live primary's pod: same image digest, env, secrets, identity, placement,
    # GPU and memory, probes and volumes.
    def without_cpu_and_identity(deployment):
        spec = json.loads(json.dumps(deployment['spec']))
        spec.pop('replicas')
        spec.pop('selector')
        spec['template']['metadata']['labels'].pop('app.kubernetes.io/instance')
        spec['template']['metadata']['labels'].pop('canary', None)
        for spread in spec['template']['spec']['topologySpreadConstraints']:
            spread['labelSelector']['matchLabels'].pop('app.kubernetes.io/instance')
        pod = spec['template']['spec']['containers'][0]
        for bound in ('requests', 'limits'):
            pod['resources'][bound].pop('cpu')
        pod['env'] = sorted(pod['env'], key=lambda entry: entry['name'])
        return spec

    assert without_cpu_and_identity(canary) == without_cpu_and_identity(live_primary())
    assert container['image'] == primary['spec']['template']['spec']['containers'][0]['image']
    assert container['image'].endswith('@sha256:' + 'b' * 64)
    assert container['resources']['limits']['nvidia.com/gpu'] == '1'


def test_cpu_canary_takes_one_worker_from_the_primary_and_nothing_else(tmp_path):
    off, on = render_prod(), render_with_live(tmp_path, *CPU_CANARY_ON, primary=live_primary())
    assert off.returncode == 0 and on.returncode == 0, on.stderr
    primary_off = document_text(off, 'Deployment', 'synthetic-worker')
    primary_on = document_text(on, 'Deployment', 'synthetic-worker')
    assert primary_on == primary_off.replace('  replicas: 3\n', '  replicas: 2\n', 1)
    assert primary_on != primary_off
    hpa_off = yaml.safe_load(document_text(off, 'HorizontalPodAutoscaler', 'synthetic-worker'))
    hpa_on = yaml.safe_load(document_text(on, 'HorizontalPodAutoscaler', 'synthetic-worker'))
    assert hpa_on['spec']['minReplicas'] == 2
    hpa_on['spec']['minReplicas'] = hpa_off['spec']['minReplicas']
    assert hpa_on == hpa_off
    # Every other workload renders byte for byte as before.
    rest_off = [text for text in documents(off) if text != primary_off and 'HorizontalPodAutoscaler' not in text]
    rest_on = [
        text
        for text in documents(on)
        if text != primary_on and 'HorizontalPodAutoscaler' not in text and 'synthetic-worker-cpu3' not in text
    ]
    assert rest_on == rest_off


def test_cpu_canary_without_autoscaling_sets_the_primary_count(tmp_path):
    result = render_with_live(
        tmp_path,
        '--set',
        'autoscaling.enabled=false,borrowedNodePools.enabled=false,replicaCount=4,cpuCanary.enabled=true,'
        'cpuCanary.mainReplicasWhenEnabled=3,cpuCanary.replicas=2',
        primary=live_primary(),
    )
    assert result.returncode == 0, result.stderr
    deployments = by_name([doc for doc in yaml.safe_load_all(result.stdout) if doc], 'Deployment')
    assert deployments['synthetic-worker']['spec']['replicas'] == 3
    assert deployments['synthetic-worker-cpu3']['spec']['replicas'] == 2


@pytest.mark.parametrize(
    'setting,message',
    [
        ('cpuCanary.enabled=true', 'mainReplicasWhenEnabled required'),
        ('cpuCanary.enabled=true,cpuCanary.mainReplicasWhenEnabled=0', 'must be >= 1'),
        ('cpuCanary.enabled=true,cpuCanary.mainReplicasWhenEnabled=11,cpuCanary.replicas=0', 'replicas must be >= 1'),
        ('cpuCanary.enabled=true,cpuCanary.mainReplicasWhenEnabled=11,cpuCanary.cpu=2500m', 'must be "3"'),
        ('cpuCanary.enabled=true,cpuCanary.mainReplicasWhenEnabled=11,cpuCanary.cpu=4', 'must be "3"'),
        ('cpuCanary.enabled=true,cpuCanary.mainReplicasWhenEnabled=25', 'must not exceed autoscaling.maxReplicas'),
    ],
)
def test_cpu_canary_refuses_unsafe_shapes(tmp_path, setting, message):
    result = render_with_live(tmp_path, '--set', setting, primary=live_primary())
    assert result.returncode != 0 and message in result.stderr, result.stderr


def test_cpu_canary_refuses_balanced_pools():
    result = render(
        *enabled_arguments(),
        '--set',
        'autoscaling.enabled=true,autoscaling.balancedPools.enabled=true,'
        'autoscaling.minReplicas=4,autoscaling.maxReplicas=16',
        *CPU_CANARY_ON,
    )
    assert result.returncode != 0 and 'balancedPools off' in result.stderr


def test_prod_renders_go_compute_polling_and_default_keeps_it_off():
    default_result = render(*enabled_arguments())
    assert default_result.returncode == 0, default_result.stderr
    assert 'BATCH_PIPELINE_GO_COMPUTE_ENABLED' not in default_result.stdout

    prod_result = render_prod()
    assert prod_result.returncode == 0, prod_result.stderr
    docs = [doc for doc in yaml.safe_load_all(prod_result.stdout) if doc]
    env = env_by_name(by_name(docs, 'Deployment')['synthetic-worker'])
    assert env['BATCH_PIPELINE_GO_COMPUTE_ENABLED']['value'] == '1'
    assert env['BATCH_PIPELINE_GO_COMPUTE_URL']['value'] == 'https://workerd-intake.internal.omi.me'
    assert env['BATCH_PIPELINE_GO_COMPUTE_AUDIENCE']['value'] == 'https://workerd-intake.internal.omi.me'

    bool_result = render(
        *enabled_arguments(),
        '--set',
        'worker.goComputeEnabled=true',
        '--set-string',
        'worker.goComputeUrl=https://workerd-intake.internal.omi.me,worker.goComputeAudience=https://workerd-intake.internal.omi.me',
    )
    assert bool_result.returncode == 0, bool_result.stderr
    bool_docs = [doc for doc in yaml.safe_load_all(bool_result.stdout) if doc]
    bool_env = env_by_name(by_name(bool_docs, 'Deployment')['synthetic-worker'])
    assert bool_env['BATCH_PIPELINE_GO_COMPUTE_ENABLED']['value'] == '1'
    assert bool_env['BATCH_PIPELINE_GO_COMPUTE_URL']['value'] == 'https://workerd-intake.internal.omi.me'
    assert bool_env['BATCH_PIPELINE_GO_COMPUTE_AUDIENCE']['value'] == 'https://workerd-intake.internal.omi.me'

    bool_off = render(*enabled_arguments(), '--set', 'worker.goComputeEnabled=false')
    assert bool_off.returncode == 0, bool_off.stderr
    assert 'BATCH_PIPELINE_GO_COMPUTE_ENABLED' not in bool_off.stdout

    missing_url = render(*enabled_arguments(), '--set-string', 'worker.goComputeEnabled=1,worker.goComputeAudience=aud')
    assert missing_url.returncode != 0 and 'worker.goComputeUrl is required' in missing_url.stderr

    missing_aud = render(
        *enabled_arguments(),
        '--set-string',
        'worker.goComputeEnabled=1,worker.goComputeUrl=https://workerd-intake.internal.omi.me',
    )
    assert missing_aud.returncode != 0 and 'worker.goComputeAudience is required' in missing_aud.stderr


def test_prod_uses_claimable_ready_and_rollback_changes_only_worker_queue_names():
    def rendered(*args):
        result = render_prod(*args)
        assert result.returncode == 0, result.stderr
        return [d for d in yaml.safe_load_all(result.stdout) if d]

    expected = rendered()
    hpas = by_name(expected, 'HorizontalPodAutoscaler')
    for name in ('synthetic-worker', 'synthetic-worker-borrow'):
        ready, chain = hpas[name]['spec']['metrics'][:2]
        queue = ready['external']['metric']
        # SCA-5987: prod sizes the backlog on FRESH + RECENT; idle-only DEEP never buys a GPU.
        assert queue['name'] == 'omi_batch_pipeline_foreground_claimable_ready_units'
        assert chain['external']['metric']['name'] == 'omi_batch_pipeline_gpu_stage_busy_seconds'
        queue['name'] = 'omi_batch_pipeline_claimable_ready_units'
    # Rollback of the deep exclusion changes only the backlog metric name.
    assert rendered('--set', 'autoscaling.claimableExcludesDeep=false') == expected
    invalid = render_prod('--set-string', 'autoscaling.claimableExcludesDeep=false')
    assert invalid.returncode != 0
    for name in ('synthetic-worker', 'synthetic-worker-borrow'):
        hpas[name]['spec']['metrics'][0]['external']['metric']['name'] = 'omi_batch_pipeline_admissible_ready_units'
    # The admissible rollback wins over the deep exclusion, as before.
    assert rendered('--set', 'autoscaling.useClaimableReady=false') == expected
    invalid = render_prod('--set-string', 'autoscaling.useClaimableReady=false')
    assert invalid.returncode != 0


@pytest.mark.parametrize('excludes_deep', [True, False])
@pytest.mark.parametrize('gpu_stage', [True, False])
def test_prod_claimable_and_chain_switches_are_independent(excludes_deep, gpu_stage):
    # SCA-5987: claimableExcludesDeep picks only the backlog metric and
    # useGpuStageBusy picks only the chain metric; every combination renders
    # and differs from prod (both on) in exactly those names.
    result = render_prod(
        '--set',
        f'autoscaling.claimableExcludesDeep={str(excludes_deep).lower()},'
        f'autoscaling.useGpuStageBusy={str(gpu_stage).lower()}',
    )
    assert result.returncode == 0, result.stderr
    docs = [d for d in yaml.safe_load_all(result.stdout) if d]
    prod = [d for d in yaml.safe_load_all(render_prod().stdout) if d]
    hpas = by_name(prod, 'HorizontalPodAutoscaler')
    for name in ('synthetic-worker', 'synthetic-worker-borrow'):
        ready, chain = hpas[name]['spec']['metrics'][:2]
        assert ready['external']['metric']['name'] == 'omi_batch_pipeline_foreground_claimable_ready_units'
        assert chain['external']['metric']['name'] == 'omi_batch_pipeline_gpu_stage_busy_seconds'
        if not excludes_deep:
            ready['external']['metric']['name'] = 'omi_batch_pipeline_claimable_ready_units'
        if not gpu_stage:
            chain['external']['metric']['name'] = 'omi_batch_pipeline_gpu_chain_busy_seconds'
    assert docs == prod


def test_prod_sizes_chain_on_gpu_stage_and_rollback_changes_only_chain_names():
    # SCA-5987 (David, 2026-12-17): prod sizes the chain metric on GPU leaf stage
    # time. Rollback (useGpuStageBusy=false) is HPA-only: it restores the
    # worker_flight metric name and changes nothing else, target 0.56 included.
    def rendered(*args):
        result = render_prod(*args)
        assert result.returncode == 0, result.stderr
        return [d for d in yaml.safe_load_all(result.stdout) if d]

    expected = rendered()
    hpas = by_name(expected, 'HorizontalPodAutoscaler')
    for name in ('synthetic-worker', 'synthetic-worker-borrow'):
        _, chain = hpas[name]['spec']['metrics'][:2]
        metric = chain['external']['metric']
        assert metric['name'] == 'omi_batch_pipeline_gpu_stage_busy_seconds'
        assert metric['selector']['matchLabels'] == {'namespace': 'prod-omi-backend'}
        assert chain['external']['target'] == {'type': 'AverageValue', 'averageValue': '0.56'}
        metric['name'] = 'omi_batch_pipeline_gpu_chain_busy_seconds'
    assert rendered('--set', 'autoscaling.useGpuStageBusy=false') == expected
    # A string "false" is truthy; the chart must refuse it rather than keep the new signal.
    assert render_prod('--set-string', 'autoscaling.useGpuStageBusy=false').returncode != 0
    defaults = yaml.safe_load((CHART / 'values.yaml').read_text())['autoscaling']
    assert defaults['useGpuStageBusy'] is False
