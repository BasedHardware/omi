"""Join Kubernetes route acknowledgments and Prometheus to the Pusher dispatch guard."""

from dataclasses import dataclass
from hashlib import sha256
import json
import math
import re
import subprocess
import time
from urllib.parse import urlencode

from scripts.canary_statistics import Population
from scripts.pusher_canary_cluster import Kubectl, serving_pods, verify_listen_cutover
from scripts.pusher_canary_evidence import Pod, gateway_populations, pod_minutes
from scripts.pusher_canary_guard import OUTCOME_SETTLEMENT_SECONDS, StageEvidence, safety_failure
from scripts.pusher_canary_routes import RouteSnapshot
from scripts.pusher_canary_transaction import DIGEST_IMAGE, Incumbent, Journal
from scripts.pusher_release_receipt import validate_live_identity


@dataclass(frozen=True)
class Workload:
    name: str
    image: str
    ready_floor: int

    def __post_init__(self):
        if not DIGEST_IMAGE.fullmatch(self.image) or type(self.ready_floor) is not int or self.ready_floor < 1:
            raise ValueError('Pusher slot requires an immutable digest and a positive ready floor')


def memory_bytes(quantity: str) -> int:
    match = re.fullmatch(r'([0-9]+)(Ki|Mi|Gi)?', quantity)
    if not match:
        raise ValueError('expected an integral Pusher pod memory limit')
    value, suffix = match.groups()
    return int(value) * {None: 1, 'Ki': 1024, 'Mi': 1024**2, 'Gi': 1024**3}[suffix]


def slot_pods(cluster: Kubectl, workload: Workload) -> dict[str, Pod]:
    deployment = cluster('get', 'deployment', workload.name, '-o', 'json')
    repository, _, digest = workload.image.partition('@')
    pods = serving_pods(cluster, deployment, workload.name)
    validate_live_identity(
        deployment,
        {'items': list(pods.values())},
        namespace=cluster.namespace,
        repository=repository,
        digest=digest,
        expected_deployment_name=workload.name,
    )
    if len(pods) < workload.ready_floor:
        raise ValueError('Pusher slot ready capacity is below its admitted floor')
    members = {}
    for uid, pod in pods.items():
        limit = sum(memory_bytes(item['resources']['limits']['memory']) for item in pod['spec']['containers'])
        members[uid] = Pod(pod['metadata']['name'], uid, limit)
    return members


class Prometheus:
    def __init__(self, cluster: Kubectl, namespace: str, service: str):
        self.cluster = cluster
        self.proxy = f'/api/v1/namespaces/{namespace}/services/http:{service}:9090/proxy/api/v1'

    def query_range(self, expression: str, start: int, end: int, step: int) -> dict:
        args = urlencode({'query': expression, 'start': start, 'end': end, 'step': step})
        return self.cluster('get', '--raw', f'{self.proxy}/query_range?{args}')

    def query_value(self, query: str) -> float:
        args = urlencode({'query': query})
        response = self.cluster('get', '--raw', f'{self.proxy}/query?{args}')
        result = response['data']['result']
        if response['status'] != 'success' or response.get('warnings') or len(result) != 1:
            raise ValueError('Prometheus did not return an unambiguous Pusher reading')
        timestamp, raw = result[0]['value']
        value = float(raw)
        if not math.isfinite(value) or value < 0 or not 0 <= time.time() - timestamp <= 60:
            raise ValueError('Prometheus Pusher reading is stale or invalid')
        return value


class LivePlatform:
    def __init__(
        self,
        cluster: Kubectl,
        prometheus: Prometheus,
        slots: dict[str, Workload],
        gateway: str,
        listen: str,
    ):
        self.cluster = cluster
        self.prometheus = prometheus
        self.slots = slots
        self.gateway = gateway
        self.listen = listen
        self.key = None
        self.members: dict[str, dict[str, Pod]] = {}
        self.gateways: dict[str, str] = {}

    def read(self, identity):
        return self.cluster.read(identity)

    def patch(self, identity, operations):
        self.cluster.patch(identity, operations)

    def workload_identity(self, workload: Workload) -> Incumbent:
        deployment = self.cluster('get', 'deployment', workload.name, '-o', 'json')
        metadata = deployment['metadata']
        annotations = metadata['annotations']
        release = annotations['meta.helm.sh/release-name']
        if annotations['meta.helm.sh/release-namespace'] != self.cluster.namespace:
            raise ValueError('Pusher Helm release namespace is outside the dispatch')
        revision = subprocess.run(
            (
                'helm',
                'status',
                release,
                '--kube-context',
                self.cluster.context,
                '-n',
                self.cluster.namespace,
                '-o',
                'json',
            ),
            capture_output=True,
            check=True,
            text=True,
            timeout=20,
        )
        helm = json.loads(revision.stdout)
        if helm['info']['status'] != 'deployed':
            raise ValueError('incumbent Helm release is not deployed')
        return Incumbent(
            workload.name, metadata['uid'], metadata['generation'], workload.image, release, helm['version']
        )

    def preflight(self, journal: Journal) -> float:
        cluster = self.cluster
        namespace = cluster.namespace
        verify_listen_cutover(cluster, self.listen, f'http://{self.gateway}.{namespace}.svc.cluster.local:8080')
        if self.workload_identity(self.slots[journal.saved.route.stable]) != journal.incumbent:
            raise ValueError('journaled incumbent changed during Pusher admission')
        self.acknowledge(journal.saved)
        slot_pods(cluster, self.slots[journal.saved.route.candidate])
        incumbent_pods = self.members[journal.saved.route.stable]
        names = '|'.join(sorted(pod.name for pod in incumbent_pods.values()))
        return self.prometheus.query_value(
            '60 * sum(rate(omi_journey_accepted_total{'
            f'namespace="{namespace}",job="pusher-metrics",pod=~"{names}",journey="pusher_session"'
            '}[15m]))'
        )

    def acknowledge(self, snapshot: RouteSnapshot) -> None:
        gateway = self.cluster('get', 'deployment', self.gateway, '-o', 'json')
        members = serving_pods(self.cluster, gateway, self.gateway)
        values = {uid: pod['metadata']['name'] for uid, pod in members.items()}
        if len(values) < 3 or len(values) != gateway['status'].get('replicas'):
            raise ValueError('the complete Pusher gateway fleet is not ready')
        expected_upstreams = {
            slot: f'ws://{workload.name}.{self.cluster.namespace}.svc.cluster.local:8080'
            for slot, workload in self.slots.items()
        }
        route = snapshot.route
        slot_names = (route.stable, route.candidate) if route.share else (route.stable,)
        slots = {slot: slot_pods(self.cluster, self.slots[slot]) for slot in slot_names}
        key = route.dispatch, route.stable, route.share
        if self.key == key and (self.members != slots or self.gateways != values):
            raise ValueError('serving Pusher or gateway membership changed during a stage')
        fingerprint = sha256(snapshot.encoded.encode()).hexdigest()
        until = time.monotonic() + 15
        for pod in values.values():
            while True:
                observed = self.cluster.pod_proxy(pod, 'readyz')
                if (
                    observed['resource_version'] == snapshot.version
                    and observed['fingerprint'] == fingerprint
                    and observed['upstreams'] == expected_upstreams
                    and (observed['stable'], observed['share'], observed['dispatch'], observed['lease_until'])
                    == (route.stable, route.share, route.dispatch, route.lease_until)
                ):
                    break
                if time.monotonic() >= until:
                    raise ValueError('serving gateway did not acknowledge the exact Pusher route')
                time.sleep(1)
        self.key, self.members, self.gateways = key, slots, values

    def collect(self, snapshot: RouteSnapshot, start: int, deadline: int) -> StageEvidence:
        read_at = int(time.time())
        end = (read_at - OUTCOME_SETTLEMENT_SECONDS) // 60 * 60
        if read_at >= deadline or end <= start:
            raise ValueError('Pusher evidence is outside the stage window')
        route = snapshot.route
        arms = self.members[route.stable], self.members[route.candidate]
        gateway_reports = {
            uid: self.cluster.pod_proxy(pod, 'rollout/cohorts', {'start': start, 'end': end})
            for uid, pod in self.gateways.items()
        }
        incumbent, candidate = gateway_populations(
            snapshot, start, end, read_at, frozenset(self.gateways), gateway_reports
        )
        metrics = pod_minutes(
            self.prometheus.query_range,
            self.cluster.namespace,
            tuple(arms[0].values()),
            tuple(arms[1].values()),
            start,
            end,
            (self.slots[route.stable].ready_floor, self.slots[route.candidate].ready_floor),
        )
        return StageEvidence(
            route.share,
            start,
            end,
            read_at,
            frozenset(arms[0]),
            frozenset(arms[1]),
            metrics,
            incumbent,
            candidate,
            True,
        )

    def verify_full_load(self, snapshot: RouteSnapshot) -> None:
        route = snapshot.route
        stable, replacement = self.members[route.stable], self.members[route.candidate]
        names = '|'.join(sorted(pod.name for pod in (*stable.values(), *replacement.values())))
        sockets = self.prometheus.query_value(
            f'sum(pusher_active_ws_connections{{namespace="{self.cluster.namespace}",job="pusher-metrics",pod=~"{names}"}})'
        )
        if min(len(stable), len(replacement)) * 30 * 0.8 < sockets:
            raise ValueError('Pusher slots lack full-load headroom')

    def monitor(self, snapshot: RouteSnapshot) -> None:
        route = snapshot.route
        stable, replacement = self.members[route.stable], self.members[route.candidate]
        end = (int(time.time()) - OUTCOME_SETTLEMENT_SECONDS) // 60 * 60
        start = end - 5 * 60
        metrics = pod_minutes(
            self.prometheus.query_range,
            self.cluster.namespace,
            tuple(stable.values()),
            tuple(replacement.values()),
            start,
            end,
            (self.slots[route.stable].ready_floor, self.slots[route.candidate].ready_floor),
        )
        evidence = StageEvidence(
            100,
            start,
            end,
            int(time.time()),
            frozenset(stable),
            frozenset(replacement),
            metrics,
            Population(0, 0),
            Population(0, 0),
            True,
        )
        if failure := safety_failure(evidence):
            raise ValueError(f'Pusher final monitor: {failure}')
