"""Read exact serving membership and mutate only the journaled Pusher route."""

from dataclasses import dataclass
import json
import subprocess
from typing import Protocol
from urllib.parse import urlencode

from scripts.pusher_canary_evidence import DNS_LABEL
from scripts.pusher_canary_routes import RouteIdentity, RouteSnapshot
from scripts.pusher_canary_transaction import Journal, restore


@dataclass(frozen=True)
class Kubectl:
    context: str
    namespace: str

    def __post_init__(self):
        if not self.context or not DNS_LABEL.fullmatch(self.namespace):
            raise ValueError('explicit cluster context and namespace are required')

    def __call__(self, *arguments: str):
        output = subprocess.run(
            ('kubectl', '--context', self.context, '--namespace', self.namespace, '--request-timeout=15s', *arguments),
            capture_output=True,
            check=True,
            text=True,
            timeout=20,
        )
        return json.loads(output.stdout)

    def read(self, identity: RouteIdentity) -> RouteSnapshot:
        self.check_route(identity)
        return RouteSnapshot.read(self('get', 'configmap', identity.name, '-o', 'json'), identity)

    def patch(self, identity: RouteIdentity, operations: list[dict]) -> None:
        self.check_route(identity)
        self('patch', 'configmap', identity.name, '--type=json', '--patch', json.dumps(operations), '-o', 'json')

    def check_route(self, identity: RouteIdentity):
        if identity.namespace != self.namespace or not DNS_LABEL.fullmatch(identity.name):
            raise ValueError('Pusher route is outside the selected namespace')

    def pod_proxy(self, pod: str, path: str, arguments: dict | None = None):
        if not DNS_LABEL.fullmatch(pod) or path not in {'readyz', 'rollout/cohorts'}:
            raise ValueError('unsupported Pusher gateway readback')
        query = '?' + urlencode(arguments) if arguments else ''
        return self('get', '--raw', f'/api/v1/namespaces/{self.namespace}/pods/{pod}:8080/proxy/{path}{query}')


class Get(Protocol):
    def __call__(self, *arguments: str) -> dict: ...


def owner_uid(obj: dict, kind: str) -> str | None:
    owners = [
        ref['uid']
        for ref in obj['metadata'].get('ownerReferences', [])
        if ref['kind'] == kind and ref.get('controller') is True
    ]
    if len(owners) == 1:
        return owners[0]
    return None


def control_ready(pod: dict) -> bool:
    return not pod['metadata'].get('deletionTimestamp') and any(
        condition['type'] == 'Ready' and condition['status'] == 'True'
        for condition in pod['status'].get('conditions', [])
    )


def serving_pods(get: Get, deployment: dict, service: str) -> dict[str, dict]:
    """Bind exact EndpointSlice pod names and UIDs to the current deployment."""
    slices = get('get', 'endpointslices', '-l', f'kubernetes.io/service-name={service}', '-o', 'json')['items']
    endpoint_members = {}
    for resource in slices:
        for endpoint in resource['endpoints']:
            if endpoint.get('conditions', {}).get('ready') is not True:
                continue
            target = endpoint['targetRef']
            if target['kind'] != 'Pod' or target['namespace'] != deployment['metadata']['namespace']:
                raise ValueError('service has a ready endpoint outside its namespace or pod inventory')
            key = target['uid']
            if key in endpoint_members and endpoint_members[key] != target['name']:
                raise ValueError('Pusher endpoint membership is inconsistent')
            endpoint_members[key] = target['name']
    rs_uids = {
        resource['metadata']['uid']
        for resource in get('get', 'replicasets', '-o', 'json')['items']
        if owner_uid(resource, 'Deployment') == deployment['metadata']['uid']
    }
    pods = {
        resource['metadata']['uid']: resource
        for resource in get('get', 'pods', '-o', 'json')['items']
        if owner_uid(resource, 'ReplicaSet') in rs_uids and control_ready(resource)
    }
    if not endpoint_members or endpoint_members != {uid: pod['metadata']['name'] for uid, pod in pods.items()}:
        raise ValueError('Pusher Service endpoints differ from the exact ready deployment pod set')
    return pods


def verify_listen_cutover(get: Get, deployment: str, expected_url: str) -> frozenset[str]:
    """Refuse a partial Listen roll or a reactivated direct-route Listen workload."""
    live = get('get', 'deployment', deployment, '-o', 'json')
    generation = live['metadata']['generation']
    status = live['status']
    replicas = live['spec']['replicas']
    if (
        replicas < 1
        or generation != status.get('observedGeneration')
        or any(
            status.get(key) != replicas for key in ('updatedReplicas', 'readyReplicas', 'availableReplicas', 'replicas')
        )
    ):
        raise ValueError('Listen is still rolling or lacks ready replicas')
    pods = serving_pods(get, live, deployment)
    if len(pods) != replicas:
        raise ValueError('Listen Service lacks the complete ready fleet')
    for pod in pods.values():
        urls = [
            entry
            for container in pod['spec']['containers']
            for entry in container.get('env', [])
            if entry['name'] == 'HOSTED_PUSHER_API_URL'
        ]
        if urls != [{'name': 'HOSTED_PUSHER_API_URL', 'value': expected_url}]:
            raise ValueError('a serving Listen pod lacks the reviewed Pusher gateway URL')

    for workload in get('get', 'deployments', '-o', 'json')['items']:
        name = workload['metadata']['name']
        if workload['metadata']['uid'] == live['metadata']['uid'] or not name.startswith(deployment + '-'):
            continue
        if workload['spec'].get('replicas', 1) != 0 or workload.get('status', {}).get('replicas', 0) != 0:
            raise ValueError(f'additional Listen deployment must be at zero: {name}')
    return frozenset(pods)


def cancelled_route(cluster: Kubectl, journal: Journal) -> RouteSnapshot:
    """Restore the exact route after interruption using the original journal."""
    return restore(cluster, journal)
