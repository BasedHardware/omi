"""The api.omi.me path matcher in either mode: today's path rules or method-aware route rules.

Ruling (David, 2026-12-14T23:12Z; design note apid-routing-beyond-path-rules-2026-12-14.md,
option A): api.omi.me moves to route rules so apid can take one method of a path. Python's
`backend` stays the default. This module only reads and builds JSON; it never calls the cloud.

Semantics modelled here, from the URL-map reference (docs.cloud.google.com, 2026-12-14):
- Path rules: an exact path wins, else the longest `/x/*` prefix, else the default. `/x/*`
  matches `/x/` and below, never `/x`. Every method takes the same rule.
- Route rules: first match in ascending `priority`. A rule matches if any of its matchRules
  matches; within a matchRule the path predicate and every header match must hold.
  `headerName: ":method"` with `exactMatch` matches the HTTP method.
- Both modes match the path without any text from the first `?` or `#` on.
"""

from __future__ import annotations

from copy import deepcopy
import re

TARGET_KEYS = ('service', 'routeAction', 'urlRedirect')
METHODS = ('GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS')
# Quotas for a global external Application Load Balancer path matcher and URL map.
LIMITS = {'rules': 1000, 'predicates': 1000, 'pathTemplateMatch': 100, 'tests': 100}
# Priority bands. apid's managed rules sit above every converted rule, so a more specific
# apid rule always wins; the planners refuse an apid rule that would split another service's.
CONVERTED_BASE, CONVERTED_STEP = 100_000, 10
MATCH_KEYS = {'fullPathMatch', 'prefixMatch', 'pathTemplateMatch'}


def mode(matcher: dict) -> str:
    if matcher.get('pathRules') and matcher.get('routeRules'):
        raise ValueError('a path matcher holds either path rules or route rules, not both')
    return 'route' if matcher.get('routeRules') else 'path'


def target(rule: dict) -> dict:
    """Where a rule (or a matcher's default) sends a request."""
    found = {k: rule[k] for k in TARGET_KEYS if k in rule}
    if len(found) != 1:
        raise ValueError(f'a rule must name exactly one of {TARGET_KEYS}')
    return found


def default_target(matcher: dict) -> dict:
    found = {k[len('default'):][0].lower() + k[len('default') + 1:]: matcher[k]
             for k in ('defaultService', 'defaultRouteAction', 'defaultUrlRedirect') if k in matcher}
    if len(found) != 1:
        raise ValueError('the path matcher must name exactly one default')
    return found


def _template_regex(template: str) -> re.Pattern:
    """pathTemplateMatch: `*` or `{name}`/`{name=*}` is one segment, `**`/`{name=**}` the rest."""
    out = []
    for part in re.split(r'(\{[^}]*\}|\*\*|\*)', template):
        if part in ('**',) or (part.startswith('{') and part.endswith('=**}')):
            out.append('.*')
        elif part == '*' or part.startswith('{'):
            out.append('[^/]+')
        else:
            out.append(re.escape(part))
    return re.compile('^' + ''.join(out) + '$')


def path_predicate(match: dict) -> tuple[str, str]:
    keys = set(match) - {'headerMatches', 'ignoreCase'}
    if keys - MATCH_KEYS or len(keys) != 1 or match.get('ignoreCase'):
        raise ValueError(f'unsupported matchRule {sorted(match)}')
    (key,) = keys
    return key, match[key]


def _methods(match: dict) -> set[str] | None:
    """The methods a matchRule admits; None means every method."""
    methods = None
    for h in match.get('headerMatches', []):
        if h.get('headerName') != ':method' or set(h) != {'headerName', 'exactMatch'}:
            raise ValueError(f'unsupported header match {h}')
        methods = {h['exactMatch']} if methods is None else methods & {h['exactMatch']}
    return methods


def match_rule_matches(match: dict, method: str, path: str) -> bool:
    key, value = path_predicate(match)
    allowed = _methods(match)
    if allowed is not None and method not in allowed:
        return False
    if key == 'fullPathMatch':
        return path == value
    if key == 'prefixMatch':
        return path.startswith(value)
    return bool(_template_regex(value).match(path))


def resolve(matcher: dict, method: str, path: str) -> dict:
    """The target a request reaches through this path matcher."""
    path = re.split(r'[?#]', path, maxsplit=1)[0]
    if mode(matcher) == 'route':
        for rule in sorted(matcher['routeRules'], key=lambda r: r['priority']):
            if any(match_rule_matches(m, method, path) for m in rule['matchRules']):
                return target(rule)
        return default_target(matcher)
    best, found = -1, None
    for rule in matcher.get('pathRules', []):
        for p in rule['paths']:
            if p == path:
                return target(rule)
            if p.endswith('/*') and path.startswith(p[:-1]) and len(p) > best:
                best, found = len(p), target(rule)
    return found if found is not None else default_target(matcher)


def match_for(url_path: str) -> dict:
    """The route-rule path predicate for a contract path: exact, `prefix*` (any segment
    boundary, e.g. `/v2/sync-local-files/bp_go_*`) or a `{name}` template."""
    if url_path.endswith('*'):
        return {'prefixMatch': url_path[:-1]}
    if '{' in url_path:
        return {'pathTemplateMatch': re.sub(r'\{([^}=]+)\}', r'{\1=*}', url_path)}
    return {'fullPathMatch': url_path}


def path_rule_expressible(url_path: str) -> bool:
    return '{' not in url_path and (not url_path.endswith('*') or url_path.endswith('/*'))


def native_matches(routes: list[tuple[str, str]]) -> list[dict]:
    """One matchRule per (method, path), method by `:method` exactMatch. OPTIONS never moves:
    preflights stay on Python, which answers them for every path."""
    out = []
    for method, url_path in routes:
        if method == 'OPTIONS':
            raise ValueError('OPTIONS preflights stay on backend')
        out.append({**match_for(url_path), 'headerMatches': [{'headerName': ':method', 'exactMatch': method}]})
    return out


def carried_matches(url_paths: list[str]) -> list[dict]:
    """The method-agnostic form a converted path rule keeps (equivalent to the path rule)."""
    return [match_for(p) for p in url_paths]


def sample(url_path: str) -> str:
    """A concrete request path the contract path matches."""
    if url_path.endswith('*'):
        return url_path[:-1] + ('url-map-sample' if url_path.endswith('/*') else 'sample')
    return re.sub(r'\{[^}]*:path\}', 'a/b', re.sub(r'\{[^}:]*\}', 'sample', url_path))


def rule_samples(matcher: dict) -> list[str]:
    """One request path per path predicate of the matcher (both modes)."""
    out = []
    for rule in matcher.get('pathRules', []):
        out += [sample(p) for p in rule['paths']]
    for rule in matcher.get('routeRules', []):
        for m in rule['matchRules']:
            key, value = path_predicate(m)
            if key == 'fullPathMatch':
                out.append(value)
            elif key == 'prefixMatch':
                out.append(value + 'url-map-sample')
            else:
                out.append(re.sub(r'\{[^}]*\}', 'sample', value.replace('**', 'a/b').replace('*', 'sample')))
    return out


def counts(matcher: dict) -> dict:
    """Rules and predicates against LIMITS. Each matchRule is one path predicate plus its
    header matches; a path rule counts one predicate per path."""
    if mode(matcher) == 'path':
        rules = matcher.get('pathRules', [])
        return {'rules': len(rules), 'predicates': sum(len(r['paths']) for r in rules), 'pathTemplateMatch': 0}
    rules = matcher['routeRules']
    matches = [m for r in rules for m in r['matchRules']]
    return {'rules': len(rules), 'predicates': sum(1 + len(m.get('headerMatches', [])) for m in matches),
            'pathTemplateMatch': sum('pathTemplateMatch' in m for m in matches)}


def check_limits(matcher: dict) -> dict:
    c = counts(matcher)
    over = [k for k, v in c.items() if v > LIMITS[k]]
    if over:
        raise ValueError(f'path matcher over its limits: {over} ({c})')
    if mode(matcher) == 'route':
        priorities = [r['priority'] for r in matcher['routeRules']]
        if len(set(priorities)) != len(priorities) or not all(0 <= p <= 2**31 - 1 for p in priorities):
            raise ValueError('route rule priorities must be unique and in 0..2147483647')
    return c


def _specificity(path: str) -> tuple:
    # Exact paths first (they never overlap each other), then prefixes longest first.
    return (0, 0, path) if not path.endswith('/*') else (1, -len(path), path)


def convert(matcher: dict, managed: list[dict]) -> dict:
    """The route-rule form of a path-rule matcher, equivalent for every method and path.

    managed: apid's own rules, [{'paths', 'priority', 'description'}]. A path rule whose paths
    equal one of them keeps its target and takes that priority and description; every other
    path rule splits into one route rule per path, most specific first. A `/*` rule to the
    default is dropped. A rule this function cannot place refuses the conversion.
    """
    if mode(matcher) != 'path':
        raise ValueError('the matcher already holds route rules')
    out = {k: deepcopy(v) for k, v in matcher.items() if k != 'pathRules'}
    rules, plain = [], []
    by_paths = {tuple(sorted(m['paths'])): m for m in managed}
    for rule in matcher.get('pathRules', []):
        extra = set(rule) - {'paths', *TARGET_KEYS}
        if extra:
            raise ValueError(f'cannot carry path-rule fields {sorted(extra)}')
        m = by_paths.get(tuple(sorted(rule['paths'])))
        if m is not None:
            rules.append({'priority': m['priority'], 'description': m['description'],
                          'matchRules': carried_matches(sorted(rule['paths'])), **deepcopy(target(rule))})
            continue
        for p in rule['paths']:
            if p == '/*' and target(rule) == default_target(matcher):
                continue
            plain.append((p, target(rule)))
    for i, (p, t) in enumerate(sorted(plain, key=lambda x: _specificity(x[0]))):
        rules.append({'priority': CONVERTED_BASE + i * CONVERTED_STEP, 'description': f'converted path rule {p}',
                      'matchRules': carried_matches([p]), **deepcopy(t)})
    out['routeRules'] = sorted(rules, key=lambda r: r['priority'])
    check_limits(out)
    return out


def diff(before: dict, after: dict, paths: list[str]) -> list[str]:
    """Every (method, path) whose target differs between two matchers; empty means equivalent."""
    out = []
    for path in sorted(set(paths)):
        for method in METHODS:
            a, b = resolve(before, method, path), resolve(after, method, path)
            if a != b:
                out.append(f'{method} {path}: {_name(a)} -> {_name(b)}')
    return out


def _name(t: dict) -> str:
    if 'service' in t:
        return t['service'].rsplit('/', 1)[-1]
    weighted = t.get('routeAction', {}).get('weightedBackendServices')
    if weighted:
        return '+'.join(f"{w['backendService'].rsplit('/', 1)[-1]}:{w['weight']}" for w in weighted)
    return str(t)


def tests(host: str, matcher: dict) -> list[dict]:
    """URL-map tests: one per path predicate that every method resolves to one plain service,
    plus the default.

    Tests assert the backend for a host and path (UrlMapTest.service), with no method. Weighted
    rules have no single expected service, and a path whose target depends on the method (a
    `:method`-scoped apid rule) has none either; both are left to the dry diff (see README).
    OPTIONS never takes a method-scoped rule, so a path every method agrees on also gives a
    request with no method that answer.
    """
    out = [{'description': 'api default', 'host': host, 'path': '/url-map-sample-default',
            'service': default_target(matcher)['service']}]
    for path in rule_samples(matcher):
        found = [resolve(matcher, method, path) for method in METHODS]
        if 'service' in found[0] and all(t == found[0] for t in found):
            out.append({'description': f'api {path}', 'host': host, 'path': path, 'service': found[0]['service']})
    return out


def with_tests(existing: list[dict], host: str, matcher: dict) -> list[dict]:
    """A map's tests with this host's regenerated from its matcher; other hosts' kept as they are.
    Google rejects an update whose tests fail, so every write of the matcher carries these."""
    out = [t for t in existing if t.get('host') != host] + tests(host, matcher)
    if len(out) > LIMITS['tests']:
        raise ValueError(f'{len(out)} URL-map tests exceed the cap of {LIMITS["tests"]}')
    return out


def test_failures(host: str, matcher: dict, map_tests: list[dict]) -> list[str]:
    """Every (method, test) of this host whose expected service the matcher does not reach."""
    return [f'test {t["path"]} expects {_name({"service": t["service"]})}, {method} reaches {_name(got)}'
            for t in map_tests if t.get('host') == host
            for method in METHODS if (got := resolve(matcher, method, t['path'])) != {'service': t['service']}]


def managed_rules(matcher: dict, description: str, url_paths: set[str]) -> list[dict]:
    """The rules that belong to one managed apid route set, in either mode."""
    if mode(matcher) == 'path':
        return [r for r in matcher.get('pathRules', []) if url_paths & set(r['paths'])]
    mine = []
    for r in matcher['routeRules']:
        preds = {path_predicate(m) for m in r['matchRules']}
        if r.get('description') == description or preds & {next(iter(match_for(p).items())) for p in url_paths}:
            mine.append(r)
    return mine


def managed_rule(routes: list[tuple[str, str]], priority: int, description: str, weight: int,
                 incumbent: str, apid: str) -> dict:
    """apid's method-scoped route rule at a weight (route mode)."""
    if weight == 100:
        t = {'service': apid}
    else:
        t = {'routeAction': {'weightedBackendServices': [
            {'backendService': incumbent, 'weight': 100 - weight}, {'backendService': apid, 'weight': weight}]}}
    return {'priority': priority, 'description': description, 'matchRules': native_matches(routes), **t}


def managed_weight(matcher: dict, routes: list[tuple[str, str]], priority: int, description: str,
                   stages: tuple, incumbent: str, apid: str) -> int:
    """The live stage of a managed route set in route mode. Accepts the native method-scoped
    rule and the method-agnostic rule a conversion carried over. Refuses drift, a priority
    clash, and any route that would not otherwise reach the backend incumbent."""
    url_paths = {p for _, p in routes}
    mine = managed_rules(matcher, description, url_paths)
    others = {**matcher, 'routeRules': [r for r in matcher['routeRules'] if r not in mine]}
    for method, p in routes:
        if resolve(others, method, sample(p)) != {'service': incumbent}:
            raise ValueError(f'{method} {p} does not fall through to the backend incumbent')
    if any(r['priority'] == priority for r in others['routeRules']):
        raise ValueError(f'another route rule holds priority {priority}')
    if not mine:
        return 0
    if len(mine) != 1:
        raise ValueError(f'{description}: more than one live rule')
    (r,) = mine
    forms = (native_matches(routes), carried_matches(sorted(url_paths)))
    if r.get('description') != description or r['priority'] != priority or r['matchRules'] not in forms:
        raise ValueError(f'{description}: the live rule differs from every reviewed form')
    for weight in stages[1:]:
        if target(r) == target(managed_rule(routes, priority, description, weight, incumbent, apid)):
            return weight
    raise ValueError(f'{description}: the live weight differs from every reviewed stage')


def managed_plan(matcher: dict, routes: list[tuple[str, str]], priority: int, description: str,
                 to_weight: int, incumbent: str, apid: str) -> dict:
    """The route-mode matcher with the managed rule at to_weight (0 removes it). Verifies that
    no request outside the managed routes changes target."""
    url_paths = {p for _, p in routes}
    mine = managed_rules(matcher, description, url_paths)
    out = deepcopy(matcher)
    out['routeRules'] = [r for r in out['routeRules'] if r not in mine]
    if to_weight:
        out['routeRules'] = sorted([*out['routeRules'], managed_rule(routes, priority, description, to_weight,
                                                                     incumbent, apid)], key=lambda r: r['priority'])
    check_limits(out)
    # Any method of the managed paths may move (a carried method-agnostic rule moves them all);
    # nothing on another rule's paths may.
    moved = {sample(p) for p in url_paths}
    for line in diff(matcher, out, rule_samples(matcher) + rule_samples(out)):
        method, path = line.split(':', 1)[0].split(' ', 1)
        if path not in moved:
            raise ValueError(f'{description}: the change would also move {line}')
    return out
