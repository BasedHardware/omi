"""Build the api.omi.me URL-map patch that moves receipt long-polls off `backend`.

This module produces a patch document and performs no cloud writes.
Run from backend/ with python3 -m scripts.receipts_wait_route SNAPSHOT.json --from-share 0 --to-share 10.
Runbook: docs/runbooks/receipts-wait-route.md.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path

PROJECT = 'based-hardware'
URL_MAP = 'custom-domains-49a4'
HOST = 'api.omi.me'
PATH = '/v2/sync-local-files/receipts/wait'
BACKEND_ROOT = f'https://www.googleapis.com/compute/v1/projects/{PROJECT}/global/backendServices/'
INCUMBENT = BACKEND_ROOT + 'custom-domains-api-omi-me-backend-49a4-be'
# Serverless NEG on Cloud Run backend-integration, behind the API Cloud Armor policy.
TARGET = BACKEND_ROOT + 'custom-domains-api-omi-me-receipts-49a4-be'
SHARES = (0, 10, 100)


def _weights(share: int) -> list[dict]:
    return [{'backendService': INCUMBENT, 'weight': 100 - share}, {'backendService': TARGET, 'weight': share}]


def _rule(share: int) -> dict:
    if share == 100:
        return {'paths': [PATH], 'service': TARGET}
    return {'paths': [PATH], 'routeAction': {'weightedBackendServices': _weights(share)}}


def _matcher(snapshot: dict) -> dict:
    if snapshot['name'] != URL_MAP or not isinstance(snapshot['fingerprint'], str) or not snapshot['fingerprint']:
        raise ValueError('expected a fingerprinted production URL map')
    hosts = [rule for rule in snapshot['hostRules'] if HOST in rule['hosts']]
    if len(hosts) != 1 or hosts[0]['hosts'] != [HOST]:
        raise ValueError('expected a host rule exclusive to api.omi.me')
    matched = [m for m in snapshot['pathMatchers'] if m['name'] == hosts[0]['pathMatcher']]
    if len(matched) != 1 or matched[0].get('routeRules'):
        raise ValueError('expected one path-rule matcher for api.omi.me')
    return matched[0]


def current_share(snapshot: dict) -> int:
    matcher = _matcher(snapshot)
    rules = [rule for rule in matcher['pathRules'] if PATH in rule['paths']]
    if not rules:
        catch_all = [rule for rule in matcher['pathRules'] if '/*' in rule['paths']]
        incumbent = catch_all[0]['service'] if catch_all else matcher['defaultService']
        if incumbent != INCUMBENT:
            raise ValueError('receipt waits do not fall through to the backend incumbent')
        return 0
    for share in SHARES[1:]:
        if rules == [_rule(share)]:
            return share
    raise ValueError('live receipt-wait rule differs from every reviewed stage')


def plan(snapshot: dict, from_share: int, to_share: int) -> dict:
    if from_share not in SHARES or to_share not in SHARES:
        raise ValueError('share is outside the reviewed stage plan')
    if to_share > from_share and SHARES.index(to_share) != SHARES.index(from_share) + 1:
        raise ValueError('a forward change must advance one stage')
    if current_share(snapshot) != from_share:
        raise ValueError('live route differs from the expected stage')
    matchers = deepcopy(snapshot['pathMatchers'])
    matcher = _matcher({**snapshot, 'pathMatchers': matchers})
    matcher['pathRules'] = [rule for rule in matcher['pathRules'] if PATH not in rule['paths']]
    if to_share:
        matcher['pathRules'].append(_rule(to_share))
    return {'fingerprint': snapshot['fingerprint'], 'pathMatchers': matchers}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('--from-share', type=int, required=True)
    parser.add_argument('--to-share', type=int, required=True)
    args = parser.parse_args()
    try:
        patch = plan(json.loads(args.snapshot.read_text()), args.from_share, args.to_share)
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(patch, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
