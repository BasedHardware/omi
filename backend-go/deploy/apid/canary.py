"""Stage the dark apid canary for GET /v2/desktop/update-policy on api.omi.me.

Pure functions; no cloud reads or writes. The deployer supplies the URL-map snapshot and
the per-revision observations, applies the printed patch itself, and records the stage in
the chart's canary.weight. The contract (names, stages, SLO limits) is canary.json.

  python3 canary.py plan URLMAP.json --from-weight 0 --to-weight 1
  python3 canary.py gate OBSERVATION.json --revision <40 hex> --weight 1
"""

from __future__ import annotations

import argparse
from copy import deepcopy
import json
import math
from pathlib import Path
import re
import sys

import urlmap

CONTRACT = json.loads((Path(__file__).parent / 'canary.json').read_text())
ROOT = f'https://www.googleapis.com/compute/v1/projects/{CONTRACT["project"]}/global/backendServices/'
INCUMBENT = ROOT + CONTRACT['incumbentBackendService']
TARGET = ROOT + CONTRACT['canaryBackendService']
PATH = CONTRACT['path']
STAGES = tuple(CONTRACT['stages'])
# Route-rule mode (urlmap.py): update-policy's managed rule, GET only, above every converted rule.
PRIORITY, DESCRIPTION = 10, 'apid update-policy'
ROUTES = [('GET', PATH)]


def rule(weight: int) -> dict:
    if weight == 100:
        return {'paths': [PATH], 'service': TARGET}
    weights = [{'backendService': INCUMBENT, 'weight': 100 - weight}, {'backendService': TARGET, 'weight': weight}]
    return {'paths': [PATH], 'routeAction': {'weightedBackendServices': weights}}


def _matcher(snapshot: dict) -> dict:
    if snapshot['name'] != CONTRACT['urlMap'] or not isinstance(snapshot.get('fingerprint'), str) or not snapshot['fingerprint']:
        raise ValueError('expected the fingerprinted production URL map')
    hosts = [r for r in snapshot['hostRules'] if CONTRACT['host'] in r['hosts']]
    if len(hosts) != 1 or hosts[0]['hosts'] != [CONTRACT['host']]:
        raise ValueError('expected a host rule exclusive to api.omi.me')
    matched = [m for m in snapshot['pathMatchers'] if m['name'] == hosts[0]['pathMatcher']]
    if len(matched) != 1:
        raise ValueError('expected one path matcher for api.omi.me')
    urlmap.mode(matched[0])  # path rules or route rules, never both
    return matched[0]


def _fallthrough(matcher: dict, path: str = PATH, rules: list | None = None) -> str:
    """The service the path reaches with no exact rule: longest matching `/*` prefix, else the default."""
    best, service = -1, matcher.get('defaultService')
    for r in matcher.get('pathRules', []) if rules is None else rules:
        for p in r['paths']:
            if p.endswith('/*') and path.startswith(p[:-1]) and len(p) > best:
                if 'service' not in r:
                    raise ValueError('a weighted wildcard rule covers the canary path')
                best, service = len(p), r['service']
    return service


def _to_apid(r: dict) -> bool:
    weighted = r.get('routeAction', {}).get('weightedBackendServices', [])
    return r.get('service') == TARGET or any(w.get('backendService') == TARGET and w.get('weight') for w in weighted)


def current_weight(snapshot: dict) -> int:
    """The update-policy stage. Other apid rules (wave_plan.py waves) do not affect it."""
    matcher = _matcher(snapshot)
    if urlmap.mode(matcher) == 'route':
        return urlmap.managed_weight(matcher, ROUTES, PRIORITY, DESCRIPTION, STAGES, INCUMBENT, TARGET)
    if _fallthrough(matcher) != INCUMBENT:
        raise ValueError('the canary path does not fall through to the backend incumbent')
    rules = [r for r in matcher.get('pathRules', []) if PATH in r['paths']]
    if not rules:
        return 0
    for weight in STAGES[1:]:
        if rules == [rule(weight)]:
            return weight
    raise ValueError('the live update-policy rule differs from every reviewed stage')


def plan(snapshot: dict, from_weight: int, to_weight: int) -> dict:
    """A fingerprint-fenced patch: forward one stage at a time, or straight back to the inverse.
    On route rules it also carries the map's `tests`, regenerated for the planned matcher."""
    if from_weight not in STAGES or to_weight not in STAGES:
        raise ValueError('weight is outside the reviewed stage plan')
    if to_weight > from_weight and STAGES.index(to_weight) != STAGES.index(from_weight) + 1:
        raise ValueError('a forward change must advance one stage')
    if to_weight < from_weight and to_weight != CONTRACT['inverseWeight']:
        raise ValueError('a backward change must return to weight 0')
    if CONTRACT.get('graduated') and to_weight < 100:
        raise ValueError(f'{PATH} is graduated: its Python handler is deleted, so apid is its only backend and the '
                         'route cannot go below 100% (README, Graduated routes)')
    if current_weight(snapshot) != from_weight:
        raise ValueError('the live route differs from the expected stage')
    matchers = deepcopy(snapshot['pathMatchers'])
    matcher = _matcher({**snapshot, 'pathMatchers': matchers})
    if urlmap.mode(matcher) == 'route':
        planned = urlmap.managed_plan(matcher, ROUTES, PRIORITY, DESCRIPTION, to_weight, INCUMBENT, TARGET)
        matchers[matchers.index(matcher)] = planned
        return {'fingerprint': snapshot['fingerprint'], 'pathMatchers': matchers,
                'tests': urlmap.with_tests(snapshot.get('tests', []), CONTRACT['host'], planned)}
    matcher['pathRules'] = [r for r in matcher.get('pathRules', []) if PATH not in r['paths']]
    if to_weight:
        matcher['pathRules'].append(rule(to_weight))
    return {'fingerprint': snapshot['fingerprint'], 'pathMatchers': matchers}


def _ratio(arm: dict) -> float:
    return arm['status_5xx'] / arm['requests'] if arm['requests'] else 0.0


def _count(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError('counts must be non-negative integers')
    return value


def _ms(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError('latencies must be non-negative numbers')
    return float(value)


def gate(observation: dict, revision: str, weight: int) -> dict:
    """ADVANCE to the next stage, HOLD for more data, or ROLLBACK to weight 0.

    The observation covers one window of the api.omi.me load balancer for the canary path,
    split by arm, for exactly one apid revision. Any breach rolls back, even on thin data.
    """
    return evaluate(observation, revision, weight, in_scope=observation.get('path') == PATH,
                    stages=STAGES, slo=CONTRACT['slo'], inverse=CONTRACT['inverseWeight'])


def evaluate(observation: dict, revision: str, weight: int, *, in_scope: bool, stages: tuple, slo: dict,
             inverse: int, thin_extra: tuple = (), served_nothing: tuple = ('status_405',),
             extra_breaches: tuple = ()) -> dict:
    """The gate shared by the update-policy canary and the domain-unit waves (wave_plan.py)."""
    if weight not in stages[1:]:
        raise ValueError('the gate runs only at a positive stage')
    if not re.fullmatch(r'[a-f0-9]{40}', revision):
        raise ValueError('revision is the 40-hex omi_image_revision label of the canary pods')
    if not in_scope or observation.get('weight') != weight:
        raise ValueError('observation is for another route or stage')
    if observation.get('revisions') != [revision]:
        # Mixed or foreign revisions cannot be attributed: refuse rather than guess.
        raise ValueError('observation must cover exactly the canary revision')
    canary, incumbent, parity = observation['canary'], observation['incumbent'], observation['parity']
    # At 100% the carried baseline from the previous stage is the reference: the incumbent arm holds
    # at most a few leftover requests. In a quiet window at a lower stage it is the fallback for an
    # empty incumbent arm. Without either, the relative limits cannot run.
    baseline = observation.get('baseline')
    carried = baseline is not None and (weight == stages[-1] or not incumbent['requests'])
    reference = baseline if carried else incumbent if incumbent['requests'] else None
    for arm in (canary, incumbent, *([reference] if reference is not incumbent and reference is not None else [])):
        _count(arm['requests'])
        if _count(arm['status_5xx']) > arm['requests']:
            raise ValueError('more 5xx than requests')
        _ms(arm['p99_ms'])
    if reference is not None and not reference['requests']:
        raise ValueError('the baseline must cover requests')
    non_get = canary['non_get']
    breaches = []
    if _ratio(canary) > slo['max5xxRatio'] or reference and _ratio(canary) > _ratio(reference) + slo['max5xxRatioOverIncumbent']:
        breaches.append('5xx')
    p99_limit = slo['maxP99Ms']
    if reference:
        p99_limit = min(p99_limit, max(reference['p99_ms'] * slo['maxP99Ratio'], reference['p99_ms'] + slo['p99SlackMs']))
    if canary['requests'] and canary['p99_ms'] > p99_limit:
        breaches.append('p99')
    if _count(parity['body_mismatches']) + _count(parity['header_mismatches']) > slo['maxParityMismatches']:
        breaches.append('parity')
    if _count(parity['samples']):
        headers = {k.lower(): v for k, v in parity['canary_headers'].items()}
        for name, prefix in slo['requiredHeaders'].items():
            if not str(headers.get(name, '')).startswith(prefix):
                breaches.append('header:' + name)
    preflights = _count(non_get[slo['corsPreflight']['countField']])
    if sum(_count(non_get[f]) for f in served_nothing) + preflights != _count(non_get['requests']):
        breaches.append('method')
    breaches.extend(extra_breaches)
    if breaches:
        return {'decision': 'ROLLBACK', 'to_weight': inverse, 'reasons': breaches}
    thin = [] if reference else ['baseline']
    if _count(observation['window_minutes']) < slo['minWindowMinutes']:
        thin.append('window')
    if canary['requests'] < slo['minCanaryRequests']:
        thin.append('requests')
    if parity['samples'] == 0:
        thin.append('parity')
    thin.extend(thin_extra)
    if thin:
        return {'decision': 'HOLD', 'to_weight': weight, 'reasons': thin}
    if weight == stages[-1]:
        return {'decision': 'SERVING', 'to_weight': weight, 'reasons': []}
    return {'decision': 'ADVANCE', 'to_weight': stages[stages.index(weight) + 1], 'reasons': []}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('plan')
    p.add_argument('snapshot', type=Path)
    p.add_argument('--from-weight', type=int, required=True)
    p.add_argument('--to-weight', type=int, required=True)
    g = sub.add_parser('gate')
    g.add_argument('observation', type=Path)
    g.add_argument('--revision', required=True)
    g.add_argument('--weight', type=int, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == 'plan':
            result = plan(json.loads(args.snapshot.read_text()), args.from_weight, args.to_weight)
        else:
            result = gate(json.loads(args.observation.read_text()), args.revision, args.weight)
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
