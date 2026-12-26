"""Deterministic, one-parameter-at-a-time probes of the local FastAPI schema."""

import json
import os
import re
from pathlib import Path
from urllib.request import Request, urlopen


def schema_of(spec, schema):
    if '$ref' in schema:
        return schema_of(spec, spec['components']['schemas'][schema['$ref'].split('/')[-1]])
    if 'anyOf' in schema:
        return schema_of(spec, next(s for s in schema['anyOf'] if s.get('type') != 'null'))
    if 'items' in schema:
        return schema_of(spec, schema['items'])
    return schema


def samples(spec, param):
    schema = schema_of(spec, param['schema'])
    name = param['name'].lower()
    kind = schema.get('type')
    if kind in ('integer', 'number'):
        lo, hi = schema.get('minimum', 0), schema.get('maximum', 1000)
        yield from map(str, [2025 if name == 'year' else max(1, lo), lo, hi, lo - 1, hi + 1, 1.5])
    elif kind == 'boolean':
        yield from ('false', 'true', '0', '1', '2')
    else:
        examples = {
            'channel': 'all',
            'after': '0-1',
            'statuses': 'completed',
            'sources': 'omi',
            'source': 'omi',
            'surface': 'mobile',
            'query': 'Fixture',
            'version': '1.0.0',
            'version_type': 'app',
            'tz': 'UTC',
            'x-app-platform': 'ios',
            'x-app-version': '1.0.0',
            'type': 'project',
            'secret-key': os.environ['ADMIN_KEY'],
            'x-admin-key': os.environ['ADMIN_KEY'],
            'start_date': '2026-01-01',
            'end_date': '2026-01-03',
            'date': '2026-01-01',
        }
        if schema.get('enum'):
            yield from map(str, schema['enum'])
        elif schema.get('format') == 'date-time':
            yield '2026-01-01T00:00:00Z'
        else:
            yield examples.get(name, 'many0')
        yield 'x' * max(1, schema.get('minLength', 1))
        yield '0'
        size = schema.get('maxLength', 256)
        yield 'x' * size
        yield 'x' * (size + 1)
    yield ''
    yield '雪'
    yield 'wrong-type'


def probes(spec, pattern, bearer):
    path = pattern.replace('{$}', '')
    operation = spec['paths'].get(path, {}).get('get', {})
    params = operation.get('parameters', [])
    fields = {'query': {}, 'header': {'authorization': bearer}, 'path': {}}
    for p in params:
        if p['in'] in fields and p.get('required'):
            name = p['name'].lower() if p['in'] == 'header' else p['name']
            fields[p['in']].setdefault(name, next(samples(spec, p)))

    def case():
        target = re.sub(r'{([^}]+)}', lambda m: fields['path'].get(m[1], 'many0'), path)
        return dict(method='GET', path=target, query=fields['query'].copy(), headers=fields['header'].copy())

    if path == '/v1/telemetry/client/aggregates':
        fields['header']['x-admin-key'] = os.environ['ADMIN_KEY']
    if path == '/v2/sync-local-files/{job_id}':
        fields['path']['job_id'] = 'bp_go_' + 'a' * 64
    if path == '/v1/conversations/{conversation_id}':
        fields['path']['conversation_id'] = 'omi'
    yield case()
    yield dict(case(), headers={})
    for p in params:
        where = p['in']
        if where not in fields:
            continue
        name = p['name'].lower() if where == 'header' else p['name']
        group = fields[where]
        old = group.get(name)
        values = list(samples(spec, p))
        if where != 'path':
            values.append(['wrong-type', old or values[0]])
        else:
            values.append('single0')
        for value in values:
            if where == 'path' and not value:
                continue
            group[name] = value
            yield case()
        if old is None:
            del group[name]
        else:
            group[name] = old


if __name__ == '__main__':
    out = Path(os.environ['PARITY_DIR'])
    with urlopen('http://127.0.0.1:18080/openapi.json', timeout=30) as response:
        spec = json.load(response)
    (out / 'openapi.json').write_text(json.dumps(spec))
    cases = json.loads((out / 'cases').read_text())
    bearer = cases[0]['headers']['Authorization']
    first = Request('http://127.0.0.1:18080/v1/conversations?limit=1', headers={'Authorization': bearer})
    with urlopen(first, timeout=10) as response:
        cursor = response.headers['x-omi-next-cursor']
        if not cursor:
            raise RuntimeError('seeded page did not produce a cursor')
    cases.append(dict(cases[0], query={'limit': '1', 'cursor': cursor}))
    for headers in ({'X-Omi-Home-Page-Mode': 'legacy'}, {'X-Omi-Home-List-Transcript': '1'}):
        cases.append(dict(cases[0], headers={**cases[0]['headers'], **headers}))
    pool = json.loads((out / 'probe-auth').read_text())
    for route in json.loads((out / 'manifest').read_text()):
        pattern = route['path']
        for index, case in enumerate(probes(spec, pattern, bearer)):
            if pattern in (
                '/v1/action-items',
                '/v2/sync-local-files/{job_id}',
                '/v1/frame-requests/status/{request_id}',
            ):
                if case['headers'].get('authorization') == bearer:
                    case['headers']['authorization'] = pool[index % len(pool)]
            cases.append(case)
    unique = dict.fromkeys(json.dumps(case, sort_keys=True) for case in cases)
    labels = []
    for encoded in unique:
        case = json.loads(encoded)
        if case['query'].get('cursor') == cursor:
            case['query']['cursor'] = '<next page>'
        labels.append([case['path'], case['query'], sorted(case['headers'])])
    (out / 'inputs.json').write_text(json.dumps(labels))
    (out / 'cases').write_text('[' + ','.join(unique) + ']')
