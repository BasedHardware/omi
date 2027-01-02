"""Offline, fingerprint-preserving default change (R-20261230-02)."""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
import json
import re

import canary
import urlmap


def pattern(path: str) -> str:
    """Canonical ALB path. Go ServeMux's {$} is an end anchor, not a wildcard."""
    path = path.removesuffix('{$}')
    if not path.startswith('/') or any(c in path for c in '?#*'):
        raise ValueError('expected an absolute route pattern')
    parts = path.split('/')
    for i, part in enumerate(parts):
        if '{' not in part and '}' not in part:
            continue
        if re.fullmatch(r'\{\w+\}', part):
            parts[i] = '*'
        elif i == len(parts) - 1 and re.fullmatch(r'\{\w+(:path|\.\.\.)\}', part):
            parts[i] = '**'
        else:
            raise ValueError(f'unsupported route template {path}')
    return '/'.join(parts)


def inventory(apid, python):
    if not apid or not python:
        raise ValueError('both --apid and --python route dumps are required')
    return {(r['method'], pattern(r['path'])) for r in [*apid, *python]}


def exceptions(paths, wave_prefixes):
    """Only coalesce dynamic siblings below a literal resource boundary.

    These are *last* priority fallbacks. No exception can intercept a Go match,
    including a template, a query-specific split or an unusual header reading.
    Keep static paths exact outside the collapsed subtrees.
    """
    stems = Counter(p.split('*', 1)[0] for p in paths if '*' in p)
    prefixes = set(wave_prefixes)
    for stem in sorted(stems, key=len):
        if stems[stem] > 1 and stem.count('/') >= 3 and not stem.startswith(tuple(prefixes)):
            prefixes.add(stem)
    for prefix in sorted(prefixes):
        yield {'prefixMatch': prefix}
    for path in sorted(paths):
        if not path.startswith(tuple(prefixes)):
            yield {'pathTemplateMatch' if '*' in path else 'fullPathMatch': path}


def invert(snapshot, apid, python):
    """Keep every existing decision in order. Replace only the default fall-through."""
    matcher = canary._matcher(snapshot)
    if urlmap.default_target(matcher) != {'service': canary.INCUMBENT}:
        raise ValueError('expected a Python-default routeRules snapshot')
    if sum(h['pathMatcher'] == matcher['name'] for h in snapshot['hostRules']) != 1:
        raise ValueError('api matcher shared by other hosts')
    routes = inventory(apid, python)
    rules = matcher.get('routeRules', [])
    urlmap.check_limits(matcher)
    for rule in rules:
        for m in rule['matchRules']:
            key, value = urlmap.path_predicate(m)
            methods = urlmap._methods(m)
            if key == 'prefixMatch' and value in ('', '/') and not m.get('headerMatches') and not m.get('queryParameterMatches'):
                raise ValueError('a catch-all hides the default')
            if canary._to_apid(rule) and (methods is None or 'OPTIONS' in methods):
                if rule['priority'] == canary.PRIORITY and value == canary.PATH and methods is None:
                    raise ValueError('priority 10 update-policy could intercept OPTIONS. Re-plan separately with '
                                     'canary.plan(saved, 100, 100) for the 100% stage and take a fresh snapshot')
                raise ValueError('a Go rule could intercept OPTIONS. Re-plan all carried apid rules as '
                                 'method-scoped routeRules before generating the inversion')
    # An existing unconditional path already has its own backend (sync,
    # integration, listen). Never synthesize that split from a route name.
    covered = {m['fullPathMatch'] for r in rules for m in r['matchRules'] if set(m) == {'fullPathMatch'}}
    prefixes = tuple(m['prefixMatch'] for r in rules for m in r['matchRules'] if set(m) == {'prefixMatch'})
    # Keep fall-through for other methods on Go paths and for dark routes.
    # The higher priority Go rules never enter this fallback.
    paths = {p for _, p in routes if p not in covered and not p.startswith(prefixes)}
    # A wave may own a reviewed prefix wider than its route template. The
    # entire prefix must still have its Python inverse when the wave is removed.
    wave_prefixes = {m['prefixMatch'] for r in rules if canary._to_apid(r) for m in r['matchRules']
                     if 'prefixMatch' in m and not m['prefixMatch'].startswith(prefixes)}
    if '' in wave_prefixes or '/' in wave_prefixes:
        raise ValueError('a wave prefix would hide the default')
    out = deepcopy(snapshot)
    result = canary._matcher(out)
    result['defaultService'] = canary.TARGET
    priority = max([urlmap.CONVERTED_BASE, *(r['priority'] for r in rules)]) + 1
    # Preflights for explicit Python service splits keep that service.
    target_rules = result.setdefault('routeRules', [])
    target_rules.append({
        'priority': priority, 'description': urlmap.PYTHON_CORS,
        'matchRules': [{'prefixMatch': '/', 'headerMatches': [{'headerName': ':method', 'exactMatch': 'OPTIONS'}]}],
        'service': canary.INCUMBENT,
    })
    for index, match in enumerate(exceptions(paths, wave_prefixes), start=1):
        target_rules.append({'priority': priority + index, 'description': urlmap.PYTHON_FALLBACK,
                             'matchRules': [match], 'service': canary.INCUMBENT})
    urlmap.check_limits(result, urlmap.INVERTED_LIMITS)
    # The old default assertion is methodless. All other existing tests must
    # still pass. Do not expand hundreds of exceptions into >100 UrlMapTests.
    out['tests'] = [t for t in out.get('tests', []) if not (
        t.get('host') == canary.CONTRACT['host'] and t['path'] == '/url-map-sample-default')]
    if len(out['tests']) > urlmap.LIMITS['tests']:
        raise ValueError('too many URL map tests')
    if not out['tests']:
        del out['tests']
    return out


def overlaps(path, match):
    """Conservative intersection of a Go pattern and a reviewed Go rule's path."""
    key, value = urlmap.path_predicate(match)
    if '*' not in path:
        return urlmap.match_rule_matches({key: value}, '', path)
    if key == 'regexMatch':  # path_predicate accepts only STATUS_POLL
        value = '/v2/sync-local-files/*'
    if key == 'prefixMatch':
        value = value.rsplit('/', 1)[0] + '/**'  # include partial-segment prefixes
    if key == 'pathTemplateMatch':
        value = canonical_template(value)
    left, right = path.split('/'), value.split('/')
    for a, b in zip(left, right):
        if '**' in (a, b):
            return True
        if a != b and '*' not in (a, b):
            return False
    return len(left) == len(right)


def may_route_to_go(rules, method, path):
    """Rules are in priority order. Only a proven full exclusion ends the scan."""
    for rule in rules:
        for match in rule['matchRules']:
            methods = urlmap._methods(match)
            if methods is not None and method not in methods:
                continue
            if not overlaps(path, match):
                continue
            if canary._to_apid(rule):
                return True
            if urlmap._value_predicates(match):
                continue
            key, value = urlmap.path_predicate(match)
            if ('*' not in path or (key == 'prefixMatch' and path.split('*', 1)[0].startswith(value))
                    or (key == 'pathTemplateMatch' and re.sub(r'\{[^}]+\}', '*', value) == path)):
                return False
    return False


def canonical_template(template):
    return re.sub(r'\{[^}=]+(?:=(\*\*?))?\}', lambda m: m[1] or '*', template)


def template_covers(template, path):
    """Containment for whole-segment ALB templates, including a trailing catch-all."""
    parts = path.split('/')
    segments = canonical_template(template).split('/')
    for i, segment in enumerate(segments):
        if i >= len(parts):
            return False
        if segment == '**':
            return i == len(segments) - 1
        if segment == '*' and parts[i] not in ('', '**'):
            continue
        if segment != parts[i]:
            return False
    return len(segments) == len(parts)


def guard_python(snapshot, python, reviewed=None):
    """Require a fallback and reject unreviewed interception before that fallback."""
    if not python:
        raise ValueError('empty Python route dump')
    matcher = canary._matcher(snapshot)
    default = urlmap.default_target(matcher)
    if default == {'service': canary.INCUMBENT}:
        return {'default': 'backend'}
    if default != {'service': canary.TARGET} or urlmap.mode(matcher) != 'route':
        raise ValueError('unexpected api.omi.me default or matcher mode')

    # A reviewed wave owns specific method/pattern pairs, never its entire prefix.
    # Only grant those exceptions when its deployed predicates match the contract.
    rules = sorted(matcher['routeRules'], key=lambda r: r['priority'])
    approved = set()
    active = set()
    for rule in rules:
        contract = (reviewed or {}).get(rule['priority'])
        if contract and canary._to_apid(rule):
            description, matches, keys = contract
            if rule.get('description') == description and rule['matchRules'] == matches:
                approved.update(keys)
                active.add(rule['priority'])

    def covered(method, path):
        for rule in rules:
            if canary._to_apid(rule):
                # Reviewed routes can also contain a more specific reviewed Go route.
                if rule['priority'] in active and (method, path) in approved:
                    continue
                for match in rule['matchRules']:
                    methods = urlmap._methods(match)
                    if (methods is None or method in methods) and overlaps(path, match):
                        return False
            elif rule.get('service'):
                # A method guard can protect a literal from a later Go template.
                # Query and other header guards leave some requests exposed.
                for match in rule['matchRules']:
                    methods = urlmap._methods(match)
                    if (methods is not None and method not in methods) or urlmap._value_predicates(match):
                        continue
                    if match.get('fullPathMatch') == path and '*' not in path:
                        return True
                    if 'prefixMatch' in match and path.partition('*')[0].startswith(match['prefixMatch']):
                        return True
                    if 'pathTemplateMatch' in match and template_covers(match['pathTemplateMatch'], path):
                        return True
        return False

    missing = sorted({f"{r['method']} {r['path']}" for r in python
                      if not covered(r['method'], pattern(r['path']))})
    if missing:
        raise ValueError('Release must check apid waves and Python exceptions before promotion. '
                         'Uncovered routes: ' + ', '.join(missing))
    return {'default': 'apid', 'checked': len(python)}


def verified_source(snapshot, apid, python):
    """Prove the entire fallback, including templates, without sampling path parameters."""
    source = deepcopy(snapshot)
    matcher = canary._matcher(source)
    matcher['defaultService'] = canary.INCUMBENT
    matcher['routeRules'] = [r for r in matcher.get('routeRules', [])
                             if r.get('description') not in (urlmap.PYTHON_CORS, urlmap.PYTHON_FALLBACK)]
    expected = invert(source, apid, python)
    if canary._matcher(expected) != canary._matcher(snapshot):
        raise ValueError('unproven apid default: Python exceptions differ from the route dumps')
    return source


def shapes(rows):
    """Sanitized JSONL. Never echo a caller's URL, query, or header values."""
    for i, line in enumerate(rows, 1):
        row = json.loads(line)
        if set(row) - {'method', 'path', 'query', 'headers', 'count'}:
            raise ValueError(f'unsupported shape fields at row {i}')
        method, path = row['method'], row['path']
        headers = row.get('headers', [])
        if isinstance(headers, dict):
            headers = headers.items()
        if row.get('query'):
            if '?' in path:
                raise ValueError(f'duplicate query at row {i}')
            path += '?' + row['query']
        if not path.startswith('/') or '#' in path or not method or method.upper() != method:
            raise ValueError(f'invalid request shape at row {i}')
        pairs = tuple((k, v) for k, v in headers)
        if any(not isinstance(k, str) or not isinstance(v, str) or k.startswith(':') for k, v in pairs):
            raise ValueError(f'invalid headers at row {i}')
        yield method, path, pairs


def replay(before, after, apid, python, rows, expected):
    """Compare complete weighted targets, including each ambiguous predicate reading."""
    a, b = canary._matcher(before), canary._matcher(after)
    known = inventory(apid, python)
    problems = []
    # Bind the replay to the complete deterministic output. A hand-edited rule
    # could otherwise move a request that happened not to appear in the window.
    if after != expected:
        problems.append('candidate differs from generated inversion')
    problems += urlmap.test_failures(canary.CONTRACT['host'], b, after.get('tests', []))
    paths = {p for _, p in known}
    templates = [urlmap._template_regex(p) for p in paths if '*' in p]
    samples = {(method, p.replace('**', 'a/b').replace('*', 'sample'), ()) for method, p in known}
    samples |= {('OPTIONS', p, ()) for _, p, _ in samples}
    for s in urlmap.rule_samples(a) + urlmap.predicate_edges(a):
        samples.update((m, *urlmap._request(s)) for m in urlmap.METHODS)
    supplied = set(shapes(rows))
    if not supplied:
        raise ValueError('empty request replay')
    moves, unknown = [], 0
    for i, (method, url, headers) in enumerate(sorted(samples | supplied), 1):
        old = urlmap.resolve_all(a, method, url, headers)
        new = urlmap.resolve_all(b, method, url, headers)
        if old == new:
            continue
        path = urlmap.split(url)[0]
        if (method != 'OPTIONS' and old == [{'service': canary.INCUMBENT}] and new == [{'service': canary.TARGET}]
                and path not in paths and not any(t.fullmatch(path) for t in templates)):
            unknown += 1
        else:
            moves.append(i)
    return {'equivalent': not problems and not moves, 'problems': problems, 'knownRoutes': len(known),
            'replayShapes': len(supplied), 'samples': len(samples | supplied), 'routeMoves': len(moves),
            'movedSampleIndexes': moves, 'unknownToGo': unknown, 'after': urlmap.check_limits(b, urlmap.INVERTED_LIMITS)}
