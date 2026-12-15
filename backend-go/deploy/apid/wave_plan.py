"""Stage whole domain-unit waves of apid's read-only routes on api.omi.me.

The update-policy canary (canary.py) moves one path through 0, 1, 10, 50 and 100. A wave moves
every path in one waves.json entry at once through 0, 10 and 100 (or the wave's own `stages`), with the same instant inverse
to 0 (ruling event:ev-73f94d3ea8b259915710). Pure functions; no cloud reads or writes. The
deployer supplies the URL-map snapshot, the route dumps and the observations (wave_observe.py), and applies the
printed patch itself behind the map fingerprint.

  python3 wave_plan.py audit APID_ROUTES.json PYTHON_ROUTES.json
  python3 wave_plan.py values --wave 2A
  python3 wave_plan.py current URLMAP.json --wave 2A
  python3 wave_plan.py plan URLMAP.json --wave 2A --from-weight 0 --to-weight 10
  python3 wave_plan.py gate OBSERVATION.json --wave 2A --revision <40 hex> --weight 10 [--accept-unobserved "GET /x" ...]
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


def stages(w: dict) -> tuple:
    """A wave's stages: the contract default (0, 10, 100) unless the wave names its own."""
    return tuple(w.get('stages', CONTRACT['stages']))


# The first stage's window: 10% for one hour. A wave needs half the requests that window
# should see, between these bounds (lead decision on SCA-9164, 2026-12-15).
MIN_REQUESTS_FLOOR, MIN_REQUESTS_CEILING = 10, 300


def expected_requests(w: dict) -> float:
    """Requests the 10% stage should see in one hour, from the wave's measured 24 h traffic."""
    return w['dailyRequests']['count'] / 24 * 0.10


def low_traffic(w: dict) -> bool:
    """Below the floor no window can show a clean sample: plans need a named acceptance."""
    return expected_requests(w) < MIN_REQUESTS_FLOOR


def slo(w: dict) -> dict:
    """canary.json's limits, the wave-wide overrides, the wave's sized request minimum, then the
    wave's own (a long poll's p99)."""
    sized = min(MIN_REQUESTS_CEILING, max(MIN_REQUESTS_FLOOR, int(expected_requests(w) / 2)))
    return {**SLO, 'minCanaryRequests': sized, **w.get('slo', {})}


def route_key(route: dict) -> str:
    return f"{route['method']} {route['pattern']}"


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
    for weight in stages(w)[1:]:
        if touching == [rule(w, weight)]:
            return weight
    raise ValueError(f'the live rules for wave {name} differ from every reviewed stage')


BOOST_CHECK = (
    'Before the stage, read RATE_LIMIT_BOOST, RATE_LIMIT_BOOST_EXEMPT and RATE_LIMIT_SHADOW_MODE on the serving '
    'Cloud Run backend revision at ro-prod: refuse the stage unless the boost equals the chart\'s rateLimitBoost '
    'and the other two are unset.'
)


def boost_installed() -> bool:
    """values-prod.yaml carries the incumbent's RATE_LIMIT_BOOST and the chart passes it to apid."""
    import yaml

    here = Path(__file__).parent
    values = yaml.safe_load((here / 'values-prod.yaml').read_text())
    return (values.get('rateLimitBoost') == CONTRACT['incumbentRateLimitBoost']
            and '--rate-limit-boost=' in (here / 'templates' / 'apid.yaml').read_text())


def mcp_documents(issuer: str, resource: str) -> dict:
    """The config-derived fields of the mcp-metadata unit's documents, as Go serves them
    (internal/api/mcpoauth/metadata.go wellKnown; Python backend/routers/mcp_sse.py)."""
    if len(resource) > 1 and resource.endswith('/'):
        resource = resource[:-1]
    resource = resource.removesuffix('/sse')
    root = '/.well-known/oauth-protected-resource'
    docs = {path: {'resource': resource + ('' if path == root + '/v1/mcp' else '/sse'), 'authorization_servers': [issuer]}
            for path in (root, root + '/v1/mcp', root + '/v1/mcp/sse')}
    docs['/.well-known/oauth-authorization-server'] = {
        'issuer': issuer, 'authorization_endpoint': issuer + '/authorize', 'token_endpoint': issuer + '/token'}
    return docs


def unit_preconditions(w: dict, python_documents: dict | None) -> None:
    """Refuse a wave that loads a unit whose answers come from configuration the incumbent keeps
    in secrets, unless the wave pins those values and Python's public documents (read by the
    operator: unauthenticated GET on api.omi.me) equal what Go serves from them."""
    for unit, pre in CONTRACT.get('unitPreconditions', {}).items():
        if unit not in {r['unit'] for r in w['routes']}:
            continue
        env = {e['name']: e['value'] for e in w['env']}
        if any(env.get(k) != v for k, v in pre['env'].items()):
            raise ValueError(f'wave {w["name"]} serves {unit}: its env must pin {pre["env"]}')
        expected = mcp_documents(env['MCP_AUTHORIZATION_SERVER_URL'], env['MCP_RESOURCE_URL'])
        if not python_documents or set(python_documents) != set(pre['pythonDocuments']):
            raise ValueError(f'wave {w["name"]} serves {unit}: pass --python-documents with Python\'s '
                             f'{pre["pythonDocuments"]} (unauthenticated GET on api.omi.me)')
        for path, fields in expected.items():
            served = {k: python_documents[path].get(k) for k in fields}
            if served != fields:
                raise ValueError(f'{unit}: Python serves {served} at {path}, Go would serve {fields}')


def plan(snapshot: dict, name: str, from_weight: int, to_weight: int, low_traffic_accepted_by: str = '',
         python_documents: dict | None = None) -> dict:
    """A fingerprint-fenced patch: forward one stage at a time, or straight back to weight 0."""
    w = wave(name)
    st = stages(w)
    if from_weight not in st or to_weight not in st:
        raise ValueError('weight is outside the reviewed wave stages')
    if to_weight > from_weight and st.index(to_weight) != st.index(from_weight) + 1:
        raise ValueError('a forward change must advance one stage')
    if to_weight < from_weight and to_weight != CONTRACT['inverseWeight']:
        raise ValueError('a backward change must return to weight 0')
    if current_weight(snapshot, name) != from_weight:
        raise ValueError('the live wave differs from the expected stage')
    if to_weight > from_weight and low_traffic(w) and not low_traffic_accepted_by.strip():
        raise ValueError(f'wave {name} expects {expected_requests(w):.1f} requests in its 10% hour, under the '
                         f'floor of {MIN_REQUESTS_FLOOR}: plan it forward only with --accept-low-traffic "<who accepted>"')
    if to_weight > from_weight:
        unit_preconditions(w, python_documents)
    boosted = sorted({r['boostedRateLimit'] for r in w['routes'] if 'boostedRateLimit' in r})
    if to_weight > from_weight and boosted and not boost_installed():
        # Without the boost apid answers 429 at 1/100 of Python's limit.
        raise ValueError(f'wave {name} spends boosted rate limits {boosted}: values-prod.yaml must carry '
                         f'rateLimitBoost={CONTRACT["incumbentRateLimitBoost"]} and the chart must pass it. ' + BOOST_CHECK)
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


def gate(observation: dict, name: str, revision: str, weight: int, accept_unobserved: tuple = ()) -> dict:
    """canary.py's SLO gate over a whole wave (wave_observe.py builds the observation).

    `canary.non_get` counts canary-arm requests on the wave's paths that no wave route serves: a
    method the wave does not list there (GET on a POST route too), or a path under a wave `/*`
    that no route matches. Each must be a 405, a 404 or a counted OPTIONS preflight.

    Parity is status-level, from load-balancer logs: per route, `url` when some request URL was
    answered on both arms, else `pattern` (status classes per route pattern), else `unpaired`
    (apid answered, the incumbent never did) or `unobserved` (no apid request in the window). Any
    mismatch rolls back. An unobserved route holds the stage; `accept_unobserved` names routes
    the lead accepts from the incumbent counts, and turns HOLD into the next stage only when
    those are the only reasons left. Breaches are never overridden.
    """
    w = wave(name)
    keys = [route_key(r) for r in w['routes']]
    unknown = set(accept_unobserved) - set(keys)
    if unknown:
        raise ValueError(f'--accept-unobserved names routes outside wave {name}: {sorted(unknown)}')
    routes = observation.get('parity', {}).get('routes', {})
    if set(routes) != set(keys):
        raise ValueError('the observation must judge every wave route exactly once')
    limits, st = slo(w), stages(w)
    thin, accepted, breaches, samples = [], {}, [], 0
    for k in keys:
        level = routes[k]['level']
        if canary._count(routes[k]['mismatches']):
            breaches.append(f'parity:{k}')
        samples += canary._count(routes[k]['samples'])
        if level == 'unobserved':
            thin.append(f'unobserved:{k} (incumbent {canary._count(routes[k]["incumbent_requests"])})')
            if k in accept_unobserved:
                accepted[thin[-1]] = k
        elif level == 'unpaired':
            thin.append(f'unpaired:{k}')
        elif level not in ('url', 'pattern'):
            raise ValueError(f'unknown parity level {level!r} for {k}')
    if 'maxPodRestarts' in limits:
        pods = observation['pods']
        if canary._count(pods['restarts']) > limits['maxPodRestarts'] or (
                canary._count(pods['max_memory_bytes']) > limits['maxMemoryRatio'] * canary._count(pods['memory_limit_bytes'])):
            breaches.append('pods')
    # Load-balancer logs carry status codes, not bodies or headers: the per-route status
    # mismatches above are the whole live parity check (the pre-merge parity suite owns bodies).
    observation = {**observation, 'parity': {'samples': samples, 'body_mismatches': 0, 'header_mismatches': 0,
                                             'canary_headers': {}}}
    result = canary.evaluate(observation, revision, weight, in_scope=observation.get('wave') == name,
                             stages=st, slo=limits, inverse=CONTRACT['inverseWeight'], thin_extra=tuple(thin),
                             served_nothing=('status_405', 'status_404'), extra_breaches=tuple(breaches))
    result['routes'] = {k: routes[k]['level'] for k in keys}
    result['accepted_unobserved'] = []
    covered = set(accepted)
    if samples == 0 and len(accepted) == len(keys):
        covered.add('parity')  # every route unobserved and accepted: no sample can exist
    if result['decision'] == 'HOLD' and accepted and set(result['reasons']) <= covered:
        nxt = 'SERVING' if weight == st[-1] else 'ADVANCE'
        result.update(decision=nxt, to_weight=weight if nxt == 'SERVING' else st[st.index(weight) + 1],
                      accepted_unobserved=[accepted[r] for r in result['reasons'] if r in accepted], reasons=[])
    return result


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
    p.add_argument('--python-documents', type=Path, metavar='DOCS.json',
                   help='{path: document} of Python\'s public discovery documents, for a wave with unitPreconditions')
    p.add_argument('--accept-low-traffic', default='', metavar='WHO',
                   help='who accepted planning a wave below the request floor (echoed on stderr)')
    r = sub.add_parser('guard')
    r.add_argument('snapshot', type=Path)
    r.add_argument('manifest', type=Path)
    g = sub.add_parser('gate')
    g.add_argument('observation', type=Path)
    g.add_argument('--wave', required=True)
    g.add_argument('--revision', required=True)
    g.add_argument('--weight', type=int, required=True)
    g.add_argument('--accept-unobserved', action='append', default=[], metavar='"METHOD pattern"',
                   help='accept one unobserved route (repeatable); echoed in the result')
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
            result = plan(json.loads(args.snapshot.read_text()), args.wave, args.from_weight, args.to_weight,
                          args.accept_low_traffic,
                          json.loads(args.python_documents.read_text()) if args.python_documents else None)
            if args.accept_low_traffic and low_traffic(wave(args.wave)):
                print(f'low traffic accepted by: {args.accept_low_traffic}', file=sys.stderr)
        else:
            result = gate(json.loads(args.observation.read_text()), args.wave, args.revision, args.weight,
                          tuple(args.accept_unobserved))
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
