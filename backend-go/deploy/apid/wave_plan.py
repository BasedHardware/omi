"""Stage whole domain-unit waves of apid's read-only routes on api.omi.me.

The update-policy canary (canary.py) moves one path through 0, 1, 10, 50 and 100. A wave moves
every path in one waves.json entry at once through 0, 10 and 100 (or the wave's own `stages`), with the same instant inverse
to 0 (ruling event:ev-73f94d3ea8b259915710). A wave holding a graduated route (its Python handler is
deleted) has no inverse and stays at 100. Pure functions; no cloud reads or writes. The
deployer supplies the URL-map snapshot, the route dumps and the observations (wave_observe.py), and applies the
printed patch itself behind the map fingerprint.

  python3 wave_plan.py audit APID_ROUTES.json PYTHON_ROUTES.json
  python3 wave_plan.py values --wave 2A
  python3 wave_plan.py backend-env-names --wave W   # names to read on backend for a conversation-read wave
  python3 wave_plan.py drift MAP.json --backend-env ENV.json   # routed waves vs the serving backend; exit 1 on drift
  python3 wave_plan.py current URLMAP.json --wave 2A
  python3 wave_plan.py plan URLMAP.json --wave 2A --from-weight 0 --to-weight 10
  python3 wave_plan.py gate OBSERVATION.json --wave 2A --revision <40 hex> --weight 10 [--accept-unobserved "GET /x" ...]
  python3 wave_plan.py guard URLMAP.json MANIFEST.yaml   # gcp_backend.yml apid-install/rollback
  python3 wave_plan.py convert URLMAP.json > CONVERTED.json
  python3 wave_plan.py diff URLMAP.json CONVERTED.json [--apid APID_ROUTES.json --python PYTHON_ROUTES.json]
  python3 wave_plan.py restore SAVED.json LIVE.json [--apid-manifest MANIFEST.yaml] > ROLLBACK.json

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
from datetime import datetime
from pathlib import Path
import re
import sys

import canary
import urlmap

CONTRACT = json.loads((Path(__file__).parent / 'waves.json').read_text())
STAGES = tuple(CONTRACT['stages'])
WAVES = {w['name']: w for w in CONTRACT['waves']}
SLO = {**canary.CONTRACT['slo'], **CONTRACT['sloOverrides']}


def stages(w: dict) -> tuple:
    """A wave's stages: the contract default (0, 10, 100) unless the wave names its own."""
    return tuple(w.get('stages', CONTRACT['stages']))


# The first stage's window: 10% for canary.json's `minWindowMinutes` (15; ruling: R-20261215-01).
# A wave needs half the requests that window should see, between these bounds (lead decision on
# SCA-9164, 2026-12-15). A stage that has not reached its minimum holds until it does: the
# request count is the clock, not the hour.
FIRST_STAGE_WEIGHT = 0.10
MIN_REQUESTS_FLOOR, MIN_REQUESTS_CEILING = 10, 300
# A wave that cannot show the floor within an hour at 10% (the longest Tier-2 hold the ruling
# allows) plans forward only with a named acceptance.
LOW_TRAFFIC_HORIZON_MINUTES = 60


# Logging keeps only this share of 2xx/3xx and 429 request entries (the `_Default` sink exclusions
# `cost-audit-alb-success-sample`, `cost-audit-cloud-run-success-sample` and `cost-request-429-sample`,
# sample(insertId, 0.9)) and every other 4xx/5xx. Cloud Armor denies (`cost-lb-armor-deny-sample`,
# also a tenth) never reach Cloud Run, so the sink's counts hold none of them. wave_observe.py counts the rows Logging kept, so a stage's request minimum is
# sized in kept rows, while `dailyRequests` holds the true volume from the BigQuery request sink.
LOGGED_SUCCESS_SHARE = 0.10


def logged_daily(w: dict) -> float:
    """The rows Logging keeps of the wave's 24 h traffic: a tenth of the successes and 429s, every other error."""
    daily = w['dailyRequests']
    if 'loggedEstimate' in daily:
        return daily['loggedEstimate']
    if w.get('name') == 'sync-upload' and 'successes' not in daily:
        return daily['count'] * LOGGED_SUCCESS_SHARE
    return daily['count'] - (daily['successes'] + daily['throttled']) * (1 - LOGGED_SUCCESS_SHARE)


def expected_requests(w: dict, minutes: float | None = None) -> float:
    """Logged rows the 10% stage should show in `minutes` (default: the gate's minimum window):
    what wave_observe.py can count."""
    minutes = SLO['minWindowMinutes'] if minutes is None else minutes
    return logged_daily(w) / 24 * (minutes / 60) * FIRST_STAGE_WEIGHT


def low_traffic(w: dict) -> bool:
    """Below the floor within an hour no window can show a clean sample: plans need a named acceptance."""
    return expected_requests(w, LOW_TRAFFIC_HORIZON_MINUTES) < MIN_REQUESTS_FLOOR


def slo(w: dict) -> dict:
    """canary.json's limits, the wave-wide overrides, the wave's sized request minimum, then the
    wave's own (a long poll's p99)."""
    sized = min(MIN_REQUESTS_CEILING, max(MIN_REQUESTS_FLOOR, int(expected_requests(w) / 2)))
    return {**SLO, 'minCanaryRequests': sized, **w.get('slo', {})}


def route_key(route: dict) -> str:
    return f"{route['method']} {route['pattern']}"


def graduated(w: dict) -> list[str]:
    """The wave's routes whose Python handlers are deleted: apid is their only backend."""
    return [route_key(r) for r in w['routes'] if r.get('graduated')]


def url_path(route: dict) -> str:
    """The URL-map path for a route: the exact pattern, or a reviewed `prefix/*` for a templated one."""
    path = route.get('urlPath', route['pattern'])
    if route.get('unit') == 'synchttp-held-manifest' and (route['method'], path) != ('GET', '/v2/sync-local-files/held-audio'):
        raise ValueError('held-manifest requires the exact GET list path')
    if route.get('unit') == 'developer-cards' and (route['method'], path) != ('GET', '/v1/dev/user/conversations'):
        raise ValueError('developer cards require the exact conversation GET')
    if route.get('unit') == 'synchttp-status-poll' and (route['method'] != 'GET' or path != urlmap.STATUS_POLL):
        raise ValueError('status-poll requires the reviewed GET handle regex')
    return path


def wave(name: str) -> dict:
    if name not in WAVES:
        raise ValueError(f'unknown wave {name!r}')
    return WAVES[name]


def paths(w: dict) -> list[str]:
    return sorted({url_path(r) for r in w['routes']})


def incumbent(w: dict) -> str:
    return canary.ROOT + w.get('incumbentBackendService', canary.CONTRACT['incumbentBackendService'])


def rule(w: dict, weight: int) -> dict:
    """One path rule carries the whole wave, so a stage is a single rule and so is its inverse."""
    if weight == 100:
        return {'paths': paths(w), 'service': canary.TARGET}
    weights = [{'backendService': canary.INCUMBENT, 'weight': 100 - weight},
               {'backendService': canary.TARGET, 'weight': weight}]
    return {'paths': paths(w), 'routeAction': {'weightedBackendServices': weights}}


PREDICATES = ('queryParameterMatches', 'headerMatches')


def predicates(route: dict) -> dict:
    """A route's query and header predicates (URL-map form), ANDed with its method and path."""
    return {k: route[k] for k in PREDICATES if route.get(k)}


def routes(w: dict) -> list[tuple[str, str, dict]]:
    return [(r['method'], url_path(r), predicates(r)) for r in w['routes']]


def guards(w: dict) -> list[tuple[str, str, dict]]:
    """A wave's guards: requests on its paths that stay on Python whatever the wave's weight
    (`urlmap.guard_rule`), as {method, pattern, queryParameterMatches/headerMatches}."""
    return [(g['method'], url_path(g), predicates(g)) for g in w.get('guards', [])]


def guard_priority(name: str) -> int:
    """Between the previous wave's slot and this wave's: above its own rule."""
    return priority(name) - 5


def priority(name: str) -> int:
    """Route-rule priority of a wave: below update-policy's, above every converted rule."""
    return 100 + 10 * list(WAVES).index(name)


def description(name: str) -> str:
    return f'apid wave {name}'


def managed() -> list[dict]:
    """apid's rules for `urlmap.convert`: update-policy and every wave, with their route-rule slots."""
    return [{'paths': [canary.PATH], 'priority': canary.PRIORITY, 'description': canary.DESCRIPTION},
            *({'paths': paths(w), 'priority': priority(n), 'description': description(n)} for n, w in WAVES.items() if 'incumbentBackendService' not in w)]


def _path_mode(w: dict) -> None:
    if 'incumbentBackendService' in w:
        raise ValueError('path rules cannot express a method-only split over an incumbent rule')
    bad = [p for p in paths(w) if not urlmap.path_rule_expressible(p)]
    bad += [f"{r['method']} {url_path(r)} {sorted(predicates(r))}" for r in w['routes'] if predicates(r)]
    bad += [f"guard {g['method']} {url_path(g)}" for g in w.get('guards', [])]
    if bad:
        raise ValueError(f'path rules cannot express {bad}; convert api.omi.me to route rules first')


def _probe(path: str) -> str:
    return path[:-1] + 'probe' if path.endswith('/*') else path


def _under(path: str, prefix_rule: str) -> bool:
    return prefix_rule.endswith('/*') and path.startswith(prefix_rule[:-1])


def before_poll_rule(w: dict, incumbent: str) -> dict:
    """Translations and literal paths stay on Python even when P2 is already serving."""
    early = [(g['method'], url_path(g), predicates(g)) for g in w['beforePollGuards']]
    return urlmap.guard_rule(early, priority('P2') - 1, description(w['name']) + ' before P2', incumbent)


def _split_detail(matcher: dict, name: str) -> tuple[dict, list]:
    """P2 owns only its poll. Set aside D1's validated catch-all while inspecting or
    replacing P2, leaving its status_poll presence guard as P2's Python fallback."""
    if name != 'P2':
        return matcher, []
    detail = [r for r in matcher['routeRules'] if r.get('description') == description('D1')]
    if detail:
        _route_weight(matcher, 'D1')
    return {**matcher, 'routeRules': [r for r in matcher['routeRules'] if r not in detail]}, detail


def _route_weight(matcher: dict, name: str) -> int:
    w = wave(name)
    view, _ = _split_detail(matcher, name)
    weight = urlmap.managed_weight(view, routes(w), priority(name), description(name), stages(w),
                                   incumbent(w), canary.TARGET, guards(w), guard_priority(name),
                                   method_only='incumbentBackendService' in w)
    if 'beforePollGuards' in w:
        expected = before_poll_rule(w, canary.INCUMBENT)
        live = [r for r in matcher['routeRules'] if r.get('description') == expected['description']
                or r['priority'] == expected['priority']]
        if live != ([expected] if weight else []):
            raise ValueError('D1 requires its reviewed guards before P2 at every nonzero weight')
    return weight


def current_weight(snapshot: dict, name: str) -> int:
    """The wave's live stage. Refuses drift, collisions and paths that do not reach their incumbent."""
    w = wave(name)
    own = set(paths(w))
    matcher = canary._matcher(snapshot)
    if urlmap.mode(matcher) == 'route':
        return _route_weight(matcher, name)
    rules = matcher.get('pathRules', [])
    touching = [r for r in rules if own & set(r['paths'])]
    try:
        _path_mode(w)
    except ValueError:
        if touching and ('incumbentBackendService' not in w or any(r.get('service') != incumbent(w) for r in touching)):
            raise
        return 0  # path rules cannot hold this wave, so it is not live; planning it still refuses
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


FALSE_WORDS = frozenset(('0', 'false', 'off', 'no'))  # backend/config/refactor_modes.py _FALSE


def route_preconditions(w: dict) -> list[tuple[str, dict]]:
    """The route preconditions that apply to wave `w`: each names routes, and applies when the
    wave serves any of them."""
    keys = {route_key(r) for r in w['routes']}
    return [(n, pre) for n, pre in CONTRACT.get('routePreconditions', {}).items() if keys & set(pre['routes'])]



def _utc(value: str) -> datetime:
    """An RFC 3339 time with a zone (Kubernetes and the window both write Z)."""
    t = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if t.tzinfo is None:
        raise ValueError(f'{value!r} has no time zone')
    return t


CAPTURE_POLL = [{'name': 'statuses', 'exactMatch': 'in_progress'}, {'name': 'limit', 'exactMatch': '1'},
                {'name': 'offset', 'exactMatch': '0'}]


def home_index_names(w: dict) -> list[str]:
    """The Home index switch and percent, for a wave that routes any list but the capture poll. The default
    Home list is the only read that asks whether its owner is on the index; other waves only report them."""
    if any(r['pattern'] == '/v1/conversations' and r.get('queryParameterMatches') != CAPTURE_POLL for r in w['routes']):
        return ['OMI_HOME_VISIBILITY_INDEX_ENABLED', 'OMI_HOME_VISIBILITY_INDEX_PERCENT']
    return []


def backend_env_names(w: dict) -> list[str]:
    """Every name the operator reads on the serving backend revisions for wave `w`'s drift check."""
    names = set()
    for _, pre in route_preconditions(w):
        rules = pre['backendEnv']
        for kind in ('holdAtZeroIfSet', 'unset', 'emptyOrUnset', 'defaultOn', 'off', 'modeOff', 'sameAsApid', 'reported', 'secretRefs'):
            names.update(rules.get(kind, []))
        if 'levers' in rules:
            names.add(rules['levers']['name'])
    return sorted(names)


def lever(raw: str | None, key: str) -> int:
    """One FIRESTORE_READ_LEVERS percentage as cmd/apid reads it: a JSON object; absent, invalid
    or out of range is 0."""
    try:
        levers = json.loads(raw) if raw and raw.strip() else {}
    except ValueError:
        return 0
    value = levers.get(key) if isinstance(levers, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 100 else 0


def backend_drift(w: dict, backend_env: dict | None) -> tuple[list[str], list[str]]:
    """(refusals, notes) for wave `w` against `backend_env`: {revision: [{name, value}]} for every
    Cloud Run backend revision with positive traffic, read at ro-prod for backend_env_names(w).
    apid's side is the wave's chart env; a name in neither is equal."""
    pres = route_preconditions(w)
    if not pres:
        return [], []
    names = backend_env_names(w)
    if not backend_env:
        raise ValueError(f'wave {w["name"]} has backend preconditions: pass --backend-env with {names} read on '
                         'every serving backend revision (README, One stage, step 1)')
    apid = {e['name']: e['value'] for e in w['env']}
    problems, notes = [], []
    for revision, entries in sorted(backend_env.items()):
        allowed = {n for _, pre in pres for n in pre['backendEnv'].get('secretRefs', [])}
        # Cloud Run omits `value` for an empty plain variable: only `valueFrom` marks a reference.
        # A name that flips between plain value and secret reference is drift, not a bad read: the
        # gate rolls back and `drift` names it (panel F3, #28730). Neither side's value is read.
        secret = {e['name'] for e in entries if 'valueFrom' in e}
        problems += [f'{revision}: {n} is a secret reference where Go reads a plain value; read no secret'
                     for n in sorted(secret - allowed)]
        problems += [f'{revision}: {n} is a plain value where a secret reference belongs; read no secret'
                     for n in sorted({e['name'] for e in entries if 'valueFrom' not in e} & allowed)]
        secret &= allowed
        env = {e['name']: e.get('value', '') for e in entries if 'valueFrom' not in e and e['name'] not in allowed}
        if {e['name'] for e in entries} - set(names):
            raise ValueError(f'{revision}: names outside the drift list: {sorted({e["name"] for e in entries} - set(names))}')
        notes += [f'{revision}: {n} comes from a secret reference; not read' for n in sorted(secret)]
        for pname, pre in pres:
            rules, at = pre['backendEnv'], f'{revision} ({pname})'
            problems += [f'{at}: {n} is set; hold {w["name"]} at 0%. {reason}'
                         for n, reason in rules.get('holdAtZeroIfSet', {}).items() if n in env]
            problems += [f'{at}: {n} is set; Go assumes it unset' for n in rules.get('unset', []) if n in env]
            problems += [f'{at}: {n} is non-empty' for n in rules.get('emptyOrUnset', []) if env.get(n, '').strip()]
            problems += [f'{at}: {n}={env[n]!r} is off; Go holds it on' for n in rules.get('defaultOn', [])
                         if n in env and env[n].strip().lower() in FALSE_WORDS]
            problems += [f'{at}: {n} must be exactly off'
                         for n in rules.get('modeOff', []) if env.get(n) != 'off']
            problems += [f'{at}: {n} must be set to a false word; Go runs as if it were off'
                         for n in rules.get('off', []) if env.get(n, '').strip().lower() not in FALSE_WORDS]
            problems += [f'{at}: {n} is {env.get(n)!r} on backend, {apid.get(n)!r} in apid\'s chart values'
                         for n in rules.get('sameAsApid', []) if env.get(n) != apid.get(n)]
            if 'levers' in rules:
                ln = rules['levers']['name']
                for key in rules['levers']['keys']:
                    py, go = lever(env.get(ln), key), lever(apid.get(ln), key)
                    if 0 < py < 100:
                        problems.append(f'{at}: {ln} {key}={py} is a partial rollout: Go has no per-uid cohort hash')
                    elif py != go:
                        problems.append(f'{at}: {ln} {key} is {py} on backend, {go} in apid\'s chart values')
            if pname == 'conversation-reads':
                problems += [f'{at}: {n} is {env.get(n)!r} on backend, {apid.get(n)!r} in apid\'s chart values'
                             for n in home_index_names(w) if env.get(n) != apid.get(n)]
            if pname == 'conversation-list-indexed-reads' and 'OMI_HOME_LIST_TRANSCRIPT_V1_PERCENT' in env:
                # The percent replay covers only this single in-progress page.
                if w['name'] != 'P1' or any(r.get('queryParameterMatches') != CAPTURE_POLL for r in w['routes']):
                    problems.append(f'{at}: OMI_HOME_LIST_TRANSCRIPT_V1_PERCENT is set outside the capture poll')
            notes += [f'{at}: {n} is {env.get(n)!r} on backend, {apid.get(n)!r} in apid (reported, not refused)'
                      for n in rules.get('reported', []) if n not in secret]
    for pname, pre in pres:
        notes += [f'by hand ({pname}): {item}' for item in pre.get('byHand', [])]
    return problems, notes


def wave_backend_env(w: dict, backend_env: dict) -> dict:
    """`backend_env` cut to wave `w`'s drift names, so one dump read for several waves checks each."""
    names = set(backend_env_names(w))
    return {revision: [e for e in entries if e['name'] in names] for revision, entries in backend_env.items()}


def routed_drift(snapshot: dict, backend_env: dict) -> dict:
    """{wave: refusals} for every wave the live map routes above weight 0 whose backend
    preconditions the serving backend no longer meets. Python reads these variables per request,
    so a backend roll can break a routed wave between stage decisions (SCA-9167)."""
    out = {}
    for w in CONTRACT['waves']:
        if not backend_env_names(w) or current_weight(snapshot, w['name']) == 0:
            continue
        problems, _ = backend_drift(w, wave_backend_env(w, backend_env))
        if problems:
            out[w['name']] = problems
    return out


def apid_compared_names(w: dict) -> list[str]:
    """Installed values that must match the plan before a forward step."""
    names = set()
    if w['name'] == 'mcp-read-post':
        names.add('APID_MCP_FALLBACK_ORIGIN')
    for pname, pre in route_preconditions(w):
        names.update(pre['backendEnv'].get('sameAsApid', []))
        if pname == 'conversation-reads':
            names.update(home_index_names(w))
        if 'levers' in pre['backendEnv']:
            names.add(pre['backendEnv']['levers']['name'])
    return sorted(names)


def manifest_env(manifest: str) -> dict:
    """The plain {name: value} env of the apid container in a rendered or stored Helm manifest."""
    import yaml

    deployments = [d for d in yaml.safe_load_all(manifest) if d and d.get('kind') == 'Deployment']
    if len(deployments) != 1:
        raise ValueError('expected one Deployment in the apid manifest')
    (container,) = deployments[0]['spec']['template']['spec']['containers']
    return {e['name']: e.get('value', '') for e in container.get('env', []) if 'valueFrom' not in e}


def apid_install_drift(w: dict, apid_manifest: str | None) -> list[str]:
    """The drift check compares backend with the wave's chart env; this proves the installed apid
    release carries that env for every compared name (`helm get manifest apid`, read-only)."""
    names = apid_compared_names(w)
    if not names:
        return []
    if apid_manifest is None:
        raise ValueError(f'wave {w["name"]} compares backend with apid: pass --apid-manifest with the installed '
                         'release (`helm get manifest apid -n prod-omi-backend`)')
    installed, wanted = manifest_env(apid_manifest), {e['name']: e['value'] for e in w['env']}
    return [f'{n} is {installed.get(n)!r} in the installed apid, {wanted.get(n)!r} in the wave'
            for n in names if installed.get(n) != wanted.get(n)]


def plan(snapshot: dict, name: str, from_weight: int, to_weight: int, low_traffic_accepted_by: str = '',
         python_documents: dict | None = None, backend_env: dict | None = None, apid_manifest: str | None = None,
         apid_timeout_seconds: int | None = None) -> dict:
    """A fingerprint-fenced patch: forward one stage at a time, or straight back to weight 0.
    On route rules it also carries the map's `tests`, regenerated for the planned matcher."""
    w = wave(name)
    st = stages(w)
    if from_weight not in st or to_weight not in st:
        raise ValueError('weight is outside the reviewed wave stages')
    if to_weight > from_weight and st.index(to_weight) != st.index(from_weight) + 1:
        raise ValueError('a forward change must advance one stage')
    if to_weight < from_weight and to_weight != CONTRACT['inverseWeight']:
        raise ValueError('a backward change must return to weight 0')
    if graduated(w) and to_weight < 100:
        # One rule carries the whole wave, so its other routes cannot move without these.
        raise ValueError(f'wave {name} cannot go below 100%: Python no longer serves {graduated(w)} '
                         '(README, Graduated routes)')
    if current_weight(snapshot, name) != from_weight:
        raise ValueError('the live wave differs from the expected stage')
    if to_weight > from_weight and low_traffic(w) and not low_traffic_accepted_by.strip():
        raise ValueError(f'wave {name} expects {expected_requests(w, LOW_TRAFFIC_HORIZON_MINUTES):.1f} requests in its 10% hour, under the '
                         f'floor of {MIN_REQUESTS_FLOOR}: plan it forward only with --accept-low-traffic "<who accepted>"')
    blocked = [f'{n}: {pre["blocked"]}' for n, pre in route_preconditions(w) if pre.get('blocked')]
    if to_weight > from_weight and blocked:
        raise ValueError(f'wave {name} serves a blocked route: ' + '; '.join(blocked))
    if to_weight > from_weight:
        if name == 'mcp-read-post' and (apid_timeout_seconds is None or apid_timeout_seconds < 130):
            raise ValueError('mcp-read-post requires --apid-timeout-seconds of at least 130 from the live apid '
                             'backend service (120s Python fallback plus 10s response grace)')
        unit_preconditions(w, python_documents)
        problems, _ = backend_drift(w, backend_env)
        problems += apid_install_drift(w, apid_manifest)
        if name in ('sync-upload', 'developer-cards'):
            check_upload_install(apid_manifest, cards=name == 'developer-cards')
        check_deletion_marks(apid_manifest, w['routes'])
        if problems:
            raise ValueError(f'wave {name}: the serving backend differs from what Go assumes:\n  ' + '\n  '.join(problems))
    boosted = sorted({r['boostedRateLimit'] for r in w['routes'] if 'boostedRateLimit' in r})
    if to_weight > from_weight and boosted and not boost_installed():
        # Without the boost apid answers 429 at 1/100 of Python's limit.
        raise ValueError(f'wave {name} spends boosted rate limits {boosted}: values-prod.yaml must carry '
                         f'rateLimitBoost={CONTRACT["incumbentRateLimitBoost"]} and the chart must pass it. ' + BOOST_CHECK)
    own = set(paths(w))
    matchers = deepcopy(snapshot['pathMatchers'])
    matcher = canary._matcher({**snapshot, 'pathMatchers': matchers})
    if urlmap.mode(matcher) == 'route':
        view, detail = _split_detail(matcher, name)
        if 'beforePollGuards' in w:
            early = before_poll_rule(w, canary.INCUMBENT)
            if not from_weight and to_weight:
                view = {**view, 'routeRules': [*view['routeRules'], early]}
        planned = urlmap.managed_plan(
            view, routes(w), priority(name), description(name), to_weight, incumbent(w), canary.TARGET,
            guards(w), guard_priority(name), method_only='incumbentBackendService' in w)
        if 'beforePollGuards' in w and not to_weight:
            planned['routeRules'] = [r for r in planned['routeRules'] if r != early]
        if detail:
            planned['routeRules'] = sorted(planned['routeRules'] + detail, key=lambda r: r['priority'])
            urlmap.check_limits(planned)
        matchers[matchers.index(matcher)] = planned
        if name == 'status-poll' and to_weight:
            # The regex quota is shared across every path matcher on this URL map.
            used = sum('regexMatch' in item for pm in matchers for rule in pm.get('routeRules', [])
                       for match in rule['matchRules']
                       for item in (match, *match.get('headerMatches', []), *match.get('queryParameterMatches', [])))
            if used > 1:
                raise ValueError('status-poll needs the URL map’s single regex slot')
        return {'fingerprint': snapshot['fingerprint'], 'pathMatchers': matchers,
                'tests': urlmap.with_tests(snapshot.get('tests', []), canary.CONTRACT['host'], planned)}
    _path_mode(w)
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


def guard(snapshot: dict, allowlist: list[str], manifest: str | None = None) -> dict:
    """The one refusal for a rolling apid install or rollback: the release about to run must
    still load every unit the URL map routes to apid. Anything else may roll while serving."""
    routed = routed_units(snapshot)
    missing = sorted(routed - set(allowlist))
    if missing:
        raise ValueError(f'the release would drop routed units {missing}; plan their routes to 0 first')
    if {'synchttp-upload', 'developer-cards'} & routed:
        check_upload_install(manifest, cards='developer-cards' in routed)
    # A graduated route has no other backend, so it cannot hold a rollback up.
    check_deletion_marks(manifest, routed_words(snapshot))
    return {'routed': sorted(routed), 'allowlist': allowlist}


# The routes of the waves that answer without the words of a stored conversation: a task, a goal, a memory, a recap or a chat
# is a record of its own. A deletion marks lines on the conversation beside it (`v3_beside_unmarked`,
# backend/database/conversation_disclosure.py), and a reader that does not know the field shows them. So each route that is
# not named here, also a new one, needs an installed apid that names it: that its reader leaves the lines out.
WITHOUT_WORDS = frozenset(' '.join(route.split()) for route in '''
    GET /v1/action-items/shared/{token},
    GET /v1/users/stats/chat-messages, GET /v2/chat-sessions, GET /v2/chat-sessions/{session_id},
    GET /.well-known/apple-developer-domain-association.txt, GET /v2/agent/status, POST /v2/agent/provision,
    POST /v2/agent/vm/stop-self,
    GET /v1/health, HEAD /v1/health, GET /v1/static-map, GET /v1/jit/knowledge-ledger/prompt-snapshot,
    GET /v1/jit/knowledge-ledger/mirror-snapshot, GET /v1/jit/rollout-decision, GET /v1/jit/trigger-snapshot,
    GET /v1/proactivity/feed, GET /v1/flags, GET /v1/trends, GET /v1/frame-requests/temporary/{request_id}/image,
    POST /v1/jit/trigger-feedback, POST /v1/jit/proactivity/reservations,
    POST /v1/proactivity/items/{item_id}/outcomes,
    GET /v1/users/me/paywall, GET /v1/users/me/trial, GET /v1/users/me/llm-usage/top-features,
    GET /v1/users/me/llm-usage/total, GET /v1/users/me/usage, GET /v1/users/me/llm-usage,
    GET /v1/folders/{folder_id},
    GET /v1/goals/all, GET /v1/goals/canonical/list, GET /v1/daily-score, GET /v1/scores, GET /v1/goals,
    GET /v1/goals/{goal_id}, GET /v1/goals/{goal_id}/detail, GET /v1/goals/{goal_id}/history,
    GET /v1/goals/{goal_id}/progress-events,
    GET /v1/advice, GET /v1/wrapped/{year},
    GET /v1/mcp/chat/wait, GET /v1/mcp, HEAD /v1/mcp, DELETE /v1/mcp, GET /v1/mcp/sse, HEAD /v1/mcp/sse,
    DELETE /v1/mcp/sse,
    GET /v3/memories/review-queue/{review_id},
    GET /v1/entities,
    GET /v1/candidates/control, POST /v1/staged-tasks/migrate, POST /v1/staged-tasks/migrate-conversation-items,
    POST /v1/action-items/restore-legacy-conversation-items, POST /v1/candidates/migrate-staged,
    GET /v1/candidates, GET /v1/candidates/{candidate_id}, GET /v1/staged-tasks,
    GET /v2/sync-local-files/held-audio,
    POST /v2/sync-local-files/receipts/wait,
    GET /v2/sync-local-files/{job_id},
    POST /v2/sync-local-files,
    GET /v1/announcements/changelogs, GET /v1/announcements/features, GET /v1/announcements/general,
    GET /v1/announcements/all, GET /v1/announcements/{announcement_id},
    GET /v2/firmware/latest, GET /v2/firmware/stable, GET /v2/firmware/version, GET /v2/desktop/appcast.xml,
    GET /v2/desktop/download/latest, GET /v2/desktop/download/beta, GET /v2/desktop/download/windows,
    GET /v2/desktop/update-feed/windows, GET /v2/desktop/releases/{release_id}, GET /v2/desktop/previews/{slug},
    GET /v2/desktop/previews/{slug}/{source_sha},
    GET /v1/daily-summaries/{summary_id}/shared,
    POST /v1/users/migration/batch-requests,
    GET /v1/users/profile, GET /v1/users/available-languages, GET /v1/users/assistant-settings,
    GET /v1/users/language, GET /v1/users/location-context-consent, GET /v1/users/private-cloud-sync,
    GET /v1/users/store-recording-permission, GET /v1/users/training-data-opt-in,
    GET /v1/users/transcription-preferences,
'''.split(',') if route.strip())


def words_key(route: dict) -> str:
    """A route as the pod names it. The app's list has a reader of its own for the polls that ask for recordings in progress."""
    key = route_key(route)
    captures = {'name': 'statuses', 'exactMatch': 'in_progress'} in route.get('queryParameterMatches', [])
    return f'{key}?statuses=in_progress' if key == 'GET /v1/conversations' and captures else key


def routed_words(snapshot: dict) -> list[dict]:
    """The routes that this map sends to apid and that Python could answer too."""
    return [r for n, w in WAVES.items() if current_weight(snapshot, n) for r in w['routes'] if not r.get('graduated')]


def check_deletion_marks(manifest: str | None, routes: list[dict]) -> None:
    """No route sends an owner's deleted lines: its reader in the installed apid must leave them out."""
    import yaml

    served = {words_key(r) for r in routes} - WITHOUT_WORDS
    if not served:
        return
    if not manifest:
        raise ValueError(f'{sorted(served)} can answer with conversations: pass --apid-manifest with the installed release')
    pods = [d['spec']['template']['metadata'] for d in yaml.safe_load_all(manifest) if d and d.get('kind') == 'Deployment']
    known = [set(((pod.get('annotations') or {}).get('omi.ai/deletion-marks') or '').split(', ')) for pod in pods]
    if unread := sorted(served.difference(*known[:1]) if len(known) == 1 else served):
        raise ValueError(f'the installed apid does not leave deleted lines out of {unread}: port the reader, name the '
                         'route in templates/apid.yaml and install that release first')


def check_upload_install(manifest: str | None, *, cards: bool = False) -> None:
    """Validate what the pod actually mounts, including the source ConfigMap."""
    import yaml

    if not manifest or 'synchttp-upload' not in manifest_allowlist(manifest):
        raise ValueError('sync upload needs the installed upload manifest')
    docs = [d for d in yaml.safe_load_all(manifest) if d]
    pod, = [d['spec']['template']['spec'] for d in docs if d.get('kind') == 'Deployment']
    container, = pod['containers']
    args = container['args']
    mounts = {m['mountPath']: m['name'] for m in container.get('volumeMounts', [])}
    volumes = {v['name']: v for v in pod.get('volumes', [])}
    source = volumes.get(mounts.get('/etc/apid'), {}).get('configMap', {})
    installed_cards = 'developer-cards' in manifest_allowlist(manifest)
    if cards and not installed_cards:
        raise ValueError('developer cards require the installed GET stamp route')
    filename = 'developer-cards.txt' if installed_cards else 'sync-upload.txt'
    config = [d['data'].get(filename, '') for d in docs if d.get('kind') == 'ConfigMap'
              and d['metadata']['name'] == source.get('name')]
    expected = ['POST /v1/users/migration/batch-requests', 'POST /v2/sync-local-files']
    if installed_cards:
        expected.append('GET /v1/dev/user/conversations')
    if ([a for a in args if a.startswith('--mode=')] != ['--mode=routes']
            or [a for a in args if a.startswith('--routes=')] != ['--routes=/etc/apid/' + filename]
            or source.get('items') != [{'key': filename, 'path': filename}]
            or len(config) != 1 or config[0].splitlines() != expected):
        raise ValueError('sync upload requires the exact writable route manifest')
    env = manifest_env(manifest)
    pins = {e['name']: e['value'] for e in wave('sync-upload')['env']}
    required = {'GO_BATCH_SESSION_NAMESPACE', 'GO_BATCH_SESSION_BUCKET', 'APID_DATABASE_IAM_AUTH',
                'APID_DATABASE_URL', *apid_compared_names(wave('sync-upload'))}
    refs = {e['name']: e.get('valueFrom', {}).get('secretKeyRef') for e in container.get('env', [])}
    if (any(env.get(k) != pins[k] for k in required) or env.get('GOMEMLIMIT') != '640MiB'
            or 'SYNC_DECODE_FAILURE_TERMINAL_REFUSAL' in env or 'SYNC_CONTENT_ID_SECRET' in refs
            or volumes.get(mounts.get('/tmp'), {}).get('emptyDir') != {'sizeLimit': '256Mi'}
            or any(refs.get(k) != {'name': 'prod-omi-backend-secrets', 'key': k}
                   for k in ('GO_BATCH_SESSION_UID_ALLOWLIST', 'ENCRYPTION_SECRET'))):
        raise ValueError('sync upload requires pinned environment, scratch and secret references')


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


def restore(saved: dict, live: dict, apid_manifest: str | None = None) -> dict:
    """The rollback map: the live map with only the api.omi.me path matcher and api.omi.me tests
    put back from the saved pre-conversion map. Everything else, other hosts' changes since the
    conversion included, stays as it is live. Keeps the live fingerprint, so the PUT is fenced.
    Refuses unless the same hosts select that matcher in both maps, and if the saved matcher would
    send a graduated route back to Python, a request to apid outside every reviewed stage, or a
    conversation to an apid that would show deleted lines."""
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
    lost = [name for name, w in WAVES.items() if graduated(w) and current_weight(out, name) != 100]
    if canary.CONTRACT.get('graduated') and canary.current_weight(out) != 100:
        lost.append('update-policy')
    if lost:
        raise ValueError(f'the saved map sends graduated routes back to Python in {lost}, which no longer '
                         'serves them (README, Graduated routes)')
    routed_units(out)  # As before an install: every rule to apid is a reviewed stage of a wave.
    check_deletion_marks(apid_manifest, routed_words(out))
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
    samples += urlmap.predicate_edges(a) + urlmap.predicate_edges(b)
    samples += [t['path'] for t in after.get('tests', []) if t.get('host') == host]
    problems += urlmap.test_failures(host, b, after.get('tests', []))
    if urlmap.mode(b) == 'route':
        for name in WAVES:  # a weighted wave rule stands only below all its guards
            try:
                current_weight(after, name)
            except ValueError as e:
                problems.append(f'wave {name}: {e}')
    changed = urlmap.diff(a, b, samples)
    # Requests whose target in `after` turns on a point the reference leaves open (urlmap
    # READINGS); shown whether or not they changed.
    unverified = [f'{m} {urlmap.show(s)}: {urlmap._name(t)}' for s in sorted(set(samples), key=urlmap.show)
                  for m in urlmap.METHODS if 'unverified' in (t := urlmap.resolve(b, m, *urlmap._request(s)))]
    return {'equivalent': not problems and not changed, 'problems': problems, 'changed': changed,
            'unverified': unverified, 'samples': len(set(samples)) * len(urlmap.METHODS),
            'before': urlmap.counts(a), 'after': urlmap.check_limits(b), 'limits': urlmap.LIMITS,
            'tests': len(after.get('tests', []))}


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
    if backend_env_names(w):
        # The backend can roll inside the window: a drift-list variable that no longer holds what
        # Go assumes rolls the stage back, like a 5xx. An unread backend is never read as clean.
        if 'backend_env' not in observation:
            raise ValueError(f'wave {name} has backend preconditions: the observation must carry `backend_env`, '
                             'the drift names on every serving backend revision (wave_observe.py reads them)')
        breaches += [f'drift:{p}' for p in backend_drift(w, wave_backend_env(w, observation['backend_env']))[0]]
    for pname, pre in route_preconditions(w):
        # Each counted refusal is a request Go declined where Python serves: any at all stops the
        # ramp (LANES.md); no flag accepts it.
        # A zero counts only when apid's /metrics was scraped for the gated revision over the whole
        # window: an absent series or scrape is unknown, never zero.
        counter, seen = pre.get('refusalCounter'), observation.get('refusals')
        if not counter:
            continue
        if not (isinstance(seen, dict) and seen.get('counter') == counter
                and all(isinstance(seen.get(k), dict) for k in ('pods', 'scraped_targets', 'series', 'sampled', 'counts'))):
            raise ValueError(f'wave {name} serves {pname}: the observation must carry `refusals` for {counter} '
                             f'(wave_observe.py reads it from Managed Prometheus)')
        # Every pod kubectl lists for the revision must have been up every minute: a pod with no
        # `up` series is not in Prometheus's count, so compare with kubectl's (panel F3, #28725).
        expected = max(1, canary._count(seen['pods'].get(revision, 0)))
        if canary._count(seen['scraped_targets'].get(revision, 0)) < expected:
            thin.append(f'refusals-unscraped:{pname} ({counter}: fewer apid /metrics targets up for {revision} '
                        f'than its {expected} pods at some minute of the window)')
        elif canary._count(seen['series'].get(revision, 0)) < 1:
            thin.append(f'refusals-unexported:{pname} ({counter}: {revision} exports no series)')
        elif canary._count(seen['sampled'].get(revision, 0)) < canary._count(seen['series'][revision]):
            # increase() reports nothing for a series with one sample: its count is unknown, not 0.
            thin.append(f'refusals-unsampled:{pname} ({counter}: {revision} has series with fewer than '
                        f'two samples in the window)')
        counts = seen['counts'].get(revision, {})
        if name == 'D1':
            for key in ('detail paid_lock_heal', 'detail enrichment_owed'):
                if key not in counts:
                    thin.append(f'refusals-unexported:{key}')
        thin += [f'refused:{k} ({counter} {canary._count(v)})' for k, v in sorted(counts.items()) if canary._count(v)]
    # A pod created after the window started replaced one that served in it: the load balancer
    # may have sent requests to the leaving pod, and the observation no longer describes one
    # steady pod set. It holds as its own reason, whatever else the window shows (SCA-9167).
    pods, start = observation.get('pods') or {}, (observation.get('window') or {}).get('start')
    if (not isinstance(pods.get('created'), dict) or not start
            or len(pods['created']) != canary._count(pods.get('pods', 0)) or not pods['created']):
        raise ValueError('the observation must carry `window.start` and `pods.created` (wave_observe.py reads both)')
    replaced = sorted(n for n, t in pods['created'].items() if _utc(t) > _utc(start))
    if replaced:
        thin.append(f'pods-replaced:{",".join(replaced)} (created after {start})')
    if 'maxPodRestarts' in limits:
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


def _template_takes(template: str, path: str) -> bool:
    """Whether a `{name}` template's pathTemplateMatch (`{name=*}`, one segment) takes a literal path."""
    t, s = template.split('/'), path.split('/')
    return len(t) == len(s) and all(a == b or (a.startswith('{') and b) for a, b in zip(t, s))


def audit(apid_routes: list[dict], python_routes: list[dict]) -> tuple[list[str], list[str]]:
    """Static checks against fresh dumps from the admitted SHA: (problems, path_rule_unsafe).

    apid_routes: the production --mode=routes dump (see README).
    python_routes: [{"method", "path"}] for every route of the FastAPI app behind `backend`.

    Problems block the wave on route rules: every (method, path) must be mounted in
    apid and served by Python, and a prefix may capture no other Python route of the same
    method. path_rule_unsafe lists Python routes of another method on a wave path (or under its
    prefix); a path rule would move them, so such a wave waits for route rules.
    """
    problems, unsafe = [], []
    mountable = {(r['method'], r['path']): r for r in apid_routes if r['mountable_in_mode']}
    writable = {(r['unit'], r['method'], r['path']) for r in apid_routes if r.get('writable')}
    expected_writes = {('user-migration', 'POST', '/v1/users/migration/batch-requests'),
                       ('synchttp-upload', 'POST', '/v2/sync-local-files'),
                       ('developer-cards', 'GET', '/v1/dev/user/conversations')}
    if writable != expected_writes:
        problems.append('expected exactly migration and sync upload POSTs and the developer card GET stamp writable')
    readable_units = {r['unit'] for r in mountable.values()}
    served = {(r['method'], _norm(r['path'])) for r in python_routes}
    seen: dict[str, str] = {}
    earlier: set[tuple[str, str]] = set()
    for w in CONTRACT['waves']:
        name = w['name']
        if name == 'mcp-read-post':
            if routes(w) != [('POST', '/v1/mcp', {}), ('POST', '/v1/mcp/sse', {})]:
                problems.append(f'{name}: require only the two exact hosted POST routes')
            if incumbent(w) != canary.ROOT + 'prod-omi-backend-integration':
                problems.append(f'{name}: require the backend-integration incumbent')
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
            if route_key(r) not in graduated(w) and (r['method'], _norm(r['pattern'])) not in served:
                problems.append(f'{name}: Python does not serve {r["method"]} {r["pattern"]}')
            if r['method'] == 'OPTIONS':
                problems.append(f'{name}: OPTIONS stays on backend')
        for p in paths(w):
            # D1 catches only the non-poll remainder below P2 and the status_poll guard.
            mcp_post = (seen.get(p), name) == ('mcp-hosted', 'mcp-read-post') and p in ('/v1/mcp', '/v1/mcp/sse')
            if p in seen and not mcp_post and (seen[p], name, p) != ('P2', 'D1', '/v1/conversations/{conversation_id}'):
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
            # A `{name}` template is a pathTemplateMatch: one segment, so it also takes a Python
            # literal there (GET /v1/goals/suggest under /v1/goals/{goal_id}) unless an earlier
            # wave's rule or this wave's guard, both above it, takes that request first. A route with
            # query or header predicates selects only those requests; its guards carry the same.
            plain = any(not predicates(r) for r in w['routes'] if url_path(r) == p)
            if plain and '{' in p and not p.endswith('*') and p != urlmap.STATUS_POLL:
                taken = earlier | {(m, _norm(g)) for m, g, preds in guards(w) if not preds}
                for r in python_routes:
                    key = (r['method'], _norm(r['path']))
                    if (r['method'] in methods and '{' not in r['path'] and _template_takes(p, r['path'])
                            and key not in wanted and key not in taken):
                        problems.append(f'{name}: {p} would also capture Python {r["method"]} {r["path"]}')
            # A path rule moves every method. Literal siblings only: a template whose id segment
            # could equal a wave literal (PATCH /v1/action-items/{id}/completed, id "shared")
            # sees only nonsense ids, which apid answers 405.
            literal = {(r['method'], _norm(r['path'])) for r in python_routes
                       if (r['path'].startswith(p[:-1]) if p.endswith('*') else _norm(r['path']) == _norm(p))}
            for method, path in sorted(literal - wanted):
                unsafe.append(f'{name}: Python {method} {path} shares {p}')
        earlier |= {(r['method'], _norm(url_path(r))) for r in w['routes'] if not predicates(r)}
    return problems, unsafe


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    a = sub.add_parser('audit')
    a.add_argument('apid_routes', type=Path)
    a.add_argument('python_routes', type=Path)
    v = sub.add_parser('values')
    v.add_argument('--wave', required=True)
    n = sub.add_parser('backend-env-names')
    n.add_argument('--wave', help='one wave; without it, every wave\'s drift names (for `drift`)')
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
    p.add_argument('--backend-env', type=Path, metavar='ENV.json',
                   help='{revision: [{name, value}]} of backend-env-names on every serving backend revision')
    p.add_argument('--apid-manifest', type=Path, metavar='MANIFEST.yaml',
                   help='the installed apid release (`helm get manifest apid`), for a wave compared with apid')
    p.add_argument('--apid-timeout-seconds', type=int,
                   help='observed apid backend service timeoutSec, required for mcp-read-post forward plans')
    p.add_argument('--accept-low-traffic', default='', metavar='WHO',
                   help='who accepted planning a wave below the request floor (echoed on stderr)')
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
    o.add_argument('--apid-manifest', type=Path, metavar='MANIFEST.yaml',
                   help='the installed release; needed when the saved map sends conversations to apid')
    x = sub.add_parser('drift', help='check every wave routed above 0 against the serving backend; exit 1 on drift')
    x.add_argument('snapshot', type=Path)
    x.add_argument('--backend-env', type=Path, required=True, metavar='ENV.json',
                   help='{revision: [{name, value}]} of the drift names of every routed wave, on every serving revision')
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
        elif args.command == 'backend-env-names':
            result = (backend_env_names(wave(args.wave)) if args.wave else
                      sorted({n for w in CONTRACT['waves'] for n in backend_env_names(w)}))
        elif args.command == 'drift':
            drift = routed_drift(json.loads(args.snapshot.read_text()), json.loads(args.backend_env.read_text()))
            print(json.dumps({'clean': not drift, 'drift': drift}, indent=2))
            return 1 if drift else 0
        elif args.command == 'current':
            result = {'wave': args.wave, 'weight': current_weight(json.loads(args.snapshot.read_text()), args.wave)}
        elif args.command == 'restore':
            result = restore(json.loads(args.saved.read_text()), json.loads(args.live.read_text()),
                             args.apid_manifest.read_text() if args.apid_manifest else None)
        elif args.command == 'convert':
            result = convert(json.loads(args.snapshot.read_text()))
        elif args.command == 'guard':
            manifest = args.manifest.read_text()
            result = guard(json.loads(args.snapshot.read_text()), manifest_allowlist(manifest), manifest)
        elif args.command == 'plan':
            backend_env = json.loads(args.backend_env.read_text()) if args.backend_env else None
            result = plan(json.loads(args.snapshot.read_text()), args.wave, args.from_weight, args.to_weight,
                          args.accept_low_traffic,
                          json.loads(args.python_documents.read_text()) if args.python_documents else None, backend_env,
                          args.apid_manifest.read_text() if args.apid_manifest else None, args.apid_timeout_seconds)
            if args.to_weight > args.from_weight:
                for note in backend_drift(wave(args.wave), backend_env)[1]:
                    print(note, file=sys.stderr)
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
