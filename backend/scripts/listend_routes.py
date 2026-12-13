"""Offline URL-map patch planner for the listend relay. Never calls the cloud."""

import argparse
from copy import deepcopy
from ipaddress import ip_network
import json
from pathlib import Path
import re
import time

from scripts.listen_canary_routes import BACKEND_ROOT, INCUMBENT, SECOND_SLOT, active_backend, listen_rule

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
    rule = listen_rule(before, matchers)
    if rule['paths'].count(PATH) != 1:
        raise ValueError('ambiguous listen route')
    rules = next(matcher['pathRules'] for matcher in matchers if any(r is rule for r in matcher.get('pathRules', [])))
    relay = deepcopy(rule)
    rule['paths'].remove(PATH)
    relay['paths'] = [PATH]
    del relay['service']
    relay.setdefault('routeAction', {})['weightedBackendServices'] = [
        {'backendService': incumbent, 'weight': 100 - share},
        {'backendService': BACKEND_ROOT + backend, 'weight': share},
    ]
    rules.append(relay)
    return {'fingerprint': before['fingerprint'], 'pathMatchers': matchers}


def inverse(before: dict, route: dict, receiver: dict, live: dict) -> dict:
    """Recompute from the saved admission inputs. Never overwrite a concurrent route change."""
    expected = install(before, route, receiver)
    if (
        live['name'] != before['name']
        or live['hostRules'] != before['hostRules']
        or live['pathMatchers'] != expected['pathMatchers']
        or not isinstance(live['fingerprint'], str)
        or not live['fingerprint']
        or live['fingerprint'] == before['fingerprint']
    ):
        raise ValueError('live URL map does not match the admitted relay route')
    return {'fingerprint': live['fingerprint'], 'pathMatchers': before['pathMatchers']}


def drained(before: dict, evidence: dict, now: int) -> dict:
    """Require the restored route, a complete relay inventory and fresh post-restore scrapes."""
    restored = evidence['restored']
    if (
        any(restored[key] != before[key] for key in ('name', 'hostRules', 'pathMatchers'))
        or not isinstance(restored['fingerprint'], str)
        or not restored['fingerprint']
        or restored['fingerprint'] == before['fingerprint']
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('admission', type=Path, help='saved JSON with before, route and receiver')
    operation = parser.add_mutually_exclusive_group()
    operation.add_argument('--inverse', type=Path, help='fresh post-install URL map snapshot')
    operation.add_argument('--drained', type=Path, help='fresh JSON with restored, pods and active')
    args = parser.parse_args()
    try:
        saved = json.loads(args.admission.read_text())
        inputs = saved['before'], saved['route'], saved['receiver']
        if args.drained:
            evidence = json.loads(args.drained.read_text())
            patch = drained(saved['before'], evidence, int(time.time()))
        elif args.inverse:
            patch = inverse(*inputs, json.loads(args.inverse.read_text()))
        else:
            patch = install(*inputs)
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(patch, sort_keys=True))


if __name__ == '__main__':
    main()
