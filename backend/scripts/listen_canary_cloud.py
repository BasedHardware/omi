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
from urllib.error import HTTPError
from urllib.request import Request

from scripts.finops.auth_http import open_authenticated
from scripts.listen_canary_admission import Admission
from scripts.listen_canary_guard import Arm, Evidence, Population, SocketCloses, Window
from scripts.listen_canary_permissions import NEG_NAMES, ROOT, ZONES, readback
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
# Active drain: scaling a retired slot to zero runs each pod's preStop
# /__internal/drain, allowing 20 s removal + 180 s jitter + 10 s for 1012. The
# load balancer must keep a removed endpoint's sockets for that long, or it cuts
# them at once; below this the adapter keeps the passive zero-socket wait.
MIN_LB_DRAINING_SECONDS = 300
ACTIVE_DRAIN_SECONDS = 360 + 60  # pod terminationGracePeriodSeconds + margin
SLOT_B_OWNER = 'Managed by the protected weighted Listen workflow'
BACKEND_SETTINGS = (
    'protocol',
    'port',
    'portName',
    'loadBalancingScheme',
    'timeoutSec',
    'sessionAffinity',
    'connectionDraining',
    'enableCDN',
    'iap',
    'ipAddressSelectionPolicy',
    'localityLbPolicy',
    'logConfig',
    'affinityCookieTtlSec',
    'healthChecks',
)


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


def compute_if_present(url):
    try:
        return compute(url)
    except HTTPError as error:
        if error.code != 404:
            raise
        return None


def wait_global(operation):
    operation_id = operation['name']
    if not re.fullmatch(r'[a-z0-9-]+', operation_id) or operation.get('error'):
        raise RolloutError('Compute operation failed or did not identify itself')
    command('gcloud', 'compute', 'operations', 'wait', operation_id, '--global', f'--project={PROJECT}', timeout=90)


def prepare_slot_b():
    # The route must still be entirely on A before changing the dark backend.
    if active_backend(compute(MAP)) != INCUMBENT:
        raise RolloutError('slot B provisioning requires slot A to be serving')
    reference = compute(INCUMBENT)
    expected_policy = f'{ROOT}/global/securityPolicies/prod-omi-backend-listen-cloud-armor-policy'
    expected_check = f'{ROOT}/global/healthChecks/prod-backend-listen-healthcheck'
    if (
        reference.get('securityPolicy') != expected_policy
        or reference.get('edgeSecurityPolicy')
        or reference.get('healthChecks') != [expected_check]
        or reference.get('sessionAffinity') != 'NONE'
        or reference.get('loadBalancingScheme') != 'EXTERNAL_MANAGED'
        or reference.get('iap', {}).get('enabled', False)
        or reference.get('enableCDN')
    ):
        raise RolloutError('slot A backend differs from the reviewed provisioning settings')
    groups = {zone: f'{ROOT}/zones/{zone}/networkEndpointGroups/{NEG_NAMES[1]}' for zone in ZONES}
    source_groups = {f'{ROOT}/zones/{zone}/networkEndpointGroups/{NEG_NAMES[0]}' for zone in ZONES}
    source = {row['group']: {k: v for k, v in row.items() if k != 'group'} for row in reference['backends']}
    if set(source) != source_groups or len(reference['backends']) != len(source):
        raise RolloutError('slot A attachments differ from the reviewed NEG inventory')
    settings_by_zone = list(source.values())
    if any(row != settings_by_zone[0] for row in settings_by_zone):
        raise RolloutError('slot A does not use one reviewed attachment policy')
    desired_groups = [dict(settings_by_zone[0], group=group) for group in groups.values()]
    existing = compute_if_present(SECOND_SLOT)
    if existing is not None:
        if sorted(existing.get('backends', []), key=lambda row: row['group']) != sorted(
            desired_groups, key=lambda row: row['group']
        ):
            raise RolloutError('existing slot B backend has unexpected attachments')
    deadline = monotonic() + 180
    while True:
        negs = [compute_if_present(group) for group in groups.values()]
        if all(neg and neg.get('size', 0) > 0 and neg.get('networkEndpointType') == 'GCE_VM_IP_PORT' for neg in negs):
            break
        if monotonic() >= deadline:
            raise RolloutError('slot B has a missing or empty zonal NEG')
        sleep(min(10, max(0, deadline - monotonic())))
    settings = {field: reference[field] for field in BACKEND_SETTINGS if field in reference}
    if existing is None:
        payload = dict(settings, name=SECOND_SLOT.rsplit('/', 1)[1], description=SLOT_B_OWNER, backends=desired_groups)
        wait_global(compute(f'{ROOT}/global/backendServices', method='POST', payload=payload))
        existing = compute(SECOND_SLOT)
    if (
        any(existing.get(key) != val for key, val in settings.items())
        or sorted(existing.get('backends', []), key=lambda row: row['group'])
        != sorted(desired_groups, key=lambda row: row['group'])
        or existing.get('edgeSecurityPolicy')
    ):
        raise RolloutError('slot B backend settings differ from slot A')
    if (
        not existing.get('securityPolicy')
        and existing.get('description') == SLOT_B_OWNER
        and not existing.get('usedBy')
    ):
        wait_global(
            compute(f'{SECOND_SLOT}/setSecurityPolicy', method='POST', payload={'securityPolicy': expected_policy})
        )
        existing = compute(SECOND_SLOT)
    if existing.get('securityPolicy') != expected_policy:
        raise RolloutError('slot B is missing the reviewed Cloud Armor policy')


def traffic_share(snapshot, incumbent):
    for share in SHARES:
        try:
            plan(snapshot, incumbent, share, 0)
        except ValueError:
            continue
        return share
    raise RolloutError('Listen route has an unexpected traffic shape')


def select_release(mode, enabled, snapshot):
    active = active_backend(snapshot, allow_listend=mode in ('deploy', 'rollback'))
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
        self.terminal_receipt = None
        self.trip_reason = None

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

    def consume_admission(self, request, generation):
        entry = json.loads(kube('get', 'configmap', JOURNAL, '-o', 'json'))
        data = entry['data']
        if json.loads(data['dispatch']) != self.journal:
            raise RolloutError('admission journal changed')
        consumed = json.loads(data.get('admission', '{}'))
        if request.transition in consumed or any(row['nonce'] == request.nonce for row in consumed.values()):
            raise RolloutError('admission already consumed')
        consumed[request.transition] = dict(asdict(request), generation=generation)
        patch = {
            'metadata': {'resourceVersion': entry['metadata']['resourceVersion']},
            'data': {'admission': json.dumps(consumed)},
        }
        kube('patch', 'configmap', JOURNAL, '--type=merge', '-p', json.dumps(patch))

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
        if share == SHARES[1] and candidate == SECOND_SLOT:
            # Zonal endpoints can register before the NEG readiness gate is satisfied.
            prepare_slot_b()
        kube('rollout', 'status', f'deployment/{RELEASES[candidate]}', '--timeout=300s', timeout=320)
        if share == SHARES[1]:
            if not readback(include_slot_b=True):
                raise RolloutError('weighted Listen IAM readback refused')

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
        wait_global(operation)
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

    def record_verdict(self, evidence, verdict):
        if verdict.action == 'TRIP':
            self.trip_reason = verdict.reason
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

    def _drain(self, backend, deadline, *, batch=False):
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
                        f'--replicas={0 if batch else desired - 1}',
                    )
            sleep(max(0, min(30, deadline - monotonic())))

    def rollback(self, journal, deadline):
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
        state = {'rolled_back': json.dumps(self._rollback_marker(journal))}
        kube('patch', 'configmap', JOURNAL, '--type=merge', '-p', json.dumps({'data': state}))
        deployment = self.deployment(journal['candidate'], optional=True)
        if deployment and deployment['spec']['replicas']:
            images = {row['image'] for row in deployment['spec']['template']['spec']['containers']}
            if not any(image.endswith('@' + journal['candidate_digest']) for image in images):
                raise RolloutError('candidate no longer belongs to the recorded rollout')
        self._drain(journal['candidate'], deadline, batch=True)
        kube('delete', 'configmap', JOURNAL, '--ignore-not-found')
        self.terminal_receipt = (
            'rolled_back',
            {
                'active': SLOT[incumbent],
                'digest': journal['digest'],
                'candidate': SLOT[journal['candidate']],
                'trip_reason': self.trip_reason,
            },
        )

    @staticmethod
    def _rollback_marker(journal):
        return {'run_id': journal['run_id'], 'candidate_digest': journal['candidate_digest']}

    def _promotion_marker(self, journal):
        return {
            'active': SLOT[journal['candidate']],
            'digest': journal['candidate_digest'],
            'run_id': journal['run_id'],
        }

    def commit(self, journal):
        state = self._promotion_marker(journal)
        kube('patch', 'configmap', JOURNAL, '--type=merge', '-p', json.dumps({'data': {'promoted': json.dumps(state)}}))

    def promotion_committed(self, journal):
        data = json.loads(kube('get', 'configmap', JOURNAL, '-o', 'json'))['data']
        if 'promoted' not in data:
            return False
        if json.loads(data['promoted']) != self._promotion_marker(journal):
            raise RolloutError('promotion marker does not match this rollout')
        return True

    def _active_drain(self, backend, deadline):
        draining = compute(backend).get('connectionDraining', {}).get('drainingTimeoutSec', 0)
        if draining < MIN_LB_DRAINING_SECONDS:
            print(f'{SLOT[backend]} LB drain {draining}s < {MIN_LB_DRAINING_SECONDS}s; waiting passively', flush=True)
            return False
        if self.deployment(backend, optional=True) is not None:
            kube('delete', f'hpa/{RELEASES[backend]}', '--ignore-not-found')
            kube('scale', f'deployment/{RELEASES[backend]}', '--replicas=0')
        deadline = min(deadline, monotonic() + ACTIVE_DRAIN_SECONDS)
        while self.pods(backend):
            if monotonic() >= deadline:
                raise RolloutError(f'{SLOT[backend]} drain incomplete')
            sleep(max(0, min(30, deadline - monotonic())))
        return True

    def drain_incumbent(self, journal, deadline):
        if not self._active_drain(journal['incumbent'], deadline):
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
        self.terminal_receipt = ('promoted', receipt)


def recover(entry, metrics_token, deadline):
    journal = json.loads(entry['data']['dispatch'])
    backend = journal['candidate']
    if backend not in RELEASES or journal['incumbent'] not in RELEASES or journal['incumbent'] == backend:
        raise RolloutError('invalid recovery journal')
    image = f'gcr.io/{PROJECT}/backend@{journal["candidate_digest"]}'
    cloud = Cloud(image, journal['run_id'], metrics_token, [])
    if 'promoted' in entry['data']:
        if active_backend(compute(MAP)) != backend:
            raise RolloutError('live route does not match the committed Listen slot')
        cloud.drain_incumbent(journal, min(deadline, monotonic() + 600))
    else:
        if 'rolled_back' in entry['data']:
            if json.loads(entry['data']['rolled_back']) != cloud._rollback_marker(journal):
                raise RolloutError('rollback marker does not match this rollout')
            if active_backend(compute(MAP)) != journal['incumbent']:
                raise RolloutError('live route does not match the restored Listen slot')
        cloud.rollback(journal, deadline)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('select', 'run', 'recover'))
    parser.add_argument('--mode', choices=('deploy', 'rollback', 'weighted', 'private-env-migrate'), default='deploy')
    parser.add_argument('--argv-file', type=Path)
    args = parser.parse_args()
    metrics_token = os.environ.get('MONITOR_GRAFANA_VIEWER_TOKEN')

    if args.operation == 'select':
        journal = kube('get', 'configmap', JOURNAL, '--ignore-not-found', '-o', 'json')
        if journal.strip():
            entry = json.loads(journal)
            if args.mode not in ('deploy', 'weighted') or 'rolled_back' not in entry['data']:
                raise RolloutError('unfinished weighted Listen rollout requires recovery')
            recover(entry, metrics_token, float(os.environ['LISTEN_JOB_DEADLINE']))
        print(select_release(args.mode, os.environ.get('LISTEN_CANARY_ENABLED'), compute(MAP)))
    elif args.operation == 'recover':
        entry = json.loads(kube('get', 'configmap', JOURNAL, '-o', 'json'))
        recover(entry, metrics_token, float(os.environ['LISTEN_JOB_DEADLINE']))
    else:
        if os.environ.get('LISTEN_CANARY_ENABLED') != 'true':
            raise RolloutError('weighted Listen mode is disabled')
        argv = args.argv_file.read_text().splitlines()
        image = os.environ['LISTEN_WEIGHTED_IMAGE']
        run_id = os.environ['GITHUB_RUN_ID']
        cloud = Cloud(image, run_id, metrics_token, argv)
        rollback_deadline = float(os.environ['LISTEN_JOB_DEADLINE'])
        # Leave time to restore the route if the forward budget runs out.
        deadline = min(monotonic() + 300 * 60, rollback_deadline - 5 * 60)
        admission = Admission(
            os.environ['GITHUB_SHA'],
            run_id,
            os.environ['GITHUB_RUN_ATTEMPT'],
            os.environ['LISTEN_CANARY_DECISION_BUCKET'],
            cloud.consume_admission,
        )
        try:
            run(cloud, admission, deadline=deadline, rollback_deadline=rollback_deadline)
        finally:
            outcome, details = cloud.terminal_receipt or ('unverified', {})
            admission.receipt(Path(os.environ['RUNNER_TEMP']) / 'listen-canary-receipt.json', outcome, details)


if __name__ == '__main__':
    main()
