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
- Route rules may also hold `queryParameterMatches` and `headerMatches`, each with exactly one
  of `exactMatch`, `regexMatch` (RE2) or `presentMatch`. Every predicate of a matchRule must
  hold, and a query predicate fails when its parameter is absent ("The query parameter must
  exist in the request, in the absence of which the request match fails"). Path rules hold no
  predicates, so in path mode the query and headers never change the answer.

The reference does not say whether a query value is matched raw or decoded (`+`, `%2B`), which
value of a repeated parameter or header is matched, or whether `regexMatch` must cover the
whole value. Its only encoding sentence is about paths ("Requests are not percent-encoding
normalized"). These points are unverified, so the resolver tries every reading (READINGS). A
request whose readings reach different targets resolves to `{'unverified': [...]}`. A rule
set must keep those shapes on Python, or a replay must show that no such request arrives.
"""

from __future__ import annotations

from copy import deepcopy
from itertools import product
import re
from urllib.parse import quote, unquote, unquote_plus

TARGET_KEYS = ('service', 'routeAction', 'urlRedirect')
METHODS = ('GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS')
# Quotas for a global external Application Load Balancer path matcher and URL map.
LIMITS = {'rules': 1000, 'predicates': 1000, 'pathTemplateMatch': 100, 'tests': 100}
PYTHON_FALLBACK = 'Python fallback'
PYTHON_CORS = 'Python CORS'
INVERTED_LIMITS = {'rules': 900, 'predicates': 900, 'pathTemplateMatch': 90}
# Priority bands. apid's managed rules sit above every converted rule, so a more specific
# apid rule always wins; the planners refuse an apid rule that would split another service's.
CONVERTED_BASE, CONVERTED_STEP = 100_000, 10
# The sole reviewed path regex has a concrete witness for dry diffs and fall-through checks.
STATUS_POLL = r'^/v2/sync-local-files/bp_go_[a-f0-9]+$'
MATCH_KEYS = {'fullPathMatch', 'prefixMatch', 'pathTemplateMatch', 'regexMatch'}
PREDICATE_KEYS = {'headerMatches', 'queryParameterMatches', 'ignoreCase'}
VALUE_KEYS = ('exactMatch', 'regexMatch', 'presentMatch')
# The unverified readings (see the module doc). Decoding is tried only when a query holds `%`
# or `+`, a repeat only when a name repeats, and a regex mode only for a regexMatch.
READINGS = {
    'decode': {'raw': lambda s: s, 'percent': unquote, 'form': unquote_plus},
    'query_repeat': ('first', 'last', 'any'),
    'header_repeat': ('first', 'last', 'any', 'joined'),
    'regex': ('full', 'search'),
}
_NOT_RE2 = re.compile(r'\(\?[=!<]|\(\?P=|\\[1-9]')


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
    keys = set(match) - PREDICATE_KEYS
    if keys - MATCH_KEYS or len(keys) != 1 or match.get('ignoreCase'):
        raise ValueError(f'unsupported matchRule {sorted(match)}')
    (key,) = keys
    if key == 'regexMatch' and match[key] != STATUS_POLL:
        raise ValueError('unsupported matchRule path regex')
    _value_predicates(match)
    return key, match[key]


def _re2(pattern: str) -> re.Pattern:
    """A regexMatch, refused where RE2 and Python differ (lookaround, backreferences)."""
    if _NOT_RE2.search(pattern):
        raise ValueError(f'regexMatch {pattern!r} is not RE2')
    return re.compile(pattern)


def _value_predicates(match: dict) -> list[tuple[str, str, dict]]:
    """A matchRule's query and header predicates other than `:method`, as (kind, name, predicate)."""
    out = []
    for kind, name_key in (('query', 'name'), ('header', 'headerName')):
        for p in match.get('queryParameterMatches' if kind == 'query' else 'headerMatches', []):
            if kind == 'header' and p.get('headerName') == ':method':
                continue
            values = [k for k in VALUE_KEYS if k in p]
            if set(p) - {name_key, *VALUE_KEYS} or not p.get(name_key) or len(values) != 1 or \
                    p.get('presentMatch', True) is not True or (kind == 'header' and p[name_key].startswith(':')):
                raise ValueError(f'unsupported {kind} match {p}')
            if 'regexMatch' in p:
                _re2(p['regexMatch'])
            out.append((kind, p[name_key].lower() if kind == 'header' else p[name_key], p))
    return out


def _methods(match: dict) -> set[str] | None:
    """The methods a matchRule admits; None means every method."""
    methods = None
    for h in match.get('headerMatches', []):
        if h.get('headerName') != ':method':
            continue
        if set(h) != {'headerName', 'exactMatch'}:
            raise ValueError(f'unsupported header match {h}')
        methods = {h['exactMatch']} if methods is None else methods & {h['exactMatch']}
    return methods


def _holds(p: dict, values: list[str] | None, regex: str) -> bool:
    if values is None:
        return False
    if 'presentMatch' in p:
        return True
    if 'exactMatch' in p:
        return p['exactMatch'] in values
    rx = _re2(p['regexMatch'])
    test = rx.fullmatch if regex == 'full' else rx.search
    return any(test(v) for v in values)


EMPTY = ({}, {}, 'full')


def match_rule_matches(match: dict, method: str, path: str, reading: tuple = EMPTY) -> bool:
    """reading: (query name -> values, lower-case header name -> values, regex mode), one of
    `readings`; a predicate holds if any of its values matches."""
    key, value = path_predicate(match)
    allowed = _methods(match)
    if allowed is not None and method not in allowed:
        return False
    if key == 'fullPathMatch':
        ok = path == value
    elif key == 'regexMatch':
        ok = re.fullmatch(value, path) is not None
    elif key == 'prefixMatch':
        ok = path.startswith(value)
    else:
        ok = bool(_template_regex(value).match(path))
    query, headers, regex = reading
    return ok and all(_holds(p, (query if kind == 'query' else headers).get(name), regex)
                      for kind, name, p in _value_predicates(match))


def split(url: str) -> tuple[str, str]:
    """(path, query) of a request URL; the fragment is dropped."""
    path, _, query = url.split('#', 1)[0].partition('?')
    return path, query


def _pick(values: list[str], how: str) -> list[str]:
    return {'first': values[:1], 'last': values[-1:], 'any': values, 'joined': [', '.join(values)]}[how]


def readings(query: str = '', headers=(), regex: bool = True) -> list[tuple]:
    """Every distinct reading of a request's query and headers under the unverified points."""
    pairs = [p.partition('=') for p in query.split('&') if p]
    decodes = READINGS['decode'] if ('%' in query or '+' in query) else {'raw': READINGS['decode']['raw']}
    queries = []
    for dec in decodes.values():
        named: dict[str, list[str]] = {}
        for n, _, v in pairs:
            named.setdefault(dec(n), []).append(dec(v))
        repeats = READINGS['query_repeat'] if any(len(v) > 1 for v in named.values()) else ('any',)
        queries += [{n: _pick(v, how) for n, v in named.items()} for how in repeats]
    hnamed: dict[str, list[str]] = {}
    for n, v in headers:
        hnamed.setdefault(n.lower(), []).append(v)
    hows = READINGS['header_repeat'] if any(len(v) > 1 for v in hnamed.values()) else ('any',)
    hdrs = [{n: _pick(v, how) for n, v in hnamed.items()} for how in hows]
    out = []
    for q, h, r in product(queries, hdrs, READINGS['regex'] if regex else ('full',)):
        if (q, h, r) not in out:
            out.append((q, h, r))
    return out


def _uses_regex(matcher: dict) -> bool:
    return any('regexMatch' in p for r in matcher.get('routeRules', []) for m in r['matchRules']
               for _, _, p in _value_predicates(m))


def resolve_all(matcher: dict, method: str, url: str, headers=()) -> list[dict]:
    """Every target a request may reach, one per distinct reading (one when they agree)."""
    path, query = split(url)
    if mode(matcher) != 'route':
        return [_resolve_path_rules(matcher, path)]
    rules = sorted(matcher['routeRules'], key=lambda r: r['priority'])
    out = []
    for reading in readings(query, headers, _uses_regex(matcher)):
        t = next((target(r) for r in rules if any(match_rule_matches(m, method, path, reading)
                                                   for m in r['matchRules'])), None) or default_target(matcher)
        if t not in out:
            out.append(t)
    return out


def resolve(matcher: dict, method: str, url: str, headers=()) -> dict:
    """The target a request reaches through this path matcher, or {'unverified': [names]} when
    the unverified readings disagree."""
    found = resolve_all(matcher, method, url, headers)
    return found[0] if len(found) == 1 else {'unverified': sorted(_name(t) for t in found)}


def _resolve_path_rules(matcher: dict, path: str) -> dict:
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
    if url_path == STATUS_POLL:
        return {'regexMatch': url_path}
    if url_path.endswith('*'):
        return {'prefixMatch': url_path[:-1]}
    if '{' in url_path:
        return {'pathTemplateMatch': re.sub(r'\{([^}=]+)\}', r'{\1=*}', url_path)}
    return {'fullPathMatch': url_path}


def path_rule_expressible(url_path: str) -> bool:
    return url_path != STATUS_POLL and '{' not in url_path and (not url_path.endswith('*') or url_path.endswith('/*'))


def native_matches(routes: list[tuple]) -> list[dict]:
    """One matchRule per (method, path[, predicates]), method by `:method` exactMatch.
    predicates: {'queryParameterMatches': [...], 'headerMatches': [...]} in the URL-map form,
    ANDed with the path and method. OPTIONS never moves: preflights stay on Python, which
    answers them for every path."""
    out = []
    for method, url_path, *extra in routes:
        preds = extra[0] if extra else {}
        if method == 'OPTIONS':
            raise ValueError('OPTIONS preflights stay on backend')
        if set(preds) - {'queryParameterMatches', 'headerMatches'}:
            raise ValueError(f'unsupported route predicates {sorted(preds)}')
        m = {**match_for(url_path), 'headerMatches': [{'headerName': ':method', 'exactMatch': method},
                                                      *deepcopy(preds.get('headerMatches', []))]}
        if preds.get('queryParameterMatches'):
            m['queryParameterMatches'] = deepcopy(preds['queryParameterMatches'])
        if any('regexMatch' in p for _, _, p in _value_predicates(m)):
            raise ValueError(f'{method} {url_path}: a wave route takes exactMatch or presentMatch; a regexMatch '
                             'selects requests no sampler can produce, so its plan could not be checked')
        out.append(m)
    return out


def _enc(v: str) -> str:
    return quote(v, safe='')


def predicate_sample(path: str, match: dict):
    """A request that satisfies a matchRule's query and header predicates on `path`: a URL, or
    (URL, headers) when it holds header predicates. Names and values are percent-encoded. A
    regexMatch has no value to synthesize, so a matchRule holding one is refused: a map with
    it cannot be dry-diffed or planned (see README)."""
    query, headers = [], []
    for kind, name, p in _value_predicates(match):
        if 'regexMatch' in p:
            raise ValueError(f'cannot sample regexMatch {p}: the dry diff and plans need a request it selects')
        value = p.get('exactMatch', 'url-map-sample')
        (query if kind == 'query' else headers).append((name, value))
    url = path + ('?' + '&'.join(f'{_enc(n)}={_enc(v)}' for n, v in query) if query else '')
    return (url, tuple(headers)) if headers else url


def edge_samples(path: str, match: dict) -> list:
    """The unverified shapes around a matchRule's query predicates: each predicated parameter
    repeated with another value (either order), and its value spelled other ways: a space as
    `+`, a trailing `+`, a trailing `%2B`, a percent-encoded first character (`%20` for an
    empty value), so the dry diff shows how each reads."""
    base = predicate_sample(path, match)
    url, headers = (base, ()) if isinstance(base, str) else base
    if '?' not in url:
        return []
    pairs = [q.partition('=')[::2] for q in url.split('?', 1)[1].split('&')]
    out = []
    for i, (n, v) in enumerate(pairs):
        def variant(*new):
            u = path + '?' + '&'.join(f'{a}={b}' for a, b in pairs[:i] + list(new) + pairs[i + 1:])
            return (u, headers) if headers else u
        out += [variant((n, v), (n, 'other')), variant((n, 'other'), (n, v))]
        raw = unquote(v)
        spelled = [v.replace('%20', '+'), v.replace('_', '+'), v + '+', v + '%2B',
                   '%' + format(ord(raw[0]), '02X') + _enc(raw[1:]) if raw else '%20']
        out += [variant((n, e)) for e in dict.fromkeys(spelled) if e != v]
    return out


def carried_matches(url_paths: list[str]) -> list[dict]:
    """The method-agnostic form a converted path rule keeps (equivalent to the path rule)."""
    return [match_for(p) for p in url_paths]


def sample(url_path: str) -> str:
    """A concrete request path the contract path matches."""
    if url_path == STATUS_POLL:
        return '/v2/sync-local-files/bp_go_' + 'a' * 64
    if url_path.endswith('*'):
        return url_path[:-1] + ('url-map-sample' if url_path.endswith('/*') else 'sample')
    return re.sub(r'\{[^}]*:path\}', 'a/b', re.sub(r'\{[^}:]*\}', 'sample', url_path))


def rule_samples(matcher: dict) -> list:
    """One request path per path predicate of the matcher (both modes), plus, for a matchRule
    with query or header predicates, a request that satisfies them (`predicate_sample`)."""
    out = []
    for rule in matcher.get('pathRules', []):
        out += [sample(p) for p in rule['paths']]
    for rule in matcher.get('routeRules', []):
        for m in rule['matchRules']:
            path = match_path(m)
            out.append(path)
            if _value_predicates(m):
                out.append(predicate_sample(path, m))
    return out


def match_path(m: dict) -> str:
    """The one request path every sampler uses for a matchRule's path predicate."""
    key, value = path_predicate(m)
    if key == 'regexMatch':
        return sample(value)
    if key == 'fullPathMatch':
        return value
    if key == 'prefixMatch':
        return value + 'url-map-sample'
    return re.sub(r'\{[^}]*\}', 'sample', value.replace('**', 'a/b').replace('*', 'sample'))


def predicate_edges(matcher: dict) -> list:
    """`edge_samples` for every predicated matchRule of a route-mode matcher."""
    out = []
    for rule in matcher.get('routeRules', []):
        for m in rule['matchRules']:
            if _value_predicates(m):
                out += edge_samples(match_path(m), m)
    return out


def counts(matcher: dict) -> dict:
    """Rules and predicates against LIMITS. Each matchRule is one path predicate plus its
    header and query parameter matches; a path rule counts one predicate per path."""
    if mode(matcher) == 'path':
        rules = matcher.get('pathRules', [])
        return {'rules': len(rules), 'predicates': sum(len(r['paths']) for r in rules), 'pathTemplateMatch': 0}
    rules = matcher['routeRules']
    matches = [m for r in rules for m in r['matchRules']]
    return {'rules': len(rules), 'predicates': sum(1 + len(m.get('headerMatches', [])) +
                                                   len(m.get('queryParameterMatches', [])) for m in matches),
            'pathTemplateMatch': sum('pathTemplateMatch' in m for m in matches)}


def check_limits(matcher: dict, limits=LIMITS) -> dict:
    c = counts(matcher)
    over = [k for k, v in c.items() if v > limits[k]]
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


def _request(sample) -> tuple[str, tuple]:
    return (sample, ()) if isinstance(sample, str) else sample


def show(sample) -> str:
    url, headers = _request(sample)
    return url + ''.join(f' [{n}: {v}]' for n, v in headers)


def changes(before: dict, after: dict, samples: list) -> list[tuple]:
    """Every (method, sample, before target, after target) that differs between two matchers.
    A sample is a URL (path and query) or (URL, ((header, value), ...))."""
    out = []
    for sample in sorted(set(samples), key=show):
        url, headers = _request(sample)
        for method in METHODS:
            a, b = resolve(before, method, url, headers), resolve(after, method, url, headers)
            if a != b:
                out.append((method, sample, a, b))
    return out


def diff(before: dict, after: dict, samples: list) -> list[str]:
    """`changes` as lines; empty means equivalent."""
    return [f'{method} {show(s)}: {_name(a)} -> {_name(b)}' for method, s, a, b in changes(before, after, samples)]


def _name(t: dict) -> str:
    if 'unverified' in t:
        return 'unverified(' + '|'.join(t['unverified']) + ')'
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
    A request a query or header predicate selects is left to the dry diff too: the reference
    does not say whether a test path may carry a query.
    OPTIONS never takes a method-scoped rule, so a path every method agrees on also gives a
    request with no method that answer.
    """
    out = [{'description': 'api default', 'host': host, 'path': '/url-map-sample-default',
            'service': default_target(matcher)['service']}]
    source = matcher
    if any(r.get('description') == PYTHON_CORS for r in matcher.get('routeRules', [])):
        # The default depends on the method. Keep the explicit service tests,
        # leaving the hundreds of generated fallbacks to the offline replay.
        out = []
        source = {**matcher, 'routeRules': [r for r in matcher['routeRules']
                                           if r.get('description') not in (PYTHON_CORS, PYTHON_FALLBACK)]}
    for path in dict.fromkeys(p for p in rule_samples(source) if isinstance(p, str) and '?' not in p):
        # a test holds a path, no query; headers would fix no method either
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


def managed_rules(matcher: dict, description: str, url_paths: set[str], fallback: str | None = None) -> list[dict]:
    """The rules that belong to one managed apid route set, in either mode."""
    if mode(matcher) == 'path':
        return [r for r in matcher.get('pathRules', []) if url_paths & set(r['paths'])]
    mine = []
    for r in matcher['routeRules']:
        preds = {path_predicate(m) for m in r['matchRules']}
        # A rule on a managed path is claimed (a carried rule, or drift to refuse) unless it
        # holds query or header predicates: those select a subset of the path's requests and
        # belong to whoever described them; the fall-through check refuses any that intercept.
        on_path = preds & {next(iter(match_for(p).items())) for p in url_paths}
        # The transport-probe wave owns only GET/HEAD/DELETE. Its rule
        # can coexist with the later tool POST split on the same two paths.
        if (description == 'apid wave mcp-read-post' and r.get('description') == 'apid wave mcp-hosted'
                and all(_methods(m) and 'POST' not in _methods(m) for m in r['matchRules'])):
            continue
        if (description == 'apid wave mcp-hosted' and r.get('description') == 'apid wave mcp-read-post'
                and all(_methods(m) == {'POST'} and match_path(m) in ('/v1/mcp', '/v1/mcp/sse')
                        and 'fullPathMatch' in m for m in r['matchRules'])):
            continue
        if fallback and r.get('service') == fallback and r.get('description') != description:
            continue  # Keep the incumbent's own exact rule underneath a method-only split.
        if r.get('description', '').endswith(GUARDS):
            continue  # a wave's guards are counted by managed_guards, never as its live rule
        if r.get('description') == description or (on_path and not any(_value_predicates(m) for m in r['matchRules'])):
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


GUARDS = ' guards'


def guard_rule(guards: list[tuple], priority: int, description: str, incumbent: str) -> dict:
    """A wave's guards: one route rule above the wave's own that sends every request a guard
    selects to the backend incumbent at 100%. A guard is (method, path, predicates) like a wave
    route: path, `:method`, and exactMatch/presentMatch query or header predicates (no regex)."""
    return {'priority': priority, 'description': description + GUARDS, 'matchRules': native_matches(guards),
            'service': incumbent}


def managed_guards(matcher: dict, description: str) -> list[dict]:
    return [r for r in matcher.get('routeRules', []) if r.get('description') == description + GUARDS]


def _check_guards(matcher: dict, routes, priority: int, description: str, guards, guard_priority, incumbent: str):
    """The order property: while the wave rule holds any weight, its guards stand above it in
    their reviewed form, and every request a guard selects together with a wave route reaches
    the incumbent. Without a weighted wave rule, guards may stand or be gone."""
    live = managed_guards(matcher, description)
    expected = [guard_rule(guards, guard_priority, description, incumbent)] if guards else []
    if live and live != expected:
        raise ValueError(f'{description}: the live guards differ from the reviewed guards')
    mine = [r for r in managed_rules(matcher, description, {p for _, p, *_ in routes}) if r.get('description') == description]
    if not mine or not guards:
        return
    if not live or not guard_priority < priority:
        raise ValueError(f'{description}: the wave rule holds weight without all its guards above it')
    for method, s in guarded_requests(routes, guards):
        url, headers = _request(s)
        if resolve(matcher, method, url, headers) != {'service': incumbent}:
            raise ValueError(f'{description}: guarded request {method} {show(s)} reaches apid')


def guarded_requests(routes, guards) -> list[tuple]:
    """(method, request) for each guard joined with each wave route on its method and path: the
    route's own predicate sample plus the guard's, so the request matches both rules."""
    out = []
    for gm, gp, *gx in guards:
        (g,) = native_matches([(gm, gp, gx[0] if gx else {})])
        for method, p, *extra in routes:
            if method != gm or match_path(g) != match_path(native_matches([(method, p)])[0]):
                continue
            (m,) = native_matches([(method, p, extra[0] if extra else {})])
            url, headers = _request(predicate_sample(match_path(m), m))
            gurl, gheaders = _request(predicate_sample(match_path(g), g))
            q = '&'.join(x for x in (url.partition('?')[2], gurl.partition('?')[2]) if x)
            joined = url.partition('?')[0] + ('?' + q if q else '')
            hs = tuple(headers) + tuple(gheaders)
            out.append((method, (joined, hs) if hs else joined))
    return out


def managed_weight(matcher: dict, routes: list[tuple[str, str]], priority: int, description: str,
                   stages: tuple, incumbent: str, apid: str, guards: list[tuple] = (), guard_priority: int | None = None,
                   method_only: bool = False) -> int:
    """The live stage of a managed route set in route mode. Accepts the native method-scoped
    rule and the method-agnostic rule a conversion carried over. Refuses drift, a priority
    clash, and any route that would not otherwise reach the backend incumbent. Guards
    (`guard_rule`) are not live rules of the wave; a weighted wave rule without them is refused."""
    url_paths = {p for _, p, *_ in routes}
    # On an inverted map the incumbent's explicit fallback must survive a wave change.
    inverted = matcher.get('defaultService') == apid
    mine = managed_rules(matcher, description, url_paths, incumbent if method_only or inverted else None)
    guard_live = managed_guards(matcher, description)
    others = {**matcher, 'routeRules': [r for r in matcher['routeRules'] if r not in mine and r not in guard_live]}
    if guards and any(r['priority'] == guard_priority for r in others['routeRules']):
        raise ValueError(f'another route rule holds priority {guard_priority}')
    _check_guards(matcher, routes, priority, description, guards, guard_priority, incumbent)
    for method, s in route_requests(routes):
        url, headers = _request(s)
        if method_only and any(r['priority'] < priority and
                               any(match_rule_matches(m, method, split(url)[0]) for m in r['matchRules'])
                               for r in others['routeRules']):
            raise ValueError(f'{method} {show(s)} would be shadowed by a higher-priority rule')
        if resolve(others, method, url, headers) != {'service': incumbent}:
            raise ValueError(f'{method} {show(s)} does not fall through to the backend incumbent')
    if any(r['priority'] == priority for r in others['routeRules']):
        raise ValueError(f'another route rule holds priority {priority}')
    if not mine:
        return 0
    if len(mine) != 1:
        raise ValueError(f'{description}: more than one live rule')
    (r,) = mine
    forms = [native_matches(routes)]
    if not method_only and STATUS_POLL not in url_paths:  # a path rule could never have carried this GET-only regex
        forms.append(carried_matches(sorted(url_paths)))
    if r.get('description') != description or r['priority'] != priority or r['matchRules'] not in forms:
        raise ValueError(f'{description}: the live rule differs from every reviewed form')
    for weight in stages[1:]:
        if target(r) == target(managed_rule(routes, priority, description, weight, incumbent, apid)):
            return weight
    raise ValueError(f'{description}: the live weight differs from every reviewed stage')


def managed_plan(matcher: dict, routes: list[tuple[str, str]], priority: int, description: str,
                 to_weight: int, incumbent: str, apid: str, guards: list[tuple] = (), guard_priority: int | None = None,
                 method_only: bool = False) -> dict:
    """The route-mode matcher with the managed rule at to_weight (0 removes it). Verifies that
    no request outside the managed routes changes target.

    Guards ride in the same patch as the wave rule, which Google applies as one map: a plan that
    gives the rule weight puts the guards above it, and the inverse to 0 removes both together,
    so no request ever meets a weighted wave rule without its guards (`_check_guards`)."""
    url_paths = {p for _, p, *_ in routes}
    # On an inverted map the incumbent's explicit fallback must survive a wave change.
    inverted = matcher.get('defaultService') == apid
    mine = managed_rules(matcher, description, url_paths, incumbent if method_only or inverted else None)
    out = deepcopy(matcher)
    out['routeRules'] = [r for r in out['routeRules'] if r not in mine and r not in managed_guards(matcher, description)]
    if to_weight:
        added = [managed_rule(routes, priority, description, to_weight, incumbent, apid)]
        if guards:
            if guard_priority is None or not guard_priority < priority:
                raise ValueError(f'{description}: guards need a priority above the wave rule ({priority})')
            added.append(guard_rule(guards, guard_priority, description, incumbent))
        out['routeRules'] = sorted([*out['routeRules'], *added], key=lambda r: r['priority'])
    check_limits(out, INVERTED_LIMITS if inverted else LIMITS)
    _check_guards(out, routes, priority, description, guards, guard_priority, incumbent)
    # Any method of the managed paths may move (a carried method-agnostic rule moves them all);
    # nothing on another rule's paths may.
    moved = {s for _, s in route_requests(routes)}
    samples = rule_samples(matcher) + rule_samples(out) + predicate_edges(matcher) + predicate_edges(out)
    for method, s, a, b in changes(matcher, out, samples):
        url, headers = _request(s)
        # Another wave may sample a header on a plain route. That route
        # already owns every header variant of its exact method and URL.
        if headers and any((method, url) == (m, p) and not (extra and extra[0]) for m, p, *extra in routes):
            continue
        if s not in moved and not _edge_of(s, routes):
            raise ValueError(f'{description}: the change would also move {method} {show(s)}: {_name(a)} -> {_name(b)}')
    return out


def route_requests(routes: list[tuple]) -> list[tuple]:
    """(method, request) samples of a managed route set: the bare path and, for a predicated
    route, a request its predicates select."""
    out = []
    for method, p, *extra in routes:
        out.append((method, sample(p)))
        if extra and extra[0]:
            (m,) = native_matches([(method, p, extra[0])])
            out.append((method, predicate_sample(match_path(m), m)))
    return out


def _edge_of(s, routes: list[tuple]) -> bool:
    """An unverified shape of the managed routes' own predicates (it is the rule set's to keep
    on Python, which a replay checks; see `edge_samples`)."""
    for method, p, *extra in routes:
        if extra and extra[0]:
            (m,) = native_matches([(method, p, extra[0])])
            if s in edge_samples(match_path(m), m):
                return True
    return False
