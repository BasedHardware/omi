"""Stage whole domain-unit waves of apid's read-only routes on api.omi.me.

The update-policy canary (canary.py) moves one path through 0, 1, 10, 50 and 100. A wave moves
every path in one waves.json entry at once through 0, 10 and 100, with the same instant inverse
to 0 (ruling event:ev-73f94d3ea8b259915710). Pure functions; no cloud reads or writes. The
deployer supplies the URL-map snapshot, the route dumps and the observations, and applies the
printed patch itself behind the map fingerprint.

  python3 wave_plan.py audit APID_ROUTES.json PYTHON_ROUTES.json
  python3 wave_plan.py values --wave 2A
  python3 wave_plan.py current URLMAP.json --wave 2A
  python3 wave_plan.py plan URLMAP.json --wave 2A --from-weight 0 --to-weight 10
  python3 wave_plan.py gate OBSERVATION.json --wave 2A --revision <40 hex> --weight 10
  python3 wave_plan.py guard URLMAP.json MANIFEST.yaml   # gcp_backend.yml apid-install/rollback
  python3 wave_plan.py convert URLMAP.json > CONVERTED.json
  python3 wave_plan.py diff URLMAP.json CONVERTED.json [--apid APID_ROUTES.json --python PYTHON_ROUTES.json]
  python3 wave_plan.py restore SAVED.json LIVE.json > ROLLBACK.json

The api.omi.me matcher runs on path rules today and on method-aware route rules after the
one-time conversion (urlmap.py; ruling 2026-12-14T23:12Z). Every command reads either mode. On
route rules a wave is one rule with one matchRule per (method, path), so Python keeps every
other method of a shared path. On path rules a rule takes every method; `audit` lists the
paths where that would move a Python route (`path_rule_unsafe`), and those must wait for route
rules.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
import re
import sys

import canary
import urlmap

CONTRACT = json.loads((Path(__file__).parent / 'waves.json').read_text())
STAGES = tuple(CONTRACT['stages'])
WAVES = {w['name']: w for w in CONTRACT['waves']}
SLO = {**canary.CONTRACT['slo'], **CONTRACT['sloOverrides']}


def url_path(route: dict) -> str:
    """The URL-map path for a route: the exact pattern, or a reviewed `prefix/*` for a templated one."""
    return route.get('urlPath', route['pattern'])


def wave(name: str) -> dict:
    if name not in WAVES:
        raise ValueError(f'unknown wave {name!r}')
    return WAVES[name]


def paths(w: dict) -> list[str]:
    return sorted({url_path(r) for r in w['routes']})


def rule(w: dict, weight: int) -> dict:
    """One path rule carries the whole wave, so a stage is a single rule and so is its inverse."""
    if weight == 100:
        return {'paths': paths(w), 'service': canary.TARGET}
    weights = [{'backendService': canary.INCUMBENT, 'weight': 100 - weight},
               {'backendService': canary.TARGET, 'weight': weight}]
    return {'paths': paths(w), 'routeAction': {'weightedBackendServices': weights}}


def routes(w: dict) -> list[tuple[str, str]]:
    return [(r['method'], url_path(r)) for r in w['routes']]


def priority(name: str) -> int:
    """Route-rule priority of a wave: below update-policy's, above every converted rule."""
    return 100 + 10 * list(WAVES).index(name)


def description(name: str) -> str:
    return f'apid wave {name}'


def managed() -> list[dict]:
    """apid's rules for `urlmap.convert`: update-policy and every wave, with their route-rule slots."""
    return [{'paths': [canary.PATH], 'priority': canary.PRIORITY, 'description': canary.DESCRIPTION},
            *({'paths': paths(w), 'priority': priority(n), 'description': description(n)} for n, w in WAVES.items())]


def _path_mode(w: dict) -> None:
    bad = [p for p in paths(w) if not urlmap.path_rule_expressible(p)]
    if bad:
        raise ValueError(f'path rules cannot express {bad}; convert api.omi.me to route rules first')


def _probe(path: str) -> str:
    return path[:-1] + 'probe' if path.endswith('/*') else path


def _under(path: str, prefix_rule: str) -> bool:
    return prefix_rule.endswith('/*') and path.startswith(prefix_rule[:-1])


def current_weight(snapshot: dict, name: str) -> int:
    """The wave's live stage. Refuses drift, collisions and paths that do not reach `backend`."""
    w = wave(name)
    own = set(paths(w))
    matcher = canary._matcher(snapshot)
    if urlmap.mode(matcher) == 'route':
        return urlmap.managed_weight(matcher, routes(w), priority(name), description(name), STAGES,
                                     canary.INCUMBENT, canary.TARGET)
    _path_mode(w)
    rules = matcher.get('pathRules', [])
    touching = [r for r in rules if own & set(r['paths'])]
    others = [r for r in rules if r not in touching]
    for r in others:
        for p in r['paths']:
            if any(_under(p, mine) for mine in own):
                raise ValueError(f'the live rule for {p} sits under the wave path it would split')
    for p in own:
        # Never take a path away from another service (/v4/listen, /v2/sync-local-files/*, ...).
        if canary._fallthrough(matcher, _probe(p), others) != canary.INCUMBENT:
            raise ValueError(f'{p} does not fall through to the backend incumbent')
    if not touching:
        return 0
    for weight in STAGES[1:]:
        if touching == [rule(w, weight)]:
            return weight
    raise ValueError(f'the live rules for wave {name} differ from every reviewed stage')


def plan(snapshot: dict, name: str, from_weight: int, to_weight: int) -> dict:
    """A fingerprint-fenced patch: forward one stage at a time, or straight back to weight 0.
    On route rules it also carries the map's `tests`, regenerated for the planned matcher."""
    w = wave(name)
    if from_weight not in STAGES or to_weight not in STAGES:
        raise ValueError('weight is outside the reviewed wave stages')
    if to_weight > from_weight and STAGES.index(to_weight) != STAGES.index(from_weight) + 1:
        raise ValueError('a forward change must advance one stage')
    if to_weight < from_weight and to_weight != CONTRACT['inverseWeight']:
        raise ValueError('a backward change must return to weight 0')
    if current_weight(snapshot, name) != from_weight:
        raise ValueError('the live wave differs from the expected stage')
    own = set(paths(w))
    matchers = deepcopy(snapshot['pathMatchers'])
    matcher = canary._matcher({**snapshot, 'pathMatchers': matchers})
    if urlmap.mode(matcher) == 'route':
        planned = urlmap.managed_plan(
            matcher, routes(w), priority(name), description(name), to_weight, canary.INCUMBENT, canary.TARGET)
        matchers[matchers.index(matcher)] = planned
        return {'fingerprint': snapshot['fingerprint'], 'pathMatchers': matchers,
                'tests': urlmap.with_tests(snapshot.get('tests', []), canary.CONTRACT['host'], planned)}
    matcher['pathRules'] = [r for r in matcher.get('pathRules', []) if not own & set(r['paths'])]
    if to_weight:
        matcher['pathRules'].append(rule(w, to_weight))
    return {'fingerprint': snapshot['fingerprint'], 'pathMatchers': matchers}


def routed_units(snapshot: dict) -> set[str]:
    """The units that live URL-map rules send traffic to. Refuses an apid rule it cannot attribute."""
    matcher = canary._matcher(snapshot)
    if matcher.get('defaultService') == canary.TARGET:
        raise ValueError('the api.omi.me default service is apid')
    rules = matcher.get('pathRules', []) or matcher.get('routeRules', [])
    units, claimed = set(), []
    if canary.current_weight(snapshot):
        units.add('updates')
        claimed += urlmap.managed_rules(matcher, canary.DESCRIPTION, {canary.PATH})
    for name, w in WAVES.items():
        if current_weight(snapshot, name):
            units |= {r['unit'] for r in w['routes']}
            claimed += urlmap.managed_rules(matcher, description(name), set(paths(w)))
    for r in rules:
        if canary._to_apid(r) and r not in claimed:
            raise ValueError(f'a live rule for {r.get("paths") or r.get("matchRules")} routes to apid '
                             'outside every reviewed stage')
    return units


def guard(snapshot: dict, allowlist: list[str]) -> dict:
    """The one refusal for a rolling apid install or rollback: the release about to run must
    still load every unit the URL map routes to apid. Anything else may roll while serving."""
    routed = routed_units(snapshot)
    missing = sorted(routed - set(allowlist))
    if missing:
        raise ValueError(f'the release would drop routed units {missing}; plan their routes to 0 first')
    return {'routed': sorted(routed), 'allowlist': allowlist}


def manifest_allowlist(manifest: str) -> list[str]:
    """The --allowlist of the apid container in a rendered or stored Helm manifest."""
    import yaml

    deployments = [d for d in yaml.safe_load_all(manifest) if d and d.get('kind') == 'Deployment']
    if len(deployments) != 1:
        raise ValueError('expected one Deployment in the apid manifest')
    (container,) = deployments[0]['spec']['template']['spec']['containers']
    found = [a.split('=', 1)[1] for a in container['args'] if a.startswith('--allowlist=')]
    if len(found) != 1:
        raise ValueError('expected one --allowlist argument')
    return found[0].split(',')


OUTPUT_ONLY = ('kind', 'id', 'creationTimestamp', 'selfLink')


def convert(snapshot: dict) -> dict:
    """The whole map with api.omi.me on route rules and api.omi.me tests; nothing else changes.

    Every managed apid rule keeps its current weight in the method-agnostic form a path rule
    had, at its route-rule priority. The next plan of that route set emits the method-scoped form.
    """
    matcher = canary._matcher(snapshot)
    converted = urlmap.convert(matcher, managed())
    # Output-only fields from `describe`; `validate` and `import` refuse them.
    out = {k: deepcopy(v) for k, v in snapshot.items() if k not in OUTPUT_ONLY}
    out['pathMatchers'] = [converted if m['name'] == matcher['name'] else m for m in out['pathMatchers']]
    out['tests'] = urlmap.with_tests(snapshot.get('tests', []), canary.CONTRACT['host'], converted)
    return out


def restore(saved: dict, live: dict) -> dict:
    """The rollback map: the live map with only the api.omi.me path matcher and api.omi.me tests
    put back from the saved pre-conversion map. Everything else, other hosts' changes since the
    conversion included, stays as it is live. Keeps the live fingerprint, so the PUT is fenced.
    Refuses unless the same hosts select that matcher in both maps."""
    if saved.get('name') != live.get('name'):
        raise ValueError('the saved map is for another URL map')
    name = canary._matcher(saved)['name']
    canary._matcher(live)  # the live map still routes api.omi.me through one matcher
    hosts = lambda m: sorted(h for r in m['hostRules'] if r['pathMatcher'] == name for h in r['hosts'])
    if hosts(saved) != hosts(live):
        raise ValueError(f'path matcher {name} serves {hosts(live)} live but {hosts(saved)} in the saved map')
    old = next(m for m in saved['pathMatchers'] if m['name'] == name)
    host = canary.CONTRACT['host']
    out = {k: deepcopy(v) for k, v in live.items() if k not in OUTPUT_ONLY}
    out['pathMatchers'] = [deepcopy(old) if m['name'] == name else m for m in out['pathMatchers']]
    tests = [t for t in live.get('tests', []) if t.get('host') != host]
    tests += [deepcopy(t) for t in saved.get('tests', []) if t.get('host') == host]
    out['tests'] = tests
    if not tests:
        out.pop('tests')
    return out


def _samples(apid_routes: list[dict], python_routes: list[dict]) -> list[str]:
    def concrete(pattern: str) -> str:
        return re.sub(r'\{[^}]*:path\}', 'a/b', re.sub(r'\{[^}:]*\}', 'sample', pattern))
    out = ['/', '/url-map-sample-default']
    out += [concrete(r['path']) for r in apid_routes + python_routes if r['path'].startswith('/')]
    for w in CONTRACT['waves']:
        out += [urlmap.sample(p) for p in paths(w)]
    return out


def dry_diff(before: dict, after: dict, apid_routes: list[dict] = (), python_routes: list[dict] = ()) -> dict:
    """Offline equivalence: the backend for every sampled (method, path) is unchanged, and the
    map differs only in the api.omi.me matcher and api.omi.me tests."""
    problems = []
    a, b = canary._matcher(before), canary._matcher(after)
    strip = lambda m, name: {k: v for k, v in m.items() if k not in ('tests', 'fingerprint', *OUTPUT_ONLY)} | {
        'pathMatchers': [x for x in m['pathMatchers'] if x['name'] != name]}
    if strip(before, a['name']) != strip(after, b['name']) or a['name'] != b['name']:
        problems.append('the maps differ outside the api.omi.me path matcher and tests')
    host = canary.CONTRACT['host']
    if [t for t in before.get('tests', []) if t.get('host') != host] != [t for t in after.get('tests', []) if t.get('host') != host]:
        problems.append('tests for other hosts changed')
    samples = urlmap.rule_samples(a) + urlmap.rule_samples(b) + _samples(list(apid_routes), list(python_routes))
    samples += [t['path'] for t in after.get('tests', []) if t.get('host') == host]
    problems += urlmap.test_failures(host, b, after.get('tests', []))
    changed = urlmap.diff(a, b, samples)
    return {'equivalent': not problems and not changed, 'problems': problems, 'changed': changed,
            'samples': len(set(samples)) * len(urlmap.METHODS),
            'before': urlmap.counts(a), 'after': urlmap.check_limits(b), 'limits': urlmap.LIMITS,
            'tests': len(after.get('tests', []))}


def gate(observation: dict, name: str, revision: str, weight: int) -> dict:
    """canary.py's SLO gate over the whole wave, plus a parity sample for every GET route.

    `non_get` counts requests on the wave's paths whose method is neither GET nor HEAD. Each
    must be a 405, a 404 (a path under a wave `/*` that neither service mounts) or a counted
    preflight.
    """
    w = wave(name)
    sampled = set(observation.get('parity', {}).get('routes_sampled', []))
    missing = tuple(f"parity:{r['method']} {r['pattern']}" for r in w['routes']
                    if r['method'] == 'GET' and f"{r['method']} {r['pattern']}" not in sampled)
    return canary.evaluate(observation, revision, weight, in_scope=observation.get('wave') == name,
                           stages=STAGES, slo=SLO, inverse=CONTRACT['inverseWeight'], thin_extra=missing,
                           served_nothing=('status_405', 'status_404'))


def values(name: str) -> dict:
    """The chart values that load the wave's units (values-prod.yaml `canary:` keys)."""
    w = wave(name)
    return {'allowlist': w['allowlist'], 'secretEnv': w['secretEnv'], 'env': w['env']}


def _norm(pattern: str) -> str:
    return re.sub(r'\{[^}]*\}', '{}', pattern)


def _captures(template: str, prefix: str) -> bool:
    """Whether a Starlette template matches some path that starts with prefix."""
    pre, tpl = prefix.split('/'), template.split('/')
    for i, seg in enumerate(pre):
        if i >= len(tpl):
            return False
        t, last = tpl[i], i == len(pre) - 1
        if t.startswith('{') and t.endswith(':path}'):
            return True
        if t.startswith('{'):
            if last or seg:
                continue
            return False
        if last:
            return t.startswith(seg)
        if t != seg:
            return False
    return True


def audit(apid_routes: list[dict], python_routes: list[dict]) -> tuple[list[str], list[str]]:
    """Static checks against fresh dumps from the admitted SHA: (problems, path_rule_unsafe).

    apid_routes: `go run ./cmd/apid --dump-routes --mode=read-only` (backend-go).
    python_routes: [{"method", "path"}] for every route of the FastAPI app behind `backend`.

    Problems block the wave on route rules: every (method, path) must be mounted read-only in
    apid and served by Python, and a prefix may capture no other Python route of the same
    method. path_rule_unsafe lists Python routes of another method on a wave path (or under its
    prefix); a path rule would move them, so such a wave waits for route rules.
    """
    problems, unsafe = [], []
    mountable = {(r['method'], r['path']): r for r in apid_routes if r['mountable_in_mode']}
    readable_units = {r['unit'] for r in mountable.values()}
    served = {(r['method'], _norm(r['path'])) for r in python_routes}
    seen: dict[str, str] = {}
    for w in CONTRACT['waves']:
        name = w['name']
        for unit in w['allowlist']:
            if unit not in readable_units:
                problems.append(f'{name}: unit {unit} has no read-only route')
        for r in w['routes']:
            key = (r['method'], r['pattern'])
            row = mountable.get(key)
            if row is None or row['unit'] != r['unit']:
                problems.append(f'{name}: {r["method"]} {r["pattern"]} is not mountable read-only in {r["unit"]}')
            elif r['unit'] not in w['allowlist']:
                problems.append(f'{name}: unit {r["unit"]} is not in the wave allowlist')
            if (r['method'], _norm(r['pattern'])) not in served:
                problems.append(f'{name}: Python does not serve {r["method"]} {r["pattern"]}')
            if r['method'] == 'OPTIONS':
                problems.append(f'{name}: OPTIONS stays on backend')
        for p in paths(w):
            if p in seen:
                problems.append(f'{name}: {p} is already in wave {seen[p]}')
            seen[p] = name
            if p == canary.PATH or (p.endswith('*') and canary.PATH.startswith(p[:-1])):
                problems.append(f'{name}: {p} would take the update-policy canary path')
            wanted = {(r['method'], _norm(r['pattern'])) for r in w['routes'] if url_path(r) == p}
            methods = {m for m, _ in wanted}
            under = {(r['method'], _norm(r['path'])) for r in python_routes
                     if (_captures(r['path'], p[:-1]) if p.endswith('*') else _norm(r['path']) == _norm(p))}
            for method, path in sorted(under - wanted):
                if method in methods:
                    problems.append(f'{name}: {p} would also capture Python {method} {path}')
            # A path rule moves every method. Literal siblings only: a template whose id segment
            # could equal a wave literal (PATCH /v1/action-items/{id}/completed, id "shared")
            # sees only nonsense ids, which apid answers 405.
            literal = {(r['method'], _norm(r['path'])) for r in python_routes
                       if (r['path'].startswith(p[:-1]) if p.endswith('*') else _norm(r['path']) == _norm(p))}
            for method, path in sorted(literal - wanted):
                unsafe.append(f'{name}: Python {method} {path} shares {p}')
    return problems, unsafe


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    a = sub.add_parser('audit')
    a.add_argument('apid_routes', type=Path)
    a.add_argument('python_routes', type=Path)
    v = sub.add_parser('values')
    v.add_argument('--wave', required=True)
    c = sub.add_parser('current')
    c.add_argument('snapshot', type=Path)
    c.add_argument('--wave', required=True)
    p = sub.add_parser('plan')
    p.add_argument('snapshot', type=Path)
    p.add_argument('--wave', required=True)
    p.add_argument('--from-weight', type=int, required=True)
    p.add_argument('--to-weight', type=int, required=True)
    r = sub.add_parser('guard')
    r.add_argument('snapshot', type=Path)
    r.add_argument('manifest', type=Path)
    k = sub.add_parser('convert')
    k.add_argument('snapshot', type=Path)
    d = sub.add_parser('diff')
    d.add_argument('before', type=Path)
    d.add_argument('after', type=Path)
    d.add_argument('--apid', type=Path)
    d.add_argument('--python', type=Path)
    o = sub.add_parser('restore')
    o.add_argument('saved', type=Path)
    o.add_argument('live', type=Path)
    g = sub.add_parser('gate')
    g.add_argument('observation', type=Path)
    g.add_argument('--wave', required=True)
    g.add_argument('--revision', required=True)
    g.add_argument('--weight', type=int, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == 'audit':
            problems, unsafe = audit(json.loads(args.apid_routes.read_text()), json.loads(args.python_routes.read_text()))
            print(json.dumps({'clean': not problems, 'problems': problems, 'path_rule_unsafe': unsafe}, indent=2))
            return 1 if problems else 0
        if args.command == 'diff':
            load = lambda f: json.loads(f.read_text()) if f else []
            result = dry_diff(json.loads(args.before.read_text()), json.loads(args.after.read_text()),
                              load(args.apid), load(args.python))
            print(json.dumps(result, indent=2))
            return 0 if result['equivalent'] else 1
        if args.command == 'values':
            result = values(args.wave)
        elif args.command == 'current':
            result = {'wave': args.wave, 'weight': current_weight(json.loads(args.snapshot.read_text()), args.wave)}
        elif args.command == 'restore':
            result = restore(json.loads(args.saved.read_text()), json.loads(args.live.read_text()))
        elif args.command == 'convert':
            result = convert(json.loads(args.snapshot.read_text()))
        elif args.command == 'guard':
            result = guard(json.loads(args.snapshot.read_text()), manifest_allowlist(args.manifest.read_text()))
        elif args.command == 'plan':
            result = plan(json.loads(args.snapshot.read_text()), args.wave, args.from_weight, args.to_weight)
        else:
            result = gate(json.loads(args.observation.read_text()), args.wave, args.revision, args.weight)
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
