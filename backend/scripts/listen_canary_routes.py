"""Build the Listen URL map patch from a read-only snapshot.

This module produces a patch document and performs no cloud writes.
Run from backend/ with python3 -m scripts.listen_canary_routes SNAPSHOT.json.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
import re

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


def listen_rules(snapshot: dict, matchers: list[dict], *, allow_listend=False) -> list[dict]:
    """The rules that carry the Listen paths: the one path rule, or one route rule per path.

    A route-rule matcher (SCA-9172) holds one rule per former path, exact paths as
    `fullPathMatch`. The same checks apply: every capture path, only declared paths, and
    every Listen rule routed alike, so a split moves them together.
    """
    if snapshot['name'] != URL_MAP or not isinstance(snapshot['fingerprint'], str) or not snapshot['fingerprint']:
        raise ValueError('expected a fingerprinted production Listen URL map')
    hosts = [rule for rule in snapshot['hostRules'] if HOST in rule['hosts']]
    if len(hosts) != 1 or hosts[0]['hosts'] != [HOST]:
        raise ValueError('expected a Listen host rule exclusive to api.omi.me')
    matched = [matcher for matcher in matchers if matcher['name'] == hosts[0]['pathMatcher']]
    if len(matched) != 1 or (matched[0].get('routeRules') and matched[0].get('pathRules')):
        raise ValueError('expected one path-rule matcher for the Listen host')
    if matched[0].get('routeRules'):
        return _listen_route_rules(matched[0]['routeRules'], allow_listend=allow_listend)
    rules = [rule for rule in matched[0]['pathRules'] if PATHS.intersection(rule['paths'])]
    if len(rules) != 1 or not PATHS <= frozenset(rules[0]['paths']):
        raise ValueError('expected one rule carrying the Listen capture paths')
    rule = rules[0]
    if any(other is not rule and DISPLAY_PATHS.intersection(other['paths']) for other in matched[0]['pathRules']):
        raise ValueError('a separate Listen display route cannot be drained safely')
    if frozenset(rule['paths']) - RULE_PATHS:
        raise ValueError('expected the declared Listen paths in one exclusive rule')
    if rule.get('urlRedirect'):
        raise ValueError('Listen path unexpectedly redirects')
    return [rule]


def _reaches(match: dict, path: str) -> bool:
    return match.get('fullPathMatch') == path or ('prefixMatch' in match and path.startswith(match['prefixMatch']))


def _listen_route_rules(route_rules: list[dict], *, allow_listend=False) -> list[dict]:
    def routing(rule: dict) -> dict:
        return {key: value for key, value in rule.items() if key not in ('matchRules', 'priority', 'description')}

    def overlaps_listen(rule: dict) -> bool:
        # apid's Python CORS preflight cannot carry a WebSocket GET. Match the
        # entire rule so additional matches, qualifiers or weights still fail closed.
        options = {'prefixMatch': '/', 'headerMatches': [{'headerName': ':method', 'exactMatch': 'OPTIONS'}]}
        if rule['matchRules'] == [options] and routing(rule) == {
            'service': BACKEND_ROOT + 'custom-domains-api-omi-me-backend-49a4-be'
        }:
            return False
        for match in rule['matchRules']:
            # Only exclude templates with a disjoint literal prefix and the known
            # apid status-poll regex. Do not interpret arbitrary RE2 as Python regex.
            if 'regexMatch' in match and match['regexMatch'] != r'^/v2/sync-local-files/bp_go_[a-f0-9]+$':
                return True
            if 'pathTemplateMatch' in match:
                prefix = re.split(r'[*{]', match['pathTemplateMatch'], maxsplit=1)[0]
                if any(path.startswith(prefix) for path in RULE_PATHS):
                    return True
            if any(_reaches(match, path) for path in RULE_PATHS):
                return True
        return False

    rules = sorted(filter(overlaps_listen, route_rules), key=lambda rule: rule['priority'])
    paths = [rule['matchRules'][0].get('fullPathMatch') for rule in rules]
    if any(rule['matchRules'] != [{'fullPathMatch': path}] for rule, path in zip(rules, paths)):
        raise ValueError('expected the declared Listen paths in one exclusive rule')
    if not PATHS <= frozenset(paths) or len(set(paths)) != len(paths):
        raise ValueError('expected one rule carrying the Listen capture paths')

    # Only read-only slot selection may exclude the independent listend relay.
    # Routing plans must still account for every single path, including /v4/listen.
    if allow_listend:
        relay = rules[paths.index('/v4/listen')]
        if routing(relay) == {'service': BACKEND_ROOT + 'custom-domains-api-omi-me-listend-49a4-be'}:
            rules.remove(relay)
    if any(routing(rule) != routing(rules[0]) for rule in rules):
        raise ValueError('Listen route rules are not routed alike')
    if rules[0].get('urlRedirect'):
        raise ValueError('Listen path unexpectedly redirects')
    return rules


def listen_rule(snapshot: dict, matchers: list[dict]) -> dict:
    """The Listen route; on route rules, the first of its rules (they are routed alike)."""
    return listen_rules(snapshot, matchers)[0]


def listen_tests(snapshot: dict, matchers: list[dict]) -> list[dict]:
    """The map's `tests` after a planned change to `matchers`.

    A URL-map test asserts one backend, so a Listen path keeps (or regains) its test while its
    rule names one service and has none while it is weighted, as the conversion does for
    weighted rules. A regained test goes back where the conversion puts it: before the first
    test whose path a later-ranked route rule serves.
    """
    name = next(rule['pathMatcher'] for rule in snapshot['hostRules'] if HOST in rule['hosts'])
    matcher = next(m for m in matchers if m['name'] == name)
    ranked = sorted(matcher.get('routeRules', []), key=lambda rule: rule['priority'])
    by_path = {path: rule for rule in matcher.get('pathRules', []) for path in rule['paths'] if path in RULE_PATHS}
    by_path.update({rule['matchRules'][0].get('fullPathMatch'): rule for rule in ranked})
    tests, seen = [], set()
    for test in snapshot['tests']:
        if test['host'] != HOST or test['path'] not in RULE_PATHS or test['path'] not in by_path:
            tests.append(test)
        elif 'service' in by_path[test['path']]:
            tests.append({**test, 'service': by_path[test['path']]['service']})
            seen.add(test['path'])
    missing = [path for path in sorted(RULE_PATHS) if path not in seen and 'service' in by_path.get(path, {})]
    if not missing:
        return tests

    def rank(path: str) -> int:
        return next((i for i, rule in enumerate(ranked) if any(_reaches(m, path) for m in rule['matchRules'])), -1)

    missing.sort(key=rank)
    at = next(
        (
            i
            for i, test in enumerate(tests)
            if ranked and test['host'] == HOST and rank(test['path']) > rank(missing[-1])
        ),
        len(tests),
    )
    regained = [
        {'description': f'api {path}', 'host': HOST, 'path': path, 'service': by_path[path]['service']}
        for path in missing
    ]
    return tests[:at] + regained + tests[at:]


def plan(snapshot: dict, incumbent: str, expected_share: int, target_share: int) -> dict:
    if incumbent not in (INCUMBENT, SECOND_SLOT):
        raise ValueError('unknown incumbent backend')
    candidate = SECOND_SLOT if incumbent == INCUMBENT else INCUMBENT
    if expected_share not in SHARES or target_share not in SHARES:
        raise ValueError('share is outside the reviewed stage plan')
    if target_share and SHARES.index(target_share) != SHARES.index(expected_share) + 1:
        raise ValueError('a forward change must advance one stage')
    matchers = deepcopy(snapshot['pathMatchers'])
    rules = listen_rules(snapshot, matchers)
    rule = rules[0]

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

    # Preserve unrelated matchers and all non-weight fields in the Listen rules.
    for rule in rules:
        action = rule.get('routeAction', {})
        if target_share in (0, 100):
            rule['service'] = incumbent if target_share == 0 else candidate
            action.pop('weightedBackendServices', None)
            if not action:
                rule.pop('routeAction', None)
        else:
            rule.pop('service', None)
            rule.setdefault('routeAction', {})['weightedBackendServices'] = weights(target_share)
    patch = {'fingerprint': snapshot['fingerprint'], 'pathMatchers': matchers}
    if 'tests' in snapshot:
        patch['tests'] = listen_tests(snapshot, matchers)
    return patch


def active_backend(snapshot: dict, *, allow_listend: bool = False) -> str:
    """Resolve a stable Listen route after verifying every Listen path."""
    rule = listen_rules(snapshot, snapshot['pathMatchers'], allow_listend=allow_listend)[0]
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
