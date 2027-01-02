"""Compute route states from serving-revision exports. No registry or cloud access.

Hazards are read from this checkout, never from a checklist: routers that desktop-backend also
mounts, paths that Kubernetes probes, and handlers that are still declared. The sources are parsed,
not imported. A construct the parser cannot follow in the desktop app raises instead of being skipped.
"""

from __future__ import annotations

import argparse
import ast
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import json
from pathlib import Path
import sys
from typing import NamedTuple

import canary
import inversion
import urlmap
import wave_plan

ROOT = Path(__file__).resolve().parents[2]
GOLDENS = ROOT / 'parity/port_goldens/units.json'
REPO = ROOT.parent
POLICY = Path(__file__).with_name('graduate_policy.json')
KINDS = {'killed', 'unequal', 'partial_slice'}
DEFAULT_TIER = 2  # fail closed: an unclassified route takes the longer gate
VERBS = {'get', 'head', 'post', 'put', 'patch', 'delete', 'options'}
PROBES = ('livenessProbe', 'readinessProbe', 'startupProbe')


def key(route):
    method, path = route.split(' ', 1)
    return method + ' ' + inversion.pattern(path)


class Policy(NamedTuple):
    tiers: dict  # route key -> 1 or 2
    excluded: dict  # route key -> why `next` must skip it
    unmapped: list  # kill ids with no recorded route


def policy(path=POLICY):
    raw = json.loads(Path(path).read_text())
    tiers = {key(route): tier for route, tier in raw['tiers'].items()}
    if any(type(tier) is not int or tier not in (1, 2) for tier in tiers.values()):
        raise ValueError('a route tier must be 1 or 2')
    excluded, unmapped = {}, []
    for entry in raw['exclusions']:
        if entry['kind'] not in KINDS or not entry['id'] or not entry['reason']:
            raise ValueError(f"invalid exclusion {entry['id']!r}")
        if not entry['routes']:
            unmapped.append(entry['id'])
        for route in entry['routes']:
            excluded[key(route)] = f"{entry['kind']} {entry['id']}: {entry['reason']}"
    return Policy(tiers, excluded, unmapped)


class Unreadable(ValueError):
    """A route declaration that static analysis cannot resolve."""


def _value(node, names):
    if isinstance(node, ast.Name) and node.id in names:
        return names[node.id]
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError) as e:
        raise Unreadable(f'line {node.lineno}: {ast.unparse(node)}') from e


def _argument(call, index, name, default=None):
    if any(isinstance(a, ast.Starred) for a in call.args) or any(k.arg is None for k in call.keywords):
        raise Unreadable(f'line {call.lineno}: {ast.unparse(call)}')
    if len(call.args) > index:
        return call.args[index]
    found = next((k.value for k in call.keywords if k.arg == name), default)
    if found is None:
        raise Unreadable(f'line {call.lineno}: {ast.unparse(call)} has no {name}')
    return found


def module_routes(path, strict):
    """{router variable: {(method, path)}}. Only `strict` refuses a declaration it cannot resolve."""
    tree = ast.parse(path.read_text(), str(path))
    names, prefixes, nested = {}, {}, []
    for node in tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        for target in targets:
            if not isinstance(target, ast.Name) or node.value is None:
                continue
            if isinstance(node.value, ast.Call) and ast.unparse(node.value.func).split('.')[-1] == 'APIRouter':
                prefixes[target.id] = next((k.value for k in node.value.keywords if k.arg == 'prefix'), ast.Constant(''))
            else:
                try:
                    names[target.id] = ast.literal_eval(node.value)
                except (ValueError, TypeError):
                    pass
    found = {name: set() for name in prefixes}
    for call in (n for n in ast.walk(tree) if isinstance(n, ast.Call)):  # decorators are calls too
        func = call.func
        if not (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id in prefixes):
            continue
        router = func.value.id
        try:
            if func.attr in VERBS:
                methods = [func.attr]
            elif func.attr in ('websocket', 'websocket_route', 'add_api_websocket_route'):
                methods = ['GET']  # the handshake, as python_routes.py dumps it
            elif func.attr in ('api_route', 'add_api_route'):
                methods = _value(_argument(call, 99, 'methods', ast.Constant(('GET',))), names)
            elif func.attr == 'include_router':
                child = _argument(call, 0, 'router')
                if not isinstance(child, ast.Name) or child.id not in prefixes:
                    raise Unreadable(f'line {call.lineno}: {ast.unparse(call)}')
                nested.append((router, child.id, _value(_argument(call, 99, 'prefix', ast.Constant('')), names)))
                continue
            elif func.attr in ('exception_handler', 'middleware', 'on_event'):
                continue
            else:
                raise Unreadable(f'line {call.lineno}: {ast.unparse(call)}')
            template = _value(_argument(call, 0, 'path'), names)
            prefix = _value(prefixes[router], names)
            found[router] |= {(m.upper(), prefix + template) for m in methods}
        except Unreadable as e:
            if strict:
                raise ValueError(f'cannot read routes of {path}: {e}') from e
    for parent, child, prefix in reversed(nested):
        found[parent] |= {(m, _value(prefixes[parent], names) + prefix + p) for m, p in found[child]}
    return found


def _router_modules(tree):
    """{local name: module under backend/routers} of `from routers import ...`."""
    return {a.asname or a.name: a.name for n in ast.walk(tree)
            if isinstance(n, ast.ImportFrom) and n.module == 'routers' for a in n.names}


def desktop_mounts(backend):
    """{(module, router variable): include prefix} that desktop_backend.py serves."""
    path = backend / 'desktop_backend.py'
    tree = ast.parse(path.read_text(), str(path))
    modules, mounts = _router_modules(tree), {}
    for call in (n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)):
        if call.func.attr in ('add_api_route', 'add_route', 'mount'):
            raise ValueError(f'cannot read mounts of {path}: line {call.lineno}: {ast.unparse(call)}')
        if call.func.attr != 'include_router':
            continue
        try:
            router = _argument(call, 0, 'router')
            if not (isinstance(router, ast.Attribute) and isinstance(router.value, ast.Name)
                    and router.value.id in modules):
                raise Unreadable(f'line {call.lineno}: {ast.unparse(call)}')
            mounts[modules[router.value.id], router.attr] = _value(_argument(call, 99, 'prefix', ast.Constant('')), {})
        except Unreadable as e:
            raise ValueError(f'cannot read mounts of {path}: {e}') from e
    if not mounts:
        raise ValueError(f'no router mounts found in {path}')
    return mounts


def main_mounts(backend):
    """{(module, router variable)} that app_roles.py mounts on the main backend."""
    path = backend / 'app_roles.py'
    tree = ast.parse(path.read_text(), str(path))
    modules, mounts = _router_modules(tree), set()
    for call in ast.walk(tree):
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == 'Mount'):
            continue
        module = _argument(call, 0, 'router_module')
        if not isinstance(module, ast.Name):
            raise ValueError(f'cannot read mounts of {path}: line {call.lineno}: {ast.unparse(call)}')
        mounts.add((modules.get(module.id, module.id), _value(_argument(call, 1, 'attr', ast.Constant('router')), {})))
    if not mounts:
        raise ValueError(f'no router mounts found in {path}')
    return mounts


def probe_paths(charts):
    """{path: values file} that Kubernetes probes on pods of the Python backend image in production.

    A file that names another image (pusher, parakeet) probes its own server. One that names no
    image may overlay the backend, so its probes count.
    """
    import yaml

    found = {}

    def walk(node, source):
        if isinstance(node, list):
            for item in node:
                walk(item, source)
        elif isinstance(node, dict):
            for name, item in node.items():
                get = item.get('httpGet') if name in PROBES and isinstance(item, dict) else None
                if get:
                    found.setdefault(get['path'].split('?', 1)[0], source)
                walk(item, source)

    files = [f for f in sorted(charts.rglob('*values*.yaml')) if 'prod' in f.name]
    if not files:
        raise ValueError(f'no production values files under {charts}')
    for f in files:
        for doc in yaml.safe_load_all(f.read_text()):
            image = doc.get('image') if isinstance(doc, dict) else None
            repository = image.get('repository') if isinstance(image, dict) else None
            if not repository or repository.rsplit('/', 1)[-1] == 'backend':
                walk(doc, f.relative_to(charts).as_posix())
    return found


class Checkout(NamedTuple):
    shared: dict  # route key -> router that the main backend and desktop-backend both mount
    probes: dict  # path -> values file
    declared: dict  # route key -> file that still declares a main-backend handler


@lru_cache
def checkout(repo=REPO):
    backend = Path(repo) / 'backend'
    desktop, main_app = desktop_mounts(backend), main_mounts(backend)
    shared, declared = {}, {}
    for (module, attr), prefix in desktop.items():
        # A router only desktop-backend mounts (desktop_deprecated) has its own handlers. Deleting
        # the main backend's handler of the same path does not touch them.
        if (module, attr) not in main_app:
            continue
        routes = module_routes(backend / 'routers' / f'{module}.py', strict=True)
        if attr not in routes:
            raise ValueError(f'routers/{module}.py has no router {attr}')
        shared.update({key(f'{m} {prefix}{p}'): f'{module}.{attr}' for m, p in routes[attr]})
    for f in sorted((backend / 'routers').rglob('*.py')):
        for attr, routes in module_routes(f, strict=False).items():
            if (f.stem, attr) in desktop and (f.stem, attr) not in main_app:
                continue
            for method, path in routes:
                if path.startswith('/'):
                    declared.setdefault(key(f'{method} {path}'), f.relative_to(repo).as_posix())
    return Checkout(shared, probe_paths(backend / 'charts'), declared)


def graduated():
    """Routes waves.json and canary.json mark graduated: the planner refuses to ramp them back."""
    routes = {key(route) for w in wave_plan.WAVES.values() for route in wave_plan.graduated(w)}
    if canary.CONTRACT.get('graduated'):
        routes.add(key(f"{canary.CONTRACT['method']} {canary.CONTRACT['path']}"))
    return routes


def weight(target):
    if 'service' in target:
        return 100 if target['service'] == canary.TARGET else 0
    splits = target['routeAction']['weightedBackendServices']
    return 100 * sum(s['weight'] for s in splits if s['backendService'] == canary.TARGET) / sum(
        s['weight'] for s in splits)


def states(snapshot, apid, python, evidence, now, repo=REPO):
    """A wave is a request slice. Its weight alone cannot establish qualification."""
    matcher = canary._matcher(snapshot)
    rules, source, marked = policy(), checkout(repo), graduated()
    inversion.inventory(apid, python)
    py, go = ({key(f"{r['method']} {r['path']}"): r['path'] for r in rows} for rows in (python, apid))
    goldens = {key(route) for unit in json.loads(GOLDENS.read_text())['units'].values() for route in unit['routes']}
    slices = {}
    for w in wave_plan.WAVES.values():
        # Include Python exceptions even when no guarded request appeared in
        # the observed window. P2 and D1 share a route but have separate guards.
        guards = [*w.get('guards', []), *w.get('beforePollGuards', [])]
        for r in [*w['routes'], *guards]:
            k = key(wave_plan.route_key(r))
            p = wave_plan.url_path(r)
            sample = urlmap.predicate_sample(urlmap.sample(p), wave_plan.predicates(r))
            slices.setdefault(k, []).append(sample)
        predicates = [(g['method'], wave_plan.url_path(g), wave_plan.predicates(g)) for g in guards]
        for r, route_spec in zip(w['routes'], wave_plan.routes(w)):
            for _, sample in urlmap.guarded_requests([route_spec], predicates):
                slices[key(wave_plan.route_key(r))].append(sample)
    observations = {key(k): v for k, v in evidence.get('routes', {}).items()}
    if observations.keys() - (py.keys() | go.keys()):
        raise ValueError('evidence for unknown routes')
    for k in sorted(py.keys() | go.keys()):
        method, canonical = k.split(' ', 1)
        route = method + ' ' + (py.get(k) or go[k])
        samples = [canonical.replace('**', 'a/b').replace('*', 'sample'), *slices.get(k, [])]
        weights = [weight(urlmap.resolve(matcher, method, *urlmap._request(s))) for s in samples]
        traffic = max(weights)
        obs = observations.get(k, {})
        green = obs.get('oracleGreen') is True and k in goldens
        if k not in go:
            if traffic:
                raise ValueError(f'{route} routes to Go without a Go handler')
            state = 'python_only'
        elif traffic == 100 and min(weights) == 100:
            state = 'python_deleted' if k not in py else 'go_100'
        elif traffic:
            state = 'go_10'
        else:
            state = 'oracle_green' if green else 'go_dark'
        attested = obs.get('qualifiedAt')
        requests = obs.get('goRequests', 0)
        # No traffic is not a failure. Such a route qualifies by parity replay instead (SCA-10339).
        proven = requests > 0 or obs.get('parityReplayGreen') is True
        qualified = overdue = False
        if attested:
            # This timestamp attests ALL item 2 gates. A 100% wave or the
            # presence of a golden alone never starts the 24-hour clock.
            since = datetime.fromisoformat(attested.replace('Z', '+00:00'))
            if since > now or min(weights) != 100 or obs.get('pythonRequests') != 0:
                raise ValueError(f'inconsistent qualification for {route}')
            qualified = proven
            overdue = qualified and now - since >= timedelta(hours=24)
        replay = state == 'go_100' and not proven and bool(attested or obs.get('goRequests') == 0)
        probe = source.probes.get(canonical) if method in ('GET', 'HEAD') else None
        # The python dump proves the handler is gone, unless this checkout still declares it (a dump
        # of one role or an older revision). A switch may remain until the route is marked graduated.
        cleanup = None
        if state == 'python_deleted':
            if probe:
                cleanup = f'move the Kubernetes probe in {probe}: its Python handler is gone'
            elif obs.get('cleanupVerified') is not True:
                if k in source.declared:
                    cleanup = f'reconcile the python dump: {source.declared[k]} still declares the handler'
                elif obs.get('cleanupVerified') is False or (qualified and k not in marked):
                    cleanup = 'verify switch and fallback removal'
        done = state == 'python_deleted' and cleanup is None
        held = rules.excluded.get(k) or obs.get('exclude')
        if not held and probe and state not in ('go_10', 'python_deleted'):
            held = f'probed: {probe} probes this path on the Python pods'
        if not held and state == 'go_10' and k in py and set(weights) == {0, 100}:
            held = 'partial_slice: the routed slice is at 100% and Python serves the rest'
        desktop = obs.get('desktopRequests')
        unused = type(desktop) is int and desktop == 0
        yield dict(route=route, state=state, weight=traffic, golden=k in goldens, overdue=overdue and not done,
                   pending='qualifiedAt' in obs and attested is None and not replay,
                   qualified=qualified, done=done, requests=requests + obs.get('pythonRequests', 0),
                   tier=rules.tiers.get(k, DEFAULT_TIER), held=held or None, cleanup=cleanup,
                   parityReplayRequired=replay, desktopMount=None if unused else source.shared.get(k))


def next_action(rows):
    """R-20261222-01 item 5 takes precedence over volume and new work. Held routes are never picked."""
    remaining = [r for r in rows if not r['done']]
    if not remaining:
        return 'No remaining routes'
    candidates = [r for r in remaining if not r.get('held')]
    if not candidates:
        return f'No actionable routes ({len(remaining)} held, see list)'
    overdue = [r for r in candidates if r['overdue']]
    # Unknown graduation eligibility must be checked before recommending a port.
    graduate = [r for r in candidates if r['state'] in ('go_100', 'python_deleted') and not r.get('pending')]
    eligible = [r for r in candidates if not r.get('pending') or r['state'] not in ('go_100', 'python_deleted')]
    r = min(overdue or graduate or eligible or candidates, key=lambda r: (-r['requests'], r['route']))
    gate = f"(Tier {r.get('tier', DEFAULT_TIER)})"
    desktop = r.get('desktopMount')
    if r.get('parityReplayRequired'):
        graduation = 'parity_replay_required: no Go traffic, qualify by parity replay (SCA-10339)'
    elif not r['qualified']:
        graduation = f'verify graduation gates {gate}'
    elif desktop:
        graduation = (f'move the handler from {desktop} to a desktop_only router, which unmounts it from backend only. '
                      'Keep the module: desktop-backend still serves it')
    else:
        graduation = 'review graduation'
    action = {
        'python_only': 'port to Go',
        'go_dark': 'run oracle' if r['golden'] else 'add oracle coverage',
        'oracle_green': (f'prepare reviewed desktop_only unmount PR before ramp (desktop-backend still mounts {desktop})'
                         if desktop else 'prepare reviewed deletion PR before ramp'),
        'go_10': f'check ramp gate {gate}',
        'go_100': graduation,
        'python_deleted': r.get('cleanup') or 'verify switch and fallback removal',
    }[r['state']]
    return f"{'OVERDUE ' if overdue else ''}{r['route']} [{r['state']}] {action}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['next', 'list'])
    for name in ('map', 'apid', 'python'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--evidence', type=Path, help='revision-bound oracle, traffic and qualification observations')
    parser.add_argument('--revision', help='serving SHA used to export both inventories')
    args = parser.parse_args()
    try:
        evidence = json.loads(args.evidence.read_text()) if args.evidence else {}
        if args.evidence and (not args.revision or evidence['revision'] != args.revision):
            raise ValueError('evidence must match --revision')
        rows = list(states(*(json.loads(f.read_text()) for f in (args.map, args.apid, args.python)),
                           evidence, datetime.now(timezone.utc)))
        for name in policy().unmapped:
            print(f'warning: {name} is killed but {POLICY.name} records no route for it', file=sys.stderr)
        print(next_action(rows) if args.command == 'next' else json.dumps(rows, indent=2))
    except (ImportError, KeyError, SyntaxError, TypeError, ValueError, OSError) as e:
        parser.error(str(e))


if __name__ == '__main__':
    main()
