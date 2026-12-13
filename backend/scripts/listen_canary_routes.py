"""Build the Listen URL map patch from a read-only snapshot.

This module produces a patch document and performs no cloud writes.
Run from backend/ with python3 -m scripts.listen_canary_routes SNAPSHOT.json.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path

from scripts.listen_canary_guard import STAGES

PROJECT = 'based-hardware'
URL_MAP = 'custom-domains-49a4'
HOST = 'api.omi.me'
PATHS = frozenset(('/v3/listen', '/v4/listen', '/v4/web/listen'))
# Production's URL map serves display-only live words from the same listen
# backend in the same rule as the capture paths (patched 2026-12-04), so a
# weighted stage moves both onto the candidate build. Declared, not tolerated:
# any other path in the rule still fails closed.
DISPLAY_PATHS = frozenset(('/v4/live-words',))
RULE_PATHS = PATHS | DISPLAY_PATHS
BACKEND_ROOT = f'https://www.googleapis.com/compute/v1/projects/{PROJECT}/global/backendServices/'
INCUMBENT = BACKEND_ROOT + 'custom-domains-api-omi-me-backend-listen-49a4-be'
SECOND_SLOT = BACKEND_ROOT + 'custom-domains-api-omi-me-backend-listen-slot-b-49a4-be'
SHARES = (0, *(stage.share for stage in STAGES), 100)


def listen_rule(snapshot: dict, matchers: list[dict]) -> dict:
    if snapshot['name'] != URL_MAP or not isinstance(snapshot['fingerprint'], str) or not snapshot['fingerprint']:
        raise ValueError('expected a fingerprinted production Listen URL map')
    hosts = [rule for rule in snapshot['hostRules'] if HOST in rule['hosts']]
    if len(hosts) != 1 or hosts[0]['hosts'] != [HOST]:
        raise ValueError('expected a Listen host rule exclusive to api.omi.me')
    matched = [matcher for matcher in matchers if matcher['name'] == hosts[0]['pathMatcher']]
    if len(matched) != 1 or matched[0].get('routeRules'):
        raise ValueError('expected one path-rule matcher for the Listen host')
    rules = [rule for rule in matched[0]['pathRules'] if PATHS.intersection(rule['paths'])]
    # Select the capture rule by the identity of its paths. A separate rule that
    # carries only the declared display paths is the documented end state and is
    # left untouched (display then stays on the incumbent through a stage); an
    # undeclared path inside the capture rule still fails closed.
    if len(rules) != 1 or not PATHS <= frozenset(rules[0]['paths']):
        raise ValueError('expected one rule carrying the Listen capture paths')
    rule = rules[0]
    if frozenset(rule['paths']) - RULE_PATHS:
        raise ValueError('expected the declared Listen paths in one exclusive rule')
    if rule.get('urlRedirect'):
        raise ValueError('Listen path unexpectedly redirects')
    return rule


def plan(snapshot: dict, incumbent: str, expected_share: int, target_share: int) -> dict:
    if incumbent not in (INCUMBENT, SECOND_SLOT):
        raise ValueError('unknown incumbent backend')
    candidate = SECOND_SLOT if incumbent == INCUMBENT else INCUMBENT
    if expected_share not in SHARES or target_share not in SHARES:
        raise ValueError('share is outside the reviewed stage plan')
    if target_share and SHARES.index(target_share) != SHARES.index(expected_share) + 1:
        raise ValueError('a forward change must advance one stage')
    matchers = deepcopy(snapshot['pathMatchers'])
    rule = listen_rule(snapshot, matchers)

    def weights(share: int) -> list[dict]:
        return [
            {'backendService': backend, 'weight': weight}
            for backend, weight in ((incumbent, 100 - share), (candidate, share))
        ]

    action = rule.get('routeAction', {})
    configured_weights = action.get('weightedBackendServices')
    if expected_share in (0, 100) and configured_weights is None:
        active = incumbent if expected_share == 0 else candidate
        if rule.get('service') != active:
            raise ValueError('live single-backend route differs from expected route')
    elif 'service' in rule or configured_weights not in (weights(expected_share), weights(expected_share)[::-1]):
        raise ValueError('live weighted route differs from expected stage')

    # Preserve unrelated matchers and all non-weight fields in the Listen rule.
    if target_share in (0, 100):
        rule['service'] = incumbent if target_share == 0 else candidate
        action.pop('weightedBackendServices', None)
        if not action:
            rule.pop('routeAction', None)
    else:
        rule.pop('service', None)
        rule.setdefault('routeAction', {})['weightedBackendServices'] = weights(target_share)
    return {'fingerprint': snapshot['fingerprint'], 'pathMatchers': matchers}


def active_backend(snapshot: dict) -> str:
    """Resolve a stable Listen route after verifying every Listen path."""
    rule = listen_rule(snapshot, snapshot['pathMatchers'])
    backend = rule.get('service')
    action = rule.get('routeAction', {})
    if backend not in (INCUMBENT, SECOND_SLOT) or not isinstance(action, dict) or 'weightedBackendServices' in action:
        raise ValueError('Listen route is split or does not match the reviewed rule')
    return backend


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('--incumbent', choices=('a', 'b'), required=True)
    parser.add_argument('--from-share', type=int, required=True)
    parser.add_argument('--to-share', type=int, required=True)
    args = parser.parse_args()
    try:
        patch = plan(
            json.loads(args.snapshot.read_text()),
            INCUMBENT if args.incumbent == 'a' else SECOND_SLOT,
            args.from_share,
            args.to_share,
        )
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(patch, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
