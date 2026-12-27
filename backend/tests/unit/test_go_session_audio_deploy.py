"""Offline prod manifests, including every primary and borrowed worker selector."""

import os
import subprocess
import sys

import yaml

from config import go_audio_saver, go_batch
from tests.unit.test_record_seal_sweeper_deploy import BACKEND, CHART, render

NAME = 'go-playback-saver'
ENABLE = ('--set', 'audioSaver.enabled=true')


def documents(*options):
    result = render(*options)
    assert result.returncode == 0, result.stderr
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(result.stdout) if d}


def test_opt_in_and_rollback():
    assert all(NAME not in name for _, name in documents())
    assert render(*ENABLE, '--set', 'audioSaver.serviceAccountName=batch-pipeline-worker').returncode != 0
    assert render(*ENABLE, '--set', 'audioSaver.replicas=7').returncode != 0
    assert render(*ENABLE, '--set', 'audioSaver.parallel=9').returncode != 0
    for replicas in (0, 1, 6):
        docs = documents(*ENABLE, '--set', f'audioSaver.replicas={replicas}')
        spec = docs['Deployment', NAME]['spec']
        env = {entry['name']: entry.get('value') for entry in spec['template']['spec']['containers'][0]['env']}
        assert env['GO_BATCH_AUDIO_SAVER_PARALLEL'] == '1'
        assert (spec['replicas'], env['GO_BATCH_AUDIO_SAVER_REPLICAS']) == (replicas, str(replicas))
        assert spec['strategy'] == {'type': 'Recreate'} and 'GO_BATCH_AUDIO_SAVER_STOP_USD' not in env


def test_a_trial_is_one_pod_that_nothing_starts_again():
    trial = ('-f', str(CHART / 'prod_audio_saver_trial_values.yaml'))
    docs = documents(*trial, '-s', 'templates/audio-saver.yaml')
    # What the trial applies: nothing of the GPU workers.
    assert set(docs) == {
        ('PriorityClass', 'prod-omi-batch-pipeline-worker-audio-saver'),
        ('Job', NAME),
        ('PodMonitoring', NAME),
    }
    spec = docs['Job', NAME]['spec']
    assert spec['backoffLimit'] == 0 and spec['activeDeadlineSeconds'] == 4 * 3600 and 'parallelism' not in spec
    pod = spec['template']['spec']
    assert pod.pop('restartPolicy') == 'Never'
    pod['containers'][0]['env'].remove({'name': 'GO_BATCH_AUDIO_SAVER_STOP_USD', 'value': '2'})
    assert pod['containers'][0].pop('command') == ['python', 'scripts/go_session_audio_worker.py']
    deployment = documents(*ENABLE)['Deployment', NAME]['spec']['template']['spec']
    deployment['containers'][0].pop('command')
    assert pod == deployment
    assert render(*trial, '--set', 'audioSaver.replicas=2').returncode != 0


RUN = ('-f', str(CHART / 'prod_audio_saver_values.yaml'))
ONLY = ('-s', 'templates/audio-saver.yaml')


def test_standalone_saver_leaves_worker_release_unchanged():
    baseline = documents()
    saver = documents(*RUN, *ONLY)
    assert set(saver) == {
        ('PriorityClass', 'prod-omi-batch-pipeline-worker-audio-saver'),
        ('Deployment', NAME),
        ('PodMonitoring', NAME),
    }
    assert baseline.keys().isdisjoint(saver)
    assert documents(*RUN) == baseline | saver
    assert saver == documents(*ENABLE, '--set', 'audioSaver.replicas=6,audioSaver.parallel=4', *ONLY)
    for count, args in [(1, ('--set', 'audioSaver.replicas=1')), (6, ())]:
        spec = documents(*RUN, *args, *ONLY)['Deployment', NAME]['spec']
        assert spec['replicas'] == count and spec['strategy'] == {'type': 'Recreate'}
        pod = spec['template']['spec']
        assert pod['terminationGracePeriodSeconds'] == 60
        (container,) = pod['containers']
        assert container['image'] == 'gcr.io/based-hardware/batch-pipeline-worker@sha256:' + 'a' * 64
        assert container['readinessProbe'] == {'httpGet': {'path': '/metrics', 'port': 'metrics'}}
        env = {entry['name']: entry.get('value') for entry in container['env']}
        assert env['GO_BATCH_AUDIO_SAVER_REPLICAS'] == str(count)
        assert env['GO_BATCH_AUDIO_SAVER_PARALLEL'] == '4'
        assert 'GO_BATCH_AUDIO_SAVER_STOP_USD' not in env
    assert render(*RUN, *ONLY, '--set-string', 'image.digest=latest').returncode != 0


def test_deployment_refuses_worker_without_fleet_credit(tmp_path):
    spec = documents(*RUN, *ONLY)['Deployment', NAME]['spec']
    command = spec['template']['spec']['containers'][0]['command']
    assert command[:2] == ['python', '-c']
    scripts = tmp_path / 'scripts'
    scripts.mkdir()
    (scripts / 'go_session_audio_worker.py').write_text("print('started')")
    budget = tmp_path / 'utils/batch_pipeline/audio_saver_budget.py'
    budget.parent.mkdir(parents=True)
    budget.write_text('class Budget: pass')

    def start():
        return subprocess.run(
            [sys.executable, *command[1:]],
            cwd=tmp_path,
            env={**os.environ, 'PYTHONPATH': ''},
            capture_output=True,
            text=True,
        )

    old = start()
    assert old.returncode != 0 and 'DailyStop' in old.stderr and not old.stdout
    (tmp_path / 'utils').rename(tmp_path / 'old_utils')
    (tmp_path / 'utils').symlink_to(BACKEND / 'utils', target_is_directory=True)
    current = start()
    assert current.returncode == 0 and current.stdout.strip() == 'started', current.stderr


def test_saver_uses_only_spare_cpu(monkeypatch):
    docs = documents(*ENABLE)
    spec = docs['Deployment', NAME]['spec']
    assert spec['replicas'] == 1
    template = spec['template']
    assert template['metadata']['annotations']['cluster-autoscaler.kubernetes.io/safe-to-evict'] == 'true'
    pod = template['spec']
    priority = docs['PriorityClass', pod['priorityClassName']]
    assert priority['value'] < -10 and priority['preemptionPolicy'] == 'Never'
    assert pod['nodeSelector']['cloud.google.com/gke-nodepool'] == 'batch-pipeline-pool'
    assert {(t['key'], t['value']) for t in pod['tolerations'] if t['effect'] == 'NoSchedule'} == {
        ('omi.ai/batch-pipeline', 'true'),
        ('nvidia.com/gpu', 'present'),
    }
    (term,) = pod['affinity']['podAntiAffinity']['requiredDuringSchedulingIgnoredDuringExecution']
    assert term['topologyKey'] == 'kubernetes.io/hostname'
    assert term['labelSelector'] == spec['selector']
    assert pod['serviceAccountName'] == NAME
    (container,) = pod['containers']
    assert container['resources'] == {
        'requests': {'cpu': '500m', 'memory': '1536Mi'},
        'limits': {'cpu': '2', 'memory': '2Gi'},
    }
    assert (
        'COPY backend/scripts/go_session_audio_worker.py '
        in (BACKEND / 'diarizer/Dockerfile.batch-pipeline').read_text()
    )
    env = {entry['name']: entry for entry in container['env']}
    assert env['NVIDIA_VISIBLE_DEVICES']['value'] == 'void'
    for name, entry in env.items():
        monkeypatch.setenv(name, entry.get('value', 'from a secret'))
    assert go_audio_saver.saver_chunks_only() and go_audio_saver.audio_saver_key() == 'from a secret'
    assert go_batch.workerd_endpoint() == (env['GO_BATCH_WORKERD_URL']['value'],) * 2
    assert env['FIRESTORE_DATABASE_ID']['value'] == 'omi-uc1'
    assert {k for k, v in env.items() if 'valueFrom' in v} == {'GO_BATCH_AUDIO_SAVER_KEY', 'ENCRYPTION_SECRET'}
    assert 'envFrom' not in container and 'GO_BATCH_SESSION_EDGE_KEY' not in env


def test_worker_selectors_exclude_saver():
    docs = documents(*ENABLE)
    saver = docs['Deployment', NAME]['spec']['template']
    labels = saver['metadata']['labels']
    seen = set()
    for (kind, name), doc in docs.items():
        if name == NAME:
            assert kind in ('Deployment', 'PodMonitoring')
            continue
        spec = doc.get('spec', {})
        if kind == 'HorizontalPodAutoscaler':
            target = spec['scaleTargetRef']['name']
            assert target != NAME
            spec = docs['Deployment', target]['spec']
        elif kind not in ('Service', 'PodDisruptionBudget', 'PodMonitoring', 'Deployment'):
            continue
        selector = spec['selector']
        assert not selector.get('matchExpressions')
        assert any(labels.get(k) != v for k, v in selector.get('matchLabels', selector).items())
        seen.add(kind)
    assert {'Service', 'PodDisruptionBudget', 'HorizontalPodAutoscaler', 'PodMonitoring'} <= seen


def test_saver_metrics_have_their_own_scrape():
    docs = documents(*ENABLE)
    monitor = docs['PodMonitoring', NAME]['spec']
    assert monitor['selector'] == docs['Deployment', NAME]['spec']['selector']
    (endpoint,) = monitor['endpoints']
    assert endpoint['port'] == 'metrics' and endpoint['path'] == '/metrics'
    assert endpoint['metricRelabeling'] == [
        {'action': 'keep', 'sourceLabels': ['__name__'], 'regex': 'omi_go_(audio_saver|session_audio)_.*'}
    ]
