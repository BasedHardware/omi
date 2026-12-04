"""Protected workflow adapter for the two production Listen releases."""

import argparse
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import re
import subprocess
from time import monotonic, sleep
from urllib.parse import urlencode
from urllib.request import Request

from scripts.finops.auth_http import open_authenticated
from scripts.listen_canary_admission import Admission
from scripts.listen_canary_guard import Arm, Evidence, Population, SocketCloses, Window
from scripts.listen_canary_permissions import ZONES
from scripts.listen_canary_rollout import RolloutError, active_backend, run
from scripts.listen_canary_routes import INCUMBENT, PROJECT, SECOND_SLOT, SHARES, URL_MAP, plan

NAMESPACE = 'prod-omi-backend'
RELEASES = {INCUMBENT: 'prod-omi-backend-listen', SECOND_SLOT: 'prod-omi-backend-listen-slot-b'}
SLOT = {INCUMBENT: 'a', SECOND_SLOT: 'b'}
MAP = f'https://www.googleapis.com/compute/v1/projects/{PROJECT}/global/urlMaps/{URL_MAP}'
JOURNAL = 'listen-weighted-rollout'
SERVING = 'listen-weighted-serving'
METRICS = 'https://monitor.omi.me/api/datasources/proxy/uid/prometheus/api/v1/query'
SOCKETS = 'backend_listen_active_ws_connections'
ENDS = 'omi_listen_rollout_socket_ends_total'
UPGRADES = 'omi_listen_rollout_upgrade_outcomes_total'
STT = 'omi_listen_rollout_session_branches_total'
FRESH = 'omi_listen_rollout_accounting_refreshed_at_seconds'
ERRORS = 'omi_listen_rollout_accounting_errors_total'
SETTLED_SECONDS = 150
MAX_SOCKETS_PER_POD = 35


def command(*argv, input_text=None, timeout=35):
    return subprocess.check_output(argv, text=True, input=input_text, timeout=timeout)


def kube(*argv, **kwargs):
    return command('kubectl', '-n', NAMESPACE, '--request-timeout=30s', *argv, **kwargs)


def request(url, token, *, method='GET', payload=None):
    doc = Request(
        url,
        method=method,
        headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'},
        data=None if payload is None else json.dumps(payload).encode(),
    )
    with open_authenticated(doc, timeout=25) as response:
        return json.load(response)


def compute(url, **kwargs):
    token = command('gcloud', 'auth', 'print-access-token', '--quiet').strip()
    return request(url, token, **kwargs)


def traffic_share(snapshot, incumbent):
    for share in SHARES:
        try:
            plan(snapshot, incumbent, share, 0)
        except ValueError:
            continue
        return share
    raise RolloutError('Listen route has an unexpected traffic shape')


def select_release(mode, enabled, snapshot):
    active = active_backend(snapshot)
    if mode != 'weighted':
        return RELEASES[active]
    if enabled != 'true':
        raise RolloutError('weighted Listen mode is disabled')
    return RELEASES[SECOND_SLOT if active == INCUMBENT else INCUMBENT]


class Cloud:
    def __init__(self, image, run_id, metrics_token, argv):
        if not re.fullmatch(r'gcr\.io/[a-z][a-z0-9-]+/backend@sha256:[a-f0-9]{64}', image):
            raise RolloutError('weighted mode requires an immutable Listen image')
        if not metrics_token:
            raise RolloutError('production telemetry credential unavailable')
        self.image = image
        self.run_id = run_id
        self.metrics_token = metrics_token
        self.helm_argv = argv
        self.journal = None

    @staticmethod
    def deployment(backend, *, optional=False):
        argv = ['get', 'deployment', RELEASES[backend], '-o', 'json']
        if optional:
            argv.append('--ignore-not-found')
        response = kube(*argv)
        return json.loads(response) if response.strip() else None

    @staticmethod
    def pods(backend):
        response = json.loads(
            kube('get', 'pods', '-l', f'app.kubernetes.io/instance={RELEASES[backend]}', '-o', 'json')
        )
        return response['items']

    @staticmethod
    def healthy(pod):
        metadata = pod['metadata']
        return 'deletionTimestamp' not in metadata and any(
            row['type'] == 'Ready' and row['status'] == 'True' for row in pod['status'].get('conditions', [])
        )

    @staticmethod
    def pod_identity(pod):
        metadata = pod['metadata']
        containers = [item for item in pod['status']['containerStatuses'] if item['name'] == 'backend-listen']
        digest = containers[0]['imageID'].rsplit('@', 1)[-1]
        if not re.fullmatch(r'sha256:[a-f0-9]{64}', digest):
            raise RolloutError('Listen pod has no immutable image identity')
        return metadata['labels']['pod-template-hash'], digest

    @staticmethod
    def helm_revision(backend):
        history = json.loads(command('helm', '-n', NAMESPACE, 'history', RELEASES[backend], '-o', 'json'))
        revision = history[-1]
        if revision['status'] != 'deployed':
            raise RolloutError('incumbent Helm revision is not deployed')
        return revision['revision']

    def record_dispatch(self):
        snapshot = compute(MAP)
        incumbent = active_backend(snapshot)
        candidate = SECOND_SLOT if incumbent == INCUMBENT else INCUMBENT
        if self.helm_argv[5] != RELEASES[candidate]:
            raise RolloutError('active Listen slot changed after Helm target selection')
        existing = self.deployment(candidate, optional=True)
        if (existing and existing['spec']['replicas']) or self.pods(candidate):
            raise RolloutError('inactive slot has pods from an unresolved operation')
        experiment = kube('get', 'deployment', 'prod-omi-backend-listen-canary', '--ignore-not-found', '-o', 'name')
        if experiment.strip():
            raise RolloutError('coordinator STT experiment must be retired')
        pods = self.pods(incumbent)
        if not pods or not all(self.healthy(pod) for pod in pods):
            raise RolloutError('incumbent is not ready')
        (identity,) = {self.pod_identity(pod) for pod in pods}
        self.journal = {
            'run_id': self.run_id,
            'incumbent': incumbent,
            'candidate': candidate,
            'revision': self.helm_revision(incumbent),
            'pod_revision': identity[0],
            'digest': identity[1],
            'ready': len(pods),
            'fingerprint': snapshot['fingerprint'],
            'candidate_digest': self.image.rsplit('@', 1)[-1],
        }
        kube('create', 'configmap', JOURNAL, f'--from-literal=dispatch={json.dumps(self.journal)}')
        return self.journal

    def prepare(self, share):
        candidate = self.journal['candidate']
        target = max(len(ZONES), math.ceil(self.journal['ready'] * share / 100))
        existing = self.deployment(candidate, optional=True)
        if not existing or not existing['spec']['replicas']:
            command(*self.helm_argv, '--set', f'autoscaling.minReplicas={target}', timeout=300)
        else:
            kube(
                'patch',
                f'hpa/{RELEASES[candidate]}',
                '--type=merge',
                '-p',
                json.dumps({'spec': {'minReplicas': target}}),
            )
        if self.deployment(candidate)['spec']['replicas'] < target:
            kube('scale', f'deployment/{RELEASES[candidate]}', f'--replicas={target}')
        kube('rollout', 'status', f'deployment/{RELEASES[candidate]}', '--timeout=300s', timeout=320)

    def _metric(self, query, at):
        params = urlencode({'query': query, 'time': at.timestamp()})
        reply = request(f'{METRICS}?{params}', self.metrics_token)
        if reply.get('status') != 'success' or reply.get('warnings'):
            raise RolloutError('incomplete Listen monitoring response')
        result = reply['data']['result']
        if any(not math.isfinite(float(row['value'][1])) or float(row['value'][1]) < 0 for row in result):
            raise RolloutError('invalid Listen monitoring values')
        return result

    def _scalar(self, query, at):
        (row,) = self._metric(query, at)
        return float(row['value'][1])

    def check_capacity(self, share):
        for key in ('incumbent', 'candidate'):
            backend = self.journal[key]
            pods = self.pods(backend)
            if not pods or not all(self.healthy(pod) for pod in pods):
                raise RolloutError(f'{key} slot is not ready')
            digest = self.journal['digest' if key == 'incumbent' else 'candidate_digest']
            if any(self.pod_identity(pod)[1] != digest for pod in pods):
                raise RolloutError(f'{key} pod identity changed')
            service = compute(backend)
            if service.get('sessionAffinity') != 'NONE' or service.get('loadBalancingScheme') != 'EXTERNAL_MANAGED':
                raise RolloutError(f'{key} backend does not support the reviewed weighting')
            attached_ips = set()
            attached_zones = set()
            for group in service['backends']:
                match = re.search(r'/zones/([a-z0-9-]+)/networkEndpointGroups/([a-z0-9-]+)$', group['group'])
                neg = 'prod-backend-listen-neg' if backend == INCUMBENT else 'prod-backend-listen-slot-b-neg'
                if match is None or match[2] != neg:
                    raise RolloutError(f'{key} backend has an unexpected endpoint group')
                attached_zones.add(match[1])
                status = compute(f'{backend}/getHealth', method='POST', payload={'group': group['group']})
                healthy_ips = {row['ipAddress'] for row in status['healthStatus'] if row['healthState'] == 'HEALTHY'}
                if not healthy_ips:
                    raise RolloutError(f'{key} slot has an attached zone without a healthy endpoint')
                attached_ips.update(healthy_ips)
            if attached_zones != set(ZONES):
                raise RolloutError(f'{key} backend does not cover the reviewed NEG zones')
            if not all(pod['status']['podIP'] in attached_ips for pod in pods):
                raise RolloutError(f'{key} pod omitted from healthy NEG endpoints')
            at = datetime.now(timezone.utc)
            gauge = self._metric(f'{SOCKETS}{{{self._selector(pods)}}}', at)
            if {row['metric']['pod'] for row in gauge} != {pod['metadata']['name'] for pod in pods}:
                raise RolloutError(f'{key} slot socket headroom is unreadable')
            if any(float(row['value'][1]) >= MAX_SOCKETS_PER_POD for row in gauge):
                raise RolloutError(f'{key} slot has exhausted socket headroom')
            required = self.journal['ready'] if key == 'incumbent' else math.ceil(self.journal['ready'] * share / 100)
            if len(pods) < required:
                raise RolloutError(f'{key} slot has insufficient replica capacity')

    def verify_route(self, share):
        if traffic_share(compute(MAP), self.journal['incumbent']) != share:
            raise RolloutError('Listen route did not settle at the expected share')

    def shift(self, previous, following):
        patch = plan(compute(MAP), self.journal['incumbent'], previous, following)
        operation = compute(MAP, method='PATCH', payload=patch)
        operation_id = operation['name']
        if not re.fullmatch(r'[a-z0-9-]+', operation_id):
            raise RolloutError('unrecognized URL-map operation')
        command('gcloud', 'compute', 'operations', 'wait', operation_id, '--global', f'--project={PROJECT}', timeout=90)
        self.verify_route(following)

    @staticmethod
    def _selector(pods):
        names = sorted(pod['metadata']['name'] for pod in pods)
        if not names or any(not re.fullmatch(r'[a-z0-9-]+', name) for name in names):
            raise RolloutError('no valid slot pod inventory')
        return f'job="backend-listen-metrics",namespace="{NAMESPACE}",pod=~"{"|".join(names)}"'

    def _arm(self, backend, start, end):
        slot = SLOT[backend]
        pods = self.pods(backend)
        (revision,) = {self.pod_identity(pod)[0] for pod in pods}
        selector = self._selector(pods)
        identity = f'backend="{slot}",revision="{revision}"'
        window = int((end - start).total_seconds())
        if window < 300:
            raise RolloutError('short evidence window')
        samples = self._metric(f'count_over_time(up{{{selector}}}[{window}s])', end)
        if len(samples) != len(pods) or any(float(row['value'][1]) < window // 15 - 1 for row in samples):
            raise RolloutError('incomplete or unstable pod scrape window')
        if self._scalar(f'min(min_over_time(up{{{selector}}}[{window}s]))', end) != 1:
            raise RolloutError('pod scrape failed during the bake')
        if self._scalar(f'sum(increase({ERRORS}{{{selector},{identity}}}[{window}s]))', end):
            raise RolloutError('slot accounting errors during the bake')

        def counter(metric, outcome, seconds=window):
            return round(self._scalar(f'sum(increase({metric}{{{selector},{identity},{outcome}}}[{seconds}s]))', end))

        def ends(outcome, seconds):
            # Every collector exports the same Redis-backed identity counter.
            labels = f'namespace="{NAMESPACE}",{identity},outcome=~"{outcome}"'
            fresh = f'time() - {FRESH}{{namespace="{NAMESPACE}"}} <= 30'
            query = f'sum(max by (backend,revision,outcome) ({ENDS}{{{labels}}} and on(pod) ({fresh})))'
            last = end + timedelta(seconds=SETTLED_SECONDS)
            value = self._scalar(query, last) - self._scalar(query, last - timedelta(seconds=seconds))
            if value < 0 or not value.is_integer():
                raise RolloutError('socket end counters were reset or unreadable')
            return int(value)

        reconnected = ends('reconnected', window)
        known = reconnected + ends('ended', window)
        unknown = ends('unclassified|planned_unclassified', window)
        if not known or unknown > (known + unknown) * 0.05:
            raise RolloutError('insufficient socket classification coverage')
        stt = Population(counter(STT, 'outcome="no_transcript"'), counter(STT, 'outcome=~"transcribed|no_transcript"'))
        stream = Population(counter(UPGRADES, 'outcome="server_error"'), counter(UPGRADES, 'outcome=~".+"'))
        exposure = self._scalar(f'sum(sum_over_time({SOCKETS}{{{selector}}}[300s]))', end) / 4
        return Arm(
            slot, stt, SocketCloses(ends('reconnected|ended', 300), exposure), stream, Population(reconnected, known)
        )

    def evidence(self, stage, start, end):
        self.check_capacity(stage.share)
        try:
            candidate = self._arm(self.journal['candidate'], start, end)
            incumbent = self._arm(self.journal['incumbent'], start, end)
            complete = True
        except (ValueError, KeyError, OSError, RolloutError):

            def empty(backend):
                return Arm(SLOT[backend], Population(0, 0), SocketCloses(0, 0))

            candidate, incumbent = empty(self.journal['candidate']), empty(self.journal['incumbent'])
            complete = False
        return Evidence(
            stage, Window(start, end), Window(end - timedelta(minutes=5), end), candidate, incumbent, True, complete
        )

    @staticmethod
    def record_verdict(evidence, verdict):
        print(json.dumps({'evidence': asdict(evidence), 'verdict': asdict(verdict)}, default=str), flush=True)

    def verify_final(self, reference, start, end):
        self.check_capacity(100)
        active = self._arm(self.journal['candidate'], start, end)
        for name, margin in (('stream_errors', 0.005), ('reconnects', 0.01)):
            actual, baseline = getattr(active, name), getattr(reference, name)
            if not actual.total or actual.rate > baseline.rate + margin:
                raise RolloutError(f'final Listen {name} watch failed')
        if not active.stt.total or active.stt.rate > reference.stt.rate + min(0.10, (1 - reference.stt.rate) / 2):
            raise RolloutError('final Listen STT watch failed')

    def _drain(self, backend, deadline):
        # Scale only after all remaining pods have zero observed sockets. The
        # Deployment remains at its prior capacity if the drain cannot settle.
        deployment = self.deployment(backend, optional=True)
        if deployment is None:
            return
        kube('delete', f'hpa/{RELEASES[backend]}', '--ignore-not-found')
        while True:
            desired = self.deployment(backend)['spec']['replicas']
            pods = self.pods(backend)
            if not desired and not pods:
                return
            if monotonic() >= deadline:
                raise RolloutError(f'{SLOT[backend]} drain incomplete')
            if desired and len(pods) == desired and all(self.healthy(pod) for pod in pods):
                active = self._metric(f'{SOCKETS}{{{self._selector(pods)}}}', datetime.now(timezone.utc))
                if {row['metric']['pod'] for row in active} == {pod['metadata']['name'] for pod in pods} and all(
                    float(row['value'][1]) == 0 for row in active
                ):
                    kube(
                        'scale',
                        f'deployment/{RELEASES[backend]}',
                        f'--current-replicas={desired}',
                        f'--replicas={desired - 1}',
                    )
            sleep(30)

    def rollback(self, journal):
        self.journal = journal
        incumbent = journal['incumbent']
        if self.helm_revision(incumbent) != journal['revision']:
            raise RolloutError('journaled incumbent revision changed')
        incumbent_pods = self.pods(incumbent)
        if not incumbent_pods or any(
            not self.healthy(pod) or self.pod_identity(pod) != (journal['pod_revision'], journal['digest'])
            for pod in incumbent_pods
        ):
            raise RolloutError('journaled incumbent image or readiness changed')
        share = traffic_share(compute(MAP), incumbent)
        if share:
            self.shift(share, 0)
            sleep(120)
        self.verify_route(0)
        deployment = self.deployment(journal['candidate'], optional=True)
        if deployment and deployment['spec']['replicas']:
            images = {row['image'] for row in deployment['spec']['template']['spec']['containers']}
            if not any(image.endswith('@' + journal['candidate_digest']) for image in images):
                raise RolloutError('candidate no longer belongs to the recorded rollout')
        self._drain(journal['candidate'], monotonic() + 600)
        kube('delete', 'configmap', JOURNAL, '--ignore-not-found')

    def commit(self, journal):
        state = {
            'active': SLOT[journal['candidate']],
            'digest': journal['candidate_digest'],
            'run_id': journal['run_id'],
        }
        kube('patch', 'configmap', JOURNAL, '--type=merge', '-p', json.dumps({'data': {'promoted': json.dumps(state)}}))

    def drain_incumbent(self, journal, deadline):
        self._drain(journal['incumbent'], deadline)
        receipt = {
            'active': SLOT[journal['candidate']],
            'digest': journal['candidate_digest'],
            'run_id': journal['run_id'],
        }
        manifest = {
            'apiVersion': 'v1',
            'kind': 'ConfigMap',
            'metadata': {'name': SERVING},
            'data': {'receipt': json.dumps(receipt)},
        }
        kube('apply', '-f', '-', input_text=json.dumps(manifest))
        kube('delete', 'configmap', JOURNAL)


def helm_slot_argv(argv, release):
    if argv[:6] != ['helm', '-n', NAMESPACE, 'upgrade', '--install', RELEASES[INCUMBENT]]:
        raise RolloutError('unexpected Listen Helm command')
    if release == RELEASES[SECOND_SLOT]:
        overlay = Path(__file__).resolve().parents[1] / 'deploy' / 'listen-canary-slot-b.values.yaml'
        return [*argv[:5], release, *argv[6:], '-f', str(overlay), '--set', 'autoscaling.enabled=true']
    if release != RELEASES[INCUMBENT]:
        raise RolloutError('unexpected Listen release')
    return argv


def recover(entry, metrics_token):
    journal = json.loads(entry['data']['dispatch'])
    backend = journal['candidate']
    if backend not in RELEASES or journal['incumbent'] not in RELEASES or journal['incumbent'] == backend:
        raise RolloutError('invalid recovery journal')
    image = f'gcr.io/{PROJECT}/backend@{journal["candidate_digest"]}'
    cloud = Cloud(image, journal['run_id'], metrics_token, [])
    if 'promoted' in entry['data']:
        if active_backend(compute(MAP)) != backend:
            raise RolloutError('live route does not match the committed Listen slot')
        cloud.drain_incumbent(journal, monotonic() + 600)
    else:
        cloud.rollback(journal)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('select', 'argv', 'run', 'recover'))
    parser.add_argument('--mode', choices=('deploy', 'rollback', 'weighted'), default='deploy')
    parser.add_argument('--argv-file', type=Path)
    parser.add_argument('--release')
    args = parser.parse_args()

    if args.operation == 'select':
        journal = kube('get', 'configmap', JOURNAL, '--ignore-not-found', '-o', 'json')
        if journal.strip():
            raise RolloutError('unfinished weighted Listen rollout requires recovery')
        print(select_release(args.mode, os.environ.get('LISTEN_CANARY_ENABLED'), compute(MAP)))
    elif args.operation == 'argv':
        argv = args.argv_file.read_text().splitlines()
        bound = helm_slot_argv(argv, args.release)
        args.argv_file.write_text('\n'.join(bound) + '\n')
    elif args.operation == 'recover':
        entry = json.loads(kube('get', 'configmap', JOURNAL, '-o', 'json'))
        recover(entry, os.environ.get('MONITOR_GRAFANA_VIEWER_TOKEN'))
    else:
        if os.environ.get('LISTEN_CANARY_ENABLED') != 'true':
            raise RolloutError('weighted Listen mode is disabled')
        argv = args.argv_file.read_text().splitlines()
        image = os.environ['LISTEN_WEIGHTED_IMAGE']
        run_id = os.environ['GITHUB_RUN_ID']
        cloud = Cloud(image, run_id, os.environ.get('MONITOR_GRAFANA_VIEWER_TOKEN'), argv)
        admission = Admission(os.environ['GITHUB_SHA'], run_id, os.environ['GITHUB_RUN_ATTEMPT'])
        run(cloud, admission, deadline=monotonic() + 300 * 60)


if __name__ == '__main__':
    main()
