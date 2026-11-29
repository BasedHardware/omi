"""Run or restore the weighted rehearsal on the existing development WIF job."""

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import time

import yaml

from scripts.pusher_canary_cluster import Kubectl
from scripts.pusher_canary_dispatch import dispatch
from scripts.pusher_canary_guard import CUSTODY_COUNTERS
from scripts.pusher_canary_live import LivePlatform, Prometheus, Workload
from scripts.pusher_canary_routes import RouteIdentity, RouteSnapshot
from scripts.pusher_canary_transaction import Journal, restore, route_receipt

DEVELOPMENT = 'dev-omi-backend'
SLOTS = {'a': 'dev-omi-pusher', 'b': 'dev-omi-pusher-slot-b'}
GATEWAY = 'dev-omi-pusher-ws-gateway'
ROUTE = 'dev-omi-pusher-weighted-route'
LISTEN = 'dev-omi-backend-listen'
WORKFLOW_REF = 'BasedHardware/omi/.github/workflows/gcp_backend_pusher.yml@refs/heads/main'
VALUES = Path(__file__).resolve().parents[1] / 'charts/pusher/dev_omi_pusher_values.yaml'


def setup():
    if (
        os.environ.get('GITHUB_WORKFLOW_REF') != WORKFLOW_REF
        or os.environ.get('GITHUB_RUN_ATTEMPT') != '1'
        or os.environ.get('GITHUB_ACTIONS') != 'true'
    ):
        raise ValueError('Pusher rehearsal requires the first protected main development dispatch')
    context = subprocess.run(
        ('kubectl', 'config', 'current-context'), capture_output=True, check=True, text=True, timeout=10
    ).stdout.strip()
    if not context.startswith('gke_based-hardware-dev_'):
        raise ValueError('Pusher rehearsal requires the development GKE context')
    return Kubectl(context, DEVELOPMENT)


def platform_for(cluster: Kubectl, policy: dict, *, force_trip: bool = False) -> LivePlatform:
    slots = {}
    for slot, name in SLOTS.items():
        deployment = cluster('get', 'deployment', name, '-o', 'json')
        containers = deployment['spec']['template']['spec']['containers']
        images = [item['image'] for item in containers if item['name'] == 'pusher']
        if len(images) != 1:
            raise ValueError('Pusher rehearsal slot does not have one Pusher image')
        slots[slot] = Workload(name, images[0], policy['readyFloor'])
    prometheus = Prometheus(cluster, 'dev-omi-monitoring', 'dev-kube-prometheus-stack-prometheus')
    platform_type = ForcedTrip if force_trip else LivePlatform
    return platform_type(cluster, prometheus, slots, GATEWAY, LISTEN)


class ForcedTrip(LivePlatform):
    injected_failure: str | None = None

    def collect(self, snapshot, start, deadline):
        evidence = super().collect(snapshot, start, deadline)
        last = evidence.minutes[-1]
        pod = last.candidate[0]
        simulated = replace(pod, custody_deltas=dict.fromkeys(CUSTODY_COUNTERS, 1))
        self.injected_failure = f'custody or queue drop on {pod.uid}'
        return replace(
            evidence, minutes=(*evidence.minutes[:-1], replace(last, candidate=(simulated, *last.candidate[1:])))
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('run', 'trip', 'restore'))
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args()
    cluster = setup()
    policy = yaml.safe_load(VALUES.read_text())['weightedRehearsal']
    args.output_dir.mkdir(parents=True, exist_ok=True)
    journal_path = args.output_dir / 'journal.json'
    receipt_path = args.output_dir / 'receipt.jsonl'

    def record(event):
        with receipt_path.open('a') as output:
            print(json.dumps({'development_rehearsal': True, 'forced_trip': args.mode == 'trip', **event}), file=output)

    if args.mode == 'restore':
        if not journal_path.exists():
            return
        journal = Journal.read(journal_path)
        # Restore the route before potentially failing to read workload metadata.
        restored = restore(cluster, journal)
        platform_for(cluster, policy).acknowledge(restored)
        record({'stage': 'cancel-or-failure-restore', 'route': route_receipt(restored), 'verdict': 'RESTORED'})
        return
    if policy['enabled'] is not True:
        raise ValueError('weighted rehearsal is dark in the reviewed development values')
    platform = platform_for(cluster, policy, force_trip=args.mode == 'trip')
    config = cluster('get', 'configmap', ROUTE, '-o', 'json')
    saved = RouteSnapshot.read(config, RouteIdentity(DEVELOPMENT, ROUTE, config['metadata']['uid']))
    journal = Journal(
        os.environ['GITHUB_RUN_ID'], saved, platform.workload_identity(platform.slots[saved.route.stable])
    )
    try:
        dispatch(
            platform,
            journal,
            journal_path,
            int(os.environ['PUSHER_WEIGHTED_JOB_STARTED']),
            lambda: int(time.time()),
            time.sleep,
            record,
            attempts_floor=policy['attemptsFloor'],
        )
    except ValueError as error:
        if not isinstance(platform, ForcedTrip) or str(error) != platform.injected_failure:
            raise
        restored = restore(platform, journal)
        platform.acknowledge(restored)
        record({'stage': 'forced-trip', 'route': route_receipt(restored), 'verdict': 'RESTORED'})
    else:
        if isinstance(platform, ForcedTrip):
            raise ValueError('development forced trip did not exercise the restore path')


if __name__ == '__main__':
    main()
