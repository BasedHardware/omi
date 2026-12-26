"""Run mutation pairs on freshly seeded local stores and retain exact observations."""

import json
import os
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

import httpx
import psycopg
import redis
from google.cloud import firestore
from psycopg import sql

from generated import samples

UNITS = ('action-items', 'goals', 'folders', 'users', 'user-notifications', 'staged-tasks', 'telemetry')
OUT = Path(os.environ['PARITY_DIR'])


def resolve(spec, schema):
    if '$ref' in schema:
        return spec['components']['schemas'][schema['$ref'].split('/')[-1]]
    if 'anyOf' in schema:
        return resolve(spec, next(s for s in schema['anyOf'] if s.get('type') != 'null'))
    return schema


def example(spec, schema, name='', depth=0):
    schema = resolve(spec, schema)
    if depth > 5:
        return None
    if 'enum' in schema:
        return schema['enum'][0]
    if schema.get('format') == 'uuid':
        return '8f1833b2-044d-49b8-88ae-92ababcad785'
    if schema.get('format') == 'date-time':
        return '2026-01-01T00:00:00Z'
    kind = schema.get('type')
    if kind == 'object':
        fields = schema.get('properties', {})
        keys = schema.get('required') or list(fields)[:1]
        return {k: example(spec, fields[k], k, depth + 1) for k in keys}
    if kind == 'array':
        return [example(spec, schema['items'], name, depth + 1)]
    if kind == 'boolean':
        return True
    if kind in ('integer', 'number'):
        return max(1, schema.get('minimum', 1))
    return {
        'language': 'es',
        'content_hash': 'cafecafecafecafe',
        'time_zone': 'UTC',
        'platform': 'ios',
        'name': 'Travel',
        'description': 'Buy milk',
        'title': 'Read books',
        'summary': 'Fixture',
    }.get(name, 'many0')


def boundaries(schema):
    kind = schema.get('type')
    if kind == 'string':
        limit = min(schema.get('maxLength', 256), 8192)
        yield 'boundary', 'x' * limit
        yield 'over-limit', 'x' * (limit + 1)
    elif kind in ('number', 'integer'):
        yield 'minimum', schema.get('minimum', 0)
        limit = schema.get('maximum', 1000)
        yield 'boundary', limit
        yield 'over-limit', limit + 1
    elif kind == 'array':
        yield 'empty-list', []
    elif kind == 'boolean':
        yield 'coerce', 1
        yield 'over-limit', 2


def probes(spec, route):
    path, method = route['path'], route['method']
    op = spec['paths'].get(path, {}).get(method.lower(), {})
    params = op.get('parameters', [])
    query = {p['name']: next(samples(spec, p)) for p in params if p['in'] == 'query' and p.get('required')}
    target = re.sub(r'{[^}]+}', 'many0', path)
    schema = op.get('requestBody', {}).get('content', {}).get('application/json', {}).get('schema')
    body = example(spec, schema) if schema else None
    headers = {
        p['name']: next(samples(spec, p))
        for p in params
        if p['in'] == 'header' and (p.get('required') or p['name'].lower() == 'x-admin-key')
    }
    if path.endswith('/processing-backlog/process'):
        headers['Idempotency-Key'] = 'parity-request'
    if 'X-Account-Generation' in headers:
        headers['X-Account-Generation'] = '0'
    if headers:
        yield 'missing-header', target, query, body, {}
    if path.endswith('/lifecycle'):
        yield 'background', target, query, body, headers
        body = dict(body, status='paused')
    if path.endswith('location-context-consent'):
        body = dict(body, disclosure_accepted=True)
    yield 'valid', target, query, body, headers
    yield 'deleting', target, query, body, headers
    yield 'anonymous', target, query, body, {}
    if schema:
        yield 'wrong-type', target, query, 'wrong-type', headers
        if isinstance(body, dict) and body:
            field = next(iter(body))
            for label, value in [('empty', ''), ('unicode', '雪'), ('null', None)]:
                yield label, target, query, {**body, field: value}, headers
            field_schema = resolve(spec, resolve(spec, schema).get('properties', {}).get(field, {}))
            for label, value in boundaries(field_schema):
                yield label, target, query, {**body, field: value}, headers
    if '{' in path:
        yield 'missing', re.sub(r'{[^}]+}', 'absent', path), query, body, headers
    for key in query:
        yield 'repeat', target, {**query, key: ['wrong-type', query[key]]}, body, headers
    if os.environ['COHORT'] == '6':
        for p in params:
            name, where = p['name'], p['in']
            if where not in ('query', 'header', 'path') or name.lower() == 'authorization':
                continue
            values = list(dict.fromkeys(samples(spec, p)))
            if where != 'path':
                values.append(['wrong-type', values[0]])
            for i, value in enumerate(values):
                if where == 'path' and not value:
                    continue
                q = {**query, name: value} if where == 'query' else query
                h = {**headers, name: value} if where == 'header' else headers
                url = path.replace('{' + name + '}', value) if where == 'path' else target
                yield name + str(i), re.sub(r'{[^}]+}', 'many0', url), q, body, h


def documents(parent):
    for collection in parent.collections():
        for ref in collection.list_documents():
            doc = ref.get()
            if doc.exists:
                yield ref.path, doc.to_dict()
            yield from documents(ref)


def fixture(unit, uid, deleting):
    root = 'users/' + uid
    stamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
    docs = {root: dict(uid=uid, language='en', name='Fixture')}
    if deleting:
        docs['account_deletions/' + uid] = dict(wipe_status='pending_deletion')
    row = dict(id='many0', created_at=stamp, updated_at=stamp)
    if unit == 'action-items':
        docs[root + '/action_items/many0'] = dict(row, description='Bread', completed=False, deleted=False)
    if unit == 'goals':
        docs[root + '/goals/many0'] = dict(row, title='Fixture', current_value=0, target_value=5, status='active')
    if unit == 'folders':
        docs[root + '/folders/many0'] = dict(row, name='Fixture', order=0)
        docs[root + '/conversations/many0'] = dict(
            row,
            status='completed',
            deleted=False,
            started_at=stamp,
            finished_at=stamp,
            structured={'title': 'Fixture', 'overview': 'Overview'},
        )
    return docs


def postgres_snapshot(pg):
    names = pg.execute(
        "select schemaname,tablename from pg_tables where schemaname not in ('pg_catalog','information_schema')"
    ).fetchall()
    return sql.SQL(' UNION ALL ').join(
        sql.SQL('select {}, to_jsonb(t)::text from {} t').format(sql.Literal(s + '.' + n), sql.Identifier(s, n))
        for s, n in names
    )


def keep(unit, path, label, status):
    if os.environ['COHORT'] == '5':
        return (
            status == 422
            and 'pendant' not in path
            and label in 'empty null unicode wrong-type missing-header empty-list over-limit background'.split()
            or path.startswith('/v1/telemetry/client/ops/')
            and label == 'missing-header'
            or path == '/v1/announcements'
            and label == 'empty'
            or path == '/v1/users/transcription-preferences'
            and label == 'coerce'
        )
    if label == 'valid' and (
        path.endswith('/promote') or path in ('/v1/screen-activity/sync', '/v1/users/analytics/chat_message')
    ):
        return True
    select = {
        'action-items': 'Idempotency-Key4',
        'goals': 'current_value6 X-Account-Generation7',
        'chat-sessions': 'over-limit',
        'workstreams': 'wrong-type empty unicode null over-limit Idempotency-Key4 X-Account-Generation3',
        'screen-frames': 'wrong-type empty unicode null over-limit account_generation5',
        'staged-tasks': 'X-Account-Generation3',
        'insights': 'empty',
        'phone-calls': 'wrong-type null',
        'userstail': 'missing-header Idempotency-Key0 Idempotency-Key4 Idempotency-Key6',
        'edge': 'unicode empty',
        'user-content': 'wrong-type empty null',
        'user-migration': 'wrong-type empty',
    }
    return status == 422 and label in select.get(unit, '').split()


def record_create(path, body, py):
    result = py['http'][2]
    key, stamp = result['id'], result['created_at']
    doc = py['docs']['users/parity-write/' + path.split('/')[-1].replace('-', '_') + '/' + key]
    if doc['id'] != key or doc['created_at'] != datetime.fromisoformat(stamp):
        raise ValueError('unexpected Python write receipt')
    entry = dict(target=path, body=body, expected=result, document=doc)
    return json.loads(
        json.dumps(entry, default=str)
        .replace(key, '@id')
        .replace(stamp, '@time')
        .replace(str(doc['created_at']), '@time')
    )


def run():
    url = os.environ['TEST_DATABASE_URL']
    if not (
        os.environ['COHORT'] in ('5', '6')
        and os.environ['FIRESTORE_EMULATOR_HOST'] == '127.0.0.1:18085'
        and os.environ['GOOGLE_CLOUD_PROJECT'] == 'demo-parity'
        and os.environ['REDIS_DB_HOST'] == '127.0.0.1'
        and url.startswith('postgres://postgres@127.0.0.1:')
    ):
        raise RuntimeError('requires disposable parity stores')
    db = firestore.Client(project='demo-parity')
    cache = redis.Redis(
        host='127.0.0.1', port=int(os.environ['REDIS_DB_PORT']), password=os.environ['REDIS_DB_PASSWORD']
    )
    pg = psycopg.connect(url, autocommit=True)
    query = postgres_snapshot(pg)
    baseline = sorted(pg.execute(query).fetchall())
    tokens = json.loads((OUT / 'cases').read_text())
    client = httpx.Client(timeout=10, trust_env=False)
    spec = client.get('http://127.0.0.1:18080/openapi.json').json()
    tally = Counter()
    recorded = []
    creates = []
    routes = json.loads((OUT / 'manifest').read_text())
    with (OUT / 'writes.jsonl').open('w') as log:
        for route in routes:
            method, pattern, unit = route['method'], route['path'], route['unit']
            if method.lower() not in spec['paths'].get(pattern, {}):
                print('Absent from Python', method, pattern)
            for label, path, params, body, extra in probes(spec, route):
                uid = 'parity-deleting' if label == 'deleting' else 'parity-write'
                headers = {} if label == 'anonymous' else {'authorization': 'Bearer ' + tokens[uid]}
                headers.update(extra)
                wire_headers = [
                    (k.encode(), v.encode())
                    for k, vals in headers.items()
                    for v in (vals if isinstance(vals, list) else [vals])
                ]
                target = path + ('?' + urlencode(params, doseq=True) if params else '')
                sides = []
                for port in (18080, 18102):
                    client.delete(
                        'http://127.0.0.1:18085/emulator/v1/projects/demo-parity/databases/(default)/documents'
                    ).raise_for_status()
                    cache.flushdb()
                    if cache.dbsize() or sorted(pg.execute(query).fetchall()) != baseline:
                        raise RuntimeError('store reset failed')
                    batch = db.batch()
                    for key, value in fixture(unit, uid, label == 'deleting').items():
                        batch.set(db.document(key), value)
                    batch.commit()
                    r = client.request(method, f'http://127.0.0.1:{port}' + target, json=body, headers=wire_headers)
                    media = r.headers.get('content-type', '')
                    response = [
                        r.status_code,
                        media,
                        r.json() if r.content and 'json' in media else r.text,
                        {
                            k: r.headers.get_list(k)
                            for k in r.headers
                            if k
                            in (
                                'cache-control',
                                'retry-after',
                                'location',
                                'etag',
                                'www-authenticate',
                                'content-language',
                            )
                            or k.startswith('x-omi-')
                        },
                    ]
                    docs = dict(documents(db))
                    rows = sorted(pg.execute(query).fetchall())
                    keys = {k.hex(): [cache.dump(k).hex(), cache.pttl(k)] for k in sorted(cache.scan_iter())}
                    sides.append(
                        dict(
                            http=response,
                            docs=docs,
                            rows=sorted((Counter(rows) - Counter(baseline)).elements()),
                            redis=keys,
                        )
                    )
                    if rows != baseline:
                        changed = set(rows) - set(baseline)
                        for table in sorted({t for t, _ in changed}):
                            if any(t == table for t, _ in baseline):
                                raise RuntimeError('modified seeded table ' + table)
                            pg.execute(sql.SQL('DELETE FROM {}').format(sql.Identifier(*table.split('.'))))
                        if sorted(pg.execute(query).fetchall()) != baseline:
                            raise RuntimeError('Postgres reset failed')
                py, go = sides
                diff = [
                    k
                    for k in py
                    if json.dumps(py[k], sort_keys=True, default=str) != json.dumps(go[k], sort_keys=True, default=str)
                ]
                if keep(unit, pattern, label, py['http'][0]):
                    recorded.append(
                        dict(
                            method=method,
                            target=target,
                            body=body,
                            headers={k: ('@admin' if v == os.environ['ADMIN_KEY'] else v) for k, v in extra.items()},
                            status=py['http'][0],
                            expected=py['http'][2],
                        )
                    )
                if (
                    method == 'POST'
                    and label == 'valid'
                    and pattern in ('/v1/goals', '/v1/folders', '/v2/chat-sessions', '/v1/advice')
                ):
                    creates.append(record_create(pattern, body, py))
                tally['total'] += 1
                tally['match'] += not diff
                tally.update(diff)
                print(method, pattern, label, py['http'][0], go['http'][0], diff, flush=True)
                print(json.dumps([method, target, label, body, extra, py, go], default=str), file=log, flush=True)
    name = 'writes.json' if os.environ['COHORT'] == '5' else 'extended.json'
    (OUT / name).write_text('[\n' + ',\n'.join(json.dumps(row, separators=(',', ':')) for row in recorded) + '\n]\n')
    (OUT / 'creates.json').write_text(json.dumps(creates, separators=(',', ':')) + '\n')
    print('Writes', dict(tally))
    return int(tally['total'] != tally['match'])


if __name__ == '__main__':
    raise SystemExit(run())
