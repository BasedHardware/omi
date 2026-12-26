"""Derived cases and the OpenAPI slice.

`derive` makes new `given`/`when` pairs from a unit's recorded cases with a seeded generator:
boundary values, an absent optional field, Unicode text, a reordered list, a second tenant.
The recorder then records them like any other case. Written outside the repository they are
the held-out set: the lane sees only how many pass (`make parity HELD_OUT=<dir>`).

`write_openapi` writes the unit's slice of the app's OpenAPI document, which the Go runner
checks every Go response against.
"""

from __future__ import annotations

import copy
import json
import random
import re
import sys
from pathlib import Path
from typing import Any, Callable

from .snapshot import canonical, case_files, corpus_dir, load_case, unit_entry

BOUNDARY_NUMBERS = ['0', '1', '-1', '2', '500', '501', '2147483648']
UNICODE_TEXT = 'Zażółć gęślą jaźń — 東京で緑茶を飲む 🍵'
VARIANT_TENANT = 'uid-test-variant'
BEARER = re.compile(r'^Bearer apitest-admin-key-0123456789abcdef(.+)$')


def _strings(node: Any, path: tuple = ()) -> list[tuple]:
    """Paths of every string leaf."""
    if isinstance(node, str):
        return [path]
    if isinstance(node, dict):
        return [found for key in sorted(node) for found in _strings(node[key], path + (key,))]
    if isinstance(node, list):
        return [found for index, child in enumerate(node) for found in _strings(child, path + (index,))]
    return []


def _lists(node: Any, path: tuple = ()) -> list[tuple]:
    found = []
    if isinstance(node, list):
        if len(node) > 1:
            found.append(path)
        for index, child in enumerate(node):
            found.extend(_lists(child, path + (index,)))
    elif isinstance(node, dict):
        for key in sorted(node):
            found.extend(_lists(node[key], path + (key,)))
    return found


def _at(node: Any, path: tuple) -> Any:
    for step in path:
        node = node[step]
    return node


def _boundary(case: dict, rng: random.Random) -> bool:
    numeric = [pair for pair in case['when'].get('query') or [] if re.fullmatch(r'-?\d+', str(pair[1]))]
    if not numeric:
        return False
    rng.choice(numeric)[1] = rng.choice(BOUNDARY_NUMBERS)
    return True


def _absent_field(case: dict, rng: random.Random) -> bool:
    body = case['when'].get('json')
    if not isinstance(body, dict) or not body:
        return False
    del body[rng.choice(sorted(body))]
    return True


def _unicode(case: dict, rng: random.Random) -> bool:
    body = case['when'].get('json')
    paths = _strings(body) if body is not None else []
    if not paths:
        return False
    path = rng.choice(paths)
    _at(body, path[:-1])[path[-1]] = UNICODE_TEXT
    return True


def _reorder(case: dict, rng: random.Random) -> bool:
    when = case['when']
    paths = _lists(when.get('json')) if when.get('json') is not None else []
    if paths:
        _at(when['json'], rng.choice(paths)).reverse()
        return True
    if len(when.get('query') or []) > 1:
        when['query'].reverse()
        return True
    return False


def _second_tenant(case: dict, rng: random.Random) -> bool:
    del rng
    for name, value in case['when'].get('headers') or []:
        match = BEARER.match(value) if name.lower() == 'authorization' else None
        if match and match.group(1) != VARIANT_TENANT:
            swapped = json.loads(
                json.dumps({'given': case['given'], 'when': case['when']}).replace(match.group(1), VARIANT_TENANT)
            )
            case['given'], case['when'] = swapped['given'], swapped['when']
            return True
    return False


TRANSFORMS: list[tuple[str, Callable[[dict, random.Random], bool]]] = [
    ('boundary', _boundary),
    ('absent-field', _absent_field),
    ('unicode', _unicode),
    ('reorder', _reorder),
    ('second-tenant', _second_tenant),
]


def derive(unit: str, seed: int, count: int, out: Path) -> list[Path]:
    """Write up to `count` unrecorded variant cases into `out`; the same seed gives the same files."""
    bases = [load_case(path, unit) for path in case_files(corpus_dir(unit))]
    bases = [case for case in bases if case.get('then') is not None and '-variant-' not in case['id']]
    if not bases:
        raise SystemExit(f'port_goldens: unit {unit} has no recorded case to derive from')
    rng = random.Random(seed)
    seen = {canonical({'given': case['given'], 'when': case['when']}) for case in bases}
    out.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for _ in range(count * 50):
        if len(written) >= count:
            break
        label, transform = rng.choice(TRANSFORMS)
        case = copy.deepcopy(rng.choice(bases))
        if not transform(case, rng):
            continue
        key = canonical({'given': case['given'], 'when': case['when']})
        if key in seen:
            continue
        seen.add(key)
        case['id'] = f'{unit}-variant-{seed}-{len(written) + 1:03d}-{label}'
        case['then'], case['python'], case['expect_go'] = None, None, None
        path = out / f'{case["id"]}.json'
        path.write_text(canonical(case), encoding='utf-8')
        written.append(path)
    print(f'port_goldens: unit={unit} seed={seed} derived={len(written)} of {count} requested into {out}')
    return written


def _template_pattern(template: str) -> re.Pattern:
    return re.compile('^' + re.sub(r'\\\{[^/]+?\\\}', '[^/]+', re.escape(template)) + '$')


def _references(node: Any, found: set[str]) -> None:
    if isinstance(node, dict):
        ref = node.get('$ref')
        if isinstance(ref, str) and ref.startswith('#/components/schemas/'):
            found.add(ref.rsplit('/', 1)[1])
        for child in node.values():
            _references(child, found)
    elif isinstance(node, list):
        for child in node:
            _references(child, found)


def openapi_slice(document: dict, routes: set[tuple[str, str]]) -> dict:
    """The operations a unit owns, with every schema they reach."""
    paths: dict[str, dict] = {}
    for template, operations in document.get('paths', {}).items():
        pattern = _template_pattern(template)
        for method, operation in operations.items():
            if any(m.lower() == method and (p == template or pattern.match(p)) for m, p in routes):
                paths.setdefault(template, {})[method] = operation
    schemas = document.get('components', {}).get('schemas', {})
    wanted: set[str] = set()
    _references(paths, wanted)
    reached: set[str] = set()
    while wanted - reached:
        name = sorted(wanted - reached)[0]
        reached.add(name)
        _references(schemas.get(name, {}), wanted)
    return {
        'openapi': document.get('openapi'),
        'paths': paths,
        'components': {'schemas': {name: schemas[name] for name in sorted(reached) if name in schemas}},
    }


def write_openapi(unit: str) -> int:
    """Write parity/corpus/<unit>/openapi.json from the real app."""
    from .app import _Blocked, _hermetic_app, freeze_clock, parse_instant, seed_ids
    from .providers import ProviderStub
    from .snapshot import loopback_emulator_host

    loopback_emulator_host()
    entry = unit_entry(unit)
    routes = {(route['method'], route['path']) for route in entry.get('routes') or []}
    if not routes:
        for path in case_files(corpus_dir(unit)):
            when = load_case(path, unit)['when']
            routes.add((when['method'], when['path']))
    if not routes:
        print(f'port_goldens: unit {unit} names no route and has no case', file=sys.stderr)
        return 2
    freeze_clock(parse_instant('2026-01-02T03:04:05Z'))
    seed_ids(1)
    stub = ProviderStub([])
    app, _ = _hermetic_app('demo-parity-openapi', stub, _Blocked(), unit)
    stub.close()
    sliced = openapi_slice(app.openapi(), routes)
    if not sliced['paths']:
        print(f'port_goldens: no OpenAPI operation matches the routes of unit {unit}', file=sys.stderr)
        return 2
    target = corpus_dir(unit) / 'openapi.json'
    target.write_text(canonical(sliced), encoding='utf-8')
    print(
        f'port_goldens: unit={unit} openapi paths={len(sliced["paths"])} schemas={len(sliced["components"]["schemas"])}'
    )
    return 0
