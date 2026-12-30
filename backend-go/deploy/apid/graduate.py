"""Compute route states from serving-revision exports. No registry or cloud access."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import canary
import inversion
import urlmap
import wave_plan

ROOT = Path(__file__).resolve().parents[2]
GOLDENS = ROOT / 'parity/port_goldens/units.json'


def key(route):
    method, path = route.split(' ', 1)
    return method + ' ' + inversion.pattern(path)


def weight(target):
    if 'service' in target:
        return 100 if target['service'] == canary.TARGET else 0
    splits = target['routeAction']['weightedBackendServices']
    return 100 * sum(s['weight'] for s in splits if s['backendService'] == canary.TARGET) / sum(
        s['weight'] for s in splits)


def states(snapshot, apid, python, evidence, now):
    """A wave is a request slice. Its weight alone cannot establish qualification."""
    matcher = canary._matcher(snapshot)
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
        qualified = obs.get('qualifiedAt')
        overdue = False
        if qualified:
            # This timestamp attests ALL item 2 gates. A 100% wave or the
            # presence of a golden alone never starts the 24-hour clock.
            since = datetime.fromisoformat(qualified.replace('Z', '+00:00'))
            if (since > now or min(weights) != 100 or obs.get('pythonRequests') != 0
                    or not obs.get('goRequests', 0) > 0):
                raise ValueError(f'inconsistent qualification for {route}')
            overdue = now - since >= timedelta(hours=24)
        # A deleted handler can still have a switch or fallback awaiting cleanup.
        done = state == 'python_deleted' and obs.get('cleanupVerified') is True
        if done:
            overdue = False
        yield dict(route=route, state=state, weight=traffic, golden=k in goldens, overdue=overdue,
                   pending='qualifiedAt' in obs and qualified is None,
                   qualified=bool(qualified), done=done, requests=obs.get('goRequests', 0) + obs.get('pythonRequests', 0))


def next_action(rows):
    """R-20261222-01 item 5 takes precedence over volume and new work."""
    candidates = [r for r in rows if not r['done']]
    if not candidates:
        return 'No remaining routes'
    overdue = [r for r in candidates if r['overdue']]
    # Unknown graduation eligibility must be checked before recommending a port.
    graduate = [r for r in candidates if r['state'] in ('go_100', 'python_deleted') and not r.get('pending')]
    eligible = [r for r in candidates if not r.get('pending') or r['state'] not in ('go_100', 'python_deleted')]
    r = min(overdue or graduate or eligible or candidates, key=lambda r: (-r['requests'], r['route']))
    action = {
        'python_only': 'port to Go',
        'go_dark': 'run oracle' if r['golden'] else 'add oracle coverage',
        'oracle_green': 'prepare reviewed deletion PR before ramp',
        'go_10': 'check ramp gate',
        'go_100': 'review graduation' if r['qualified'] else 'verify graduation gates',
        'python_deleted': 'verify switch and fallback removal',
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
        print(next_action(rows) if args.command == 'next' else json.dumps(rows, indent=2))
    except (KeyError, TypeError, ValueError, OSError) as e:
        parser.error(str(e))


if __name__ == '__main__':
    main()
