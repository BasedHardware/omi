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

A URL-map path rule matches every method. A path therefore joins a wave only if Python serves
exactly the wave's methods there, so no write can land on read-only apid (`audit`).
"""

from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
import re
import sys

import canary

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


def _probe(path: str) -> str:
    return path[:-1] + 'probe' if path.endswith('/*') else path


def _under(path: str, prefix_rule: str) -> bool:
    return prefix_rule.endswith('/*') and path.startswith(prefix_rule[:-1])


def current_weight(snapshot: dict, name: str) -> int:
    """The wave's live stage. Refuses drift, collisions and paths that do not reach `backend`."""
    w = wave(name)
    own = set(paths(w))
    matcher = canary._matcher(snapshot)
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
    """A fingerprint-fenced patch: forward one stage at a time, or straight back to weight 0."""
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
    matcher['pathRules'] = [r for r in matcher.get('pathRules', []) if not own & set(r['paths'])]
    if to_weight:
        matcher['pathRules'].append(rule(w, to_weight))
    return {'fingerprint': snapshot['fingerprint'], 'pathMatchers': matchers}


def routed_units(snapshot: dict) -> set[str]:
    """The units that live URL-map rules send traffic to. Refuses an apid rule it cannot attribute."""
    matcher = canary._matcher(snapshot)
    if matcher.get('defaultService') == canary.TARGET:
        raise ValueError('the api.omi.me default service is apid')
    rules = matcher.get('pathRules', [])
    units, claimed = set(), []
    if canary.current_weight(snapshot):
        units.add('updates')
        claimed += [r for r in rules if canary.PATH in r['paths']]
    for name, w in WAVES.items():
        if current_weight(snapshot, name):
            units |= {r['unit'] for r in w['routes']}
            claimed += [r for r in rules if set(paths(w)) & set(r['paths'])]
    for r in rules:
        if canary._to_apid(r) and r not in claimed:
            raise ValueError(f'a live rule for {r["paths"]} routes to apid outside every reviewed stage')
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


def _template(pattern: str) -> re.Pattern:
    """A Starlette path template as a regex: `{name}` is one segment, `{name:path}` the rest."""
    parts = re.split(r'(\{[^}]*\})', pattern)
    return re.compile('^' + ''.join(('.+' if p.endswith(':path}') else '[^/]+') if p.startswith('{') else re.escape(p)
                                    for p in parts) + '$')


def audit(apid_routes: list[dict], python_routes: list[dict]) -> tuple[list[str], list[str]]:
    """Static checks against fresh dumps from the admitted SHA: (problems, shadowed).

    apid_routes: `go run ./cmd/apid --dump-routes --mode=read-only` (backend-go).
    python_routes: [{"method", "path"}] for every route of the FastAPI app behind `backend`.

    Problems block the wave. Shadowed lines are informational: a Python template that also
    matches a literal wave path (PATCH /v1/goals/{goal_id} for /v1/goals/all) only ever sees
    that literal as an id. apid answers such a request 405 where Python looked the id up.
    """
    problems, shadowed = [], []
    mountable = {(r['method'], r['path']): r for r in apid_routes if r['mountable_in_mode']}
    readable_units = {r['unit'] for r in mountable.values()}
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
        for p in paths(w):
            if p in seen:
                problems.append(f'{name}: {p} is already in wave {seen[p]}')
            seen[p] = name
            if p == canary.PATH or _under(canary.PATH, p):
                problems.append(f'{name}: {p} would take the update-policy canary path')
            wanted = {(r['method'], _norm(r['pattern'])) for r in w['routes'] if url_path(r) == p}
            served = {(r['method'], _norm(r['path'])) for r in python_routes
                      if (r['path'].startswith(p[:-1]) if p.endswith('/*') else _norm(r['path']) == p)}
            for method, path in sorted(served - wanted):
                problems.append(f'{name}: Python also serves {method} {path} under {p}')
            for method, path in sorted(wanted - served):
                problems.append(f'{name}: Python does not serve {method} {path}')
            if not p.endswith('/*'):
                for r in python_routes:
                    if '{' in r['path'] and (r['method'], p) not in wanted and _template(r['path']).match(p):
                        shadowed.append(f'{name}: {r["method"]} {r["path"]} matches {p}')
    return problems, shadowed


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
    g = sub.add_parser('gate')
    g.add_argument('observation', type=Path)
    g.add_argument('--wave', required=True)
    g.add_argument('--revision', required=True)
    g.add_argument('--weight', type=int, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == 'audit':
            problems, shadowed = audit(json.loads(args.apid_routes.read_text()), json.loads(args.python_routes.read_text()))
            print(json.dumps({'clean': not problems, 'problems': problems, 'shadowed': shadowed}, indent=2))
            return 1 if problems else 0
        if args.command == 'values':
            result = values(args.wave)
        elif args.command == 'current':
            result = {'wave': args.wave, 'weight': current_weight(json.loads(args.snapshot.read_text()), args.wave)}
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
