"""Offline listend URL-map planner with a separate read-only drain check."""

import argparse
from copy import deepcopy
from ipaddress import ip_network
import json
from pathlib import Path
import re
import subprocess
import time

from prometheus_client.parser import text_string_to_metric_families

from scripts.listen_canary_routes import (
    BACKEND_ROOT,
    INCUMBENT,
    SECOND_SLOT,
    URL_MAP,
    active_backend,
    listen_rules,
    listen_tests,
)

PATH = '/v4/listen'


def networks(values: list[str]) -> set:
    if not isinstance(values, list) or not values:
        raise ValueError('missing pod networks')
    result = {ip_network(value, strict=True) for value in values if isinstance(value, str) and '/' in value}
    if len(result) != len(values) or any(network.prefixlen == 0 for network in result):
        raise ValueError('unexpected or duplicate pod network')
    return result


def install(before: dict, route: dict, receiver: dict) -> dict:
    """Split only /v4/listen. In particular, the relay does not implement /v3/listen."""
    share = route['canaryPercent']
    if type(share) is not int or not 1 <= share <= 100:
        raise ValueError('a dark chart cannot authorize a route')
    backend = route['backendService']
    if (
        'listend' not in backend.split('-')
        or not re.fullmatch(r'[a-z]([-a-z0-9]{0,61}[a-z0-9])?', backend)
        or BACKEND_ROOT + backend
        in (
            INCUMBENT,
            SECOND_SLOT,
        )
    ):
        raise ValueError('expected a distinct relay backend')
    trusted = receiver['LISTEN_EDGE_TRUSTED_CIDRS'].replace(',', ' ').split()
    if receiver.get('LISTEN_EDGE_ENABLED', '1').lower() not in ('true', '1') or not (
        networks(route['podCIDRs']) == networks(route['receiverTrustedCIDRs']) == networks(trusted)
    ):
        raise ValueError('receiver does not admit exactly the relay pod networks')
    incumbent = active_backend(before)
    matchers = deepcopy(before['pathMatchers'])
    listen = listen_rules(before, matchers)
    # A route-rule matcher (SCA-9172) already gives /v4/listen a rule of its own.
    relays = [rule for rule in listen if rule.get('matchRules') == [{'fullPathMatch': PATH}]]
    if relays:
        (relay,) = relays
    else:
        rule = listen[0]
        if rule['paths'].count(PATH) != 1:
            raise ValueError('ambiguous listen route')
        rules = next(
            matcher['pathRules'] for matcher in matchers if any(r is rule for r in matcher.get('pathRules', []))
        )
        relay = deepcopy(rule)
        rule['paths'].remove(PATH)
        relay['paths'] = [PATH]
        rules.append(relay)
    if share == 100:
        # As in the Listen planner, restore a single-service route and its URL-map test.
        relay['service'] = BACKEND_ROOT + backend
    else:
        del relay['service']
        relay.setdefault('routeAction', {})['weightedBackendServices'] = [
            {'backendService': incumbent, 'weight': 100 - share},
            {'backendService': BACKEND_ROOT + backend, 'weight': share},
        ]
    patch = {'fingerprint': before['fingerprint'], 'pathMatchers': matchers}
    if 'tests' in before:
        patch['tests'] = listen_tests(before, matchers)
    return patch


def verify_live(before: dict, route: dict, receiver: dict, live: dict) -> None:
    """Recompute from the saved admission inputs. Never overwrite a concurrent route change."""
    expected = install(before, route, receiver)
    if (
        live['name'] != before['name']
        or live['hostRules'] != before['hostRules']
        or live['pathMatchers'] != expected['pathMatchers']
        or live.get('tests') != expected.get('tests')
        or not isinstance(live['fingerprint'], str)
        or not live['fingerprint']
        or live['fingerprint'] == before['fingerprint']
    ):
        raise ValueError('live URL map does not match the admitted relay route')


def advance(before: dict, route: dict, receiver: dict, live: dict) -> dict:
    """Plan one promotion using the target chart intent and the original unsplit map."""
    previous = {25: 1, 100: 25}.get(route['canaryPercent'])
    if previous is None:
        raise ValueError('expected a relay promotion to 25 or 100 percent')
    verify_live(before, {**route, 'canaryPercent': previous}, receiver, live)
    return {**install(before, route, receiver), 'fingerprint': live['fingerprint']}


def inverse(before: dict, route: dict, receiver: dict, live: dict) -> dict:
    verify_live(before, route, receiver, live)
    patch = {'fingerprint': live['fingerprint'], 'pathMatchers': before['pathMatchers']}
    if 'tests' in before:
        patch['tests'] = before['tests']
    return patch


def drained(before: dict, evidence: dict, now: int) -> dict:
    """Require the restored route, a complete relay inventory and fresh post-restore scrapes."""
    restored = evidence['restored']
    if (
        any(restored[key] != before[key] for key in ('name', 'hostRules', 'pathMatchers'))
        or not isinstance(restored['fingerprint'], str)
        or not restored['fingerprint']
    ):
        raise ValueError('route restoration is unverified')

    # Two 15s PodMonitoring intervals. Reject future, partial and pre-restore observations.
    readback, observed = evidence['restoredAt'], evidence['inventoryAt']
    if type(readback) is not int or type(observed) is not int or not now - 30 <= readback <= observed <= now:
        raise ValueError('stale route or pod inventory')
    deployment, pods = evidence['deployment'], evidence['pods']
    meta, status = deployment['metadata'], deployment['status']
    release = 'prod-omi-listend'
    namespace = 'prod-omi-backend'
    if (
        meta['name'] != release
        or meta['namespace'] != namespace
        or meta['generation'] != status['observedGeneration']
        or not pods['metadata']['resourceVersion']
        or pods['metadata'].get('continue')
        or not pods['items']
        or len(pods['items']) != status['replicas']
        or status['replicas'] != deployment['spec']['replicas']
        or status['replicas'] != status['updatedReplicas']
    ):
        raise ValueError('incomplete or changing relay inventory')
    uids = set()
    for pod in pods['items']:
        metadata = pod['metadata']
        if (
            metadata['namespace'] != namespace
            or metadata['labels']['app.kubernetes.io/instance'] != release
            or metadata['labels']['app.kubernetes.io/name'] != 'listend'
            or not metadata['uid']
            or metadata['uid'] in uids
            or metadata.get('deletionTimestamp')
        ):
            raise ValueError('unexpected relay pod')
        uids.add(metadata['uid'])
    if set(evidence['active']) != uids:
        raise ValueError('incomplete relay scrape')
    for sample in evidence['active'].values():
        if (
            type(sample['at']) is not int
            or not observed <= sample['at'] <= now
            or type(sample['count']) is not int
            or sample['count'] != 0
        ):
            raise ValueError('stale or active session sample')
    return {
        'drained': True,
        'fingerprint': restored['fingerprint'],
        'podResourceVersion': pods['metadata']['resourceVersion'],
    }


def check_drain(before: dict) -> dict:
    """Read the route and every relay pod directly. Saved zero counts cannot authorize removal."""
    kubectl = ['kubectl', '--context=gke_based-hardware_us-central1_prod-omi-gke', 'get', '--raw']
    root = '/api/v1/namespaces/prod-omi-backend/pods'
    selector = '?labelSelector=app.kubernetes.io%2Finstance%3Dprod-omi-listend'
    url_map = [
        'gcloud',
        'compute',
        'url-maps',
        'describe',
        URL_MAP,
        '--global',
        '--project=based-hardware',
        '--format=json',
    ]

    def read(command: list[str]) -> str:
        return subprocess.check_output(command, text=True, timeout=10)

    def inventory() -> dict:
        return json.loads(read([*kubectl, root + selector]))

    started = int(time.time())
    restored = json.loads(read(url_map))
    if active_backend(restored) != active_backend(before):
        raise ValueError('unexpected restored backend')
    deployment = json.loads(read([*kubectl, '/apis/apps/v1/namespaces/prod-omi-backend/deployments/prod-omi-listend']))
    pods = inventory()
    observed = int(time.time())
    samples = {}
    for pod in pods['items']:
        meta = pod['metadata']
        metrics = read([*kubectl, f"{root}/{meta['name']}:8080/proxy/metrics"])
        counts = [
            sample.value
            for family in text_string_to_metric_families(metrics)
            for sample in family.samples
            if sample.name == 'omi_listend_active_sessions'
        ]
        if not counts or any(count != 0 for count in counts):
            raise ValueError('missing or nonzero relay gauge')
        samples[meta['uid']] = {'at': int(time.time()), 'count': 0}

    latest = inventory()
    if latest['metadata'].get('continue') or {pod['metadata']['uid'] for pod in latest['items']} != set(samples):
        raise ValueError('relay inventory changed during scrape')
    if json.loads(read(url_map))['fingerprint'] != restored['fingerprint']:
        raise ValueError('route changed during scrape')
    evidence = {
        'restored': restored,
        'restoredAt': started,
        'inventoryAt': observed,
        'deployment': deployment,
        'pods': pods,
        'active': samples,
    }
    return drained(before, evidence, int(time.time()))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('admission', type=Path, help='saved JSON with before, route and receiver')
    operation = parser.add_mutually_exclusive_group()
    operation.add_argument('--advance', type=Path, help='fresh URL map at the preceding relay share')
    operation.add_argument('--inverse', type=Path, help='fresh post-install URL map snapshot')
    operation.add_argument('--drained', action='store_true', help='read production URL map, relay pods and gauges')
    args = parser.parse_args()
    try:
        saved = json.loads(args.admission.read_text())
        inputs = saved['before'], saved['route'], saved['receiver']
        if args.drained:
            patch = check_drain(saved['before'])
        elif args.advance:
            patch = advance(*inputs, json.loads(args.advance.read_text()))
        elif args.inverse:
            patch = inverse(*inputs, json.loads(args.inverse.read_text()))
        else:
            if saved['route']['canaryPercent'] != 1:
                raise ValueError('start at 1 percent or supply --advance with the current map')
            patch = install(*inputs)
    except (AttributeError, KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError) as error:
        parser.error(str(error))
    print(json.dumps(patch, sort_keys=True))


if __name__ == '__main__':
    main()
