"""Record Python's answers for GET /v1/knowledge-graph/canonical (SCA-9284).

Seeds each case into a Firestore emulator, serves the request through routers/knowledge_graph.py
with only the auth and rate-limit dependency replaced, and counts the reads Python bills the way
docstore.Accounting counts Go's: one per document a query returns (at least one per query), one
per document a lookup asks for, found or missing. Writes the cases the Go store test replays.
Usage, from backend-go:
  scripts/with-firestore.sh env ENCRYPTION_SECRET=<any 32+ chars> ADMIN_KEY=<any> \
    GOOGLE_CLOUD_PROJECT=demo-kg-oracle MEMORY_V3_CURSOR_SECRET=synthetic-cursor-key \
    ../backend/.venv/bin/python scripts/parity/kg_canonical_oracle.py
"""

import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'backend'))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from google.cloud.firestore_v1 import client as fs_client  # noqa: E402
from google.cloud.firestore_v1 import document as fs_document  # noqa: E402
from google.cloud.firestore_v1 import query as fs_query  # noqa: E402

import routers.knowledge_graph as kg_router  # noqa: E402
import utils.memory.canonical_graph as canonical_graph  # noqa: E402
from database._client import get_firestore_client  # noqa: E402

OWNER = 'uid-kg-canonical'
OUT = Path(__file__).resolve().parents[2] / 'internal/adapters/insightstore/testdata/canonical.json'
NOW = datetime(2026, 12, 15, 12, 0, 0, 123456, tzinfo=timezone.utc)
PLAN_V1 = 'c8bd11c9910dddf08477533ccc48367f49b3c92cce234cfc78f1b2d18c9f7981'
PLAN_V2 = '15a8c9ad753abbb6c00ebb3256126c9fe0e42847804ac72077837899444fa18f'
READS = [0]


class _AnyDatetime(type):
    def __instancecheck__(cls, value):
        return isinstance(value, datetime)


class FixedDatetime(datetime, metaclass=_AnyDatetime):
    """canonical_graph's clock, frozen at NOW so cursors are byte-comparable; isinstance is unchanged."""

    @classmethod
    def now(cls, tz=None):
        return NOW if tz is not None else NOW.replace(tzinfo=None)


def count_reads():
    stream, get, get_all = fs_query.Query.stream, fs_document.DocumentReference.get, fs_client.Client.get_all

    def counted_stream(self, *args, **kwargs):
        n = 0
        for snapshot in stream(self, *args, **kwargs):
            n += 1
            READS[0] += 1
            yield snapshot
        if n == 0:
            READS[0] += 1

    def counted_get(self, *args, **kwargs):
        READS[0] += 1
        return get(self, *args, **kwargs)

    def counted_get_all(self, references, *args, **kwargs):
        for snapshot in get_all(self, references, *args, **kwargs):
            READS[0] += 1
            yield snapshot

    fs_query.Query.stream, fs_document.DocumentReference.get = counted_stream, counted_get
    fs_client.Client.get_all = counted_get_all


def ts(seconds_ago):
    return {'$ts': (NOW - timedelta(seconds=seconds_ago)).isoformat().replace('+00:00', 'Z')}


def head(seq=1, **over):
    row = {'uid': OWNER, 'source': 'memory_state_head', 'schema_version': 1, 'account_generation': 1,
           'commit_sequence': seq, 'head_commit_id': 'synthetic-head'}
    row.update(over)
    return row


def item(memory_id, seconds_ago, **over):
    row = {'uid': OWNER, 'memory_id': memory_id, 'account_generation': 1, 'status': 'active', 'tier': 'long_term',
           'processing_state': 'processed', 'source_state': 'active', 'updated_at': ts(seconds_ago),
           'promotion': {}, 'content': f'Synthetic  {memory_id}', 'sensitivity_labels': []}
    row.update(over)
    return row


def asserted(memory_id, seconds_ago, version, args, **over):
    plan = PLAN_V1 if version.endswith('v1') else PLAN_V2
    row = item(memory_id, seconds_ago, graph_ready=True, graph_assertion_id=f'assertion-{memory_id}',
               graph_plan_hash=plan, item_revision=1, content_hash='content-hash', ledger_commit_id='synthetic-head',
               ledger_sequence=1, subject_entity_id='user', predicate='visited', arguments=args,
               evidence=[{'evidence_id': 'evidence'}])
    row.update(over)
    data = {'schema_version': version, 'uid': OWNER, 'memory_id': memory_id, 'assertion_id': f'assertion-{memory_id}',
            'item_revision': 1, 'content_hash': 'content-hash', 'evidence_ids': ['evidence'],
            'subject_entity_id': 'user', 'predicate': 'visited', 'arguments': args, 'graph_plan_hash': plan,
            'commit_id': 'synthetic-head', 'commit_sequence': 1, 'created_at': ts(seconds_ago)}
    if version.endswith('v2'):
        data['subject'] = {'entity_id': 'user', 'label': 'User', 'node_type': 'person'}
        data['object'] = {'entity_id': 'ent_c0e923aaa0e2e6046a68', 'label': 'Café', 'node_type': 'place'}
        data['qualifiers'] = args
    return row, data


def mixed():
    docs = {'memory_state/head': head()}
    for memory_id, ago, over in [
        ('a', 10, {}), ('b', 20, {'content': '   '}), ('c', 30, {'sensitivity_labels': ['credential']}),
        ('d', 40, {'promotion': {'is_locked': True}}), ('e', 50, {'promotion': {'user_review': False}}),
        ('f', 60, {'source_state': 'superseded'}), ('g', 70, {'content': 7}), ('h', 80, {'uid': 'someone-else'}),
        ('i', 90, {'account_generation': 2}), ('j', 100, {'sensitivity_labels': 'none'}),
        ('k', 110, {'content': 'x' * 300}),
    ]:
        docs[f'memory_items/{memory_id}'] = item(memory_id, ago, **over)
    for memory_id, ago, version, args in [('v1', 5, 'canonical_memory_graph_assertion.v1', {'place': 'Café'}),
                                          ('v2', 6, 'canonical_memory_graph_assertion.v2', {'x' * 64: 1.0})]:
        row, data = asserted(memory_id, ago, version, args)
        docs[f'memory_items/{memory_id}'] = row
        docs[f'memory_graph_assertions/{memory_id}'] = data
    row, data = asserted('stale', 7, 'canonical_memory_graph_assertion.v1', {'place': 'Café'}, item_revision=2)
    docs['memory_items/stale'], docs['memory_graph_assertions/stale'] = row, data
    row, _ = asserted('noassert', 8, 'canonical_memory_graph_assertion.v1', {'place': 'Café'}, content=None)
    docs['memory_items/noassert'] = row
    return docs


def deep(hidden, shown, *, start=1000):
    """`hidden` restricted items newest, then `shown` eligible ones: a page that scans past them."""
    return {'docs': {'memory_state/head': head()},
            'bulk': [{'prefix': 'r', 'count': hidden, 'start': start,
                      'template': item('', 0, sensitivity_labels=['credential'])},
                     {'prefix': 's', 'count': shown, 'start': start + hidden,
                      'template': item('', 0)}]}


CASES = [
    {'name': 'no head', 'docs': {}},
    {'name': 'malformed head', 'docs': {'memory_state/head': head(commit_sequence='1')}},
    {'name': 'empty atlas', 'docs': {'memory_state/head': head()}},
    {'name': 'mixed default limit', 'docs': mixed()},
    {'name': 'mixed limit 2', 'docs': mixed(), 'limit': 2},
    {'name': 'mixed limit 2 next page', 'docs': mixed(), 'limit': 2, 'cursor': 'previous'},
    {'name': 'stale cursor', 'docs': {**mixed(), 'memory_state/head': head(2)}, 'limit': 2, 'cursor': 'case:mixed limit 2'},
    {'name': 'blank cursor', 'docs': mixed(), 'raw_query': 'cursor=%20'},
    {'name': 'garbage cursor', 'docs': mixed(), 'raw_query': 'cursor=v3.abc'},
    {'name': 'limit 0', 'docs': mixed(), 'raw_query': 'limit=0'},
    {'name': 'limit 501', 'docs': mixed(), 'raw_query': 'limit=501'},
    {'name': 'one full window', **deep(0, 201)},
    {'name': 'exactly limit rows', **deep(0, 200)},
    {'name': '5,100 hidden then 3 shown', **deep(5100, 3)},
    {'name': '5,100 hidden then 12 shown, limit 10', **deep(5100, 12), 'limit': 10},
    {'name': '5,100 hidden then 12 shown, limit 10, next page', **deep(5100, 12), 'limit': 10, 'cursor': 'previous'},
    {'name': '6,000 hidden then nothing', **deep(6000, 0)},
    {'name': 'limit 500 over 1,200 shown', **deep(0, 1200), 'limit': 500},
    {'name': 'limit 500 over 501 shown', **deep(0, 501), 'limit': 500},
    {'name': 'limit 500 over 499 hidden and 2 shown', **deep(499, 2), 'limit': 500},
    {'name': 'limit 500 over 1,002 hidden', **deep(1002, 0), 'limit': 500},
]


def to_firestore(value):
    if isinstance(value, dict):
        if set(value) == {'$ts'}:
            return datetime.fromisoformat(value['$ts'].replace('Z', '+00:00'))
        return {k: to_firestore(v) for k, v in value.items()}
    if isinstance(value, list):
        return [to_firestore(v) for v in value]
    return value


def expand(case):
    docs = dict(case.get('docs', {}))
    for bulk in case.get('bulk', []):
        for i in range(bulk['count']):
            memory_id = f"{bulk['prefix']}{i:05d}"
            row = dict(bulk['template'], memory_id=memory_id, updated_at=ts(bulk['start'] + i),
                       content=f'Synthetic {memory_id}')
            docs[f'memory_items/{memory_id}'] = row
    return docs


def seed(db, docs):
    user = db.collection('users').document(OWNER)
    host, project = os.environ['FIRESTORE_EMULATOR_HOST'], os.environ['GOOGLE_CLOUD_PROJECT']
    wipe = urllib.request.Request(f'http://{host}/emulator/v1/projects/{project}/databases/(default)/documents',
                                  method='DELETE')
    urllib.request.urlopen(wipe).read()
    items = list(docs.items())
    for i in range(0, len(items), 400):
        batch = db.batch()
        for path, fields in items[i:i + 400]:
            batch.set(user.collection(path.split('/')[0]).document(path.split('/')[1]), to_firestore(fields))
        batch.commit()


def main():
    canonical_graph.datetime = FixedDatetime
    app = FastAPI()
    app.include_router(kg_router.router)
    route = next(r for r in kg_router.router.routes if getattr(r, 'path', '') == '/v1/knowledge-graph/canonical')
    uid_dep = next(d.call for d in route.dependant.dependencies if d.name == 'uid')
    app.dependency_overrides[uid_dep] = lambda: OWNER
    http = TestClient(app, raise_server_exceptions=False)
    db = get_firestore_client()
    count_reads()
    out, cursors = [], {}
    for case in CASES:
        docs = expand(case)
        seed(db, docs)
        query = case.get('raw_query')
        if query is None:
            params = []
            if 'limit' in case:
                params.append(f"limit={case['limit']}")
            if case.get('cursor'):
                source = out[-1]['name'] if case['cursor'] == 'previous' else case['cursor'].removeprefix('case:')
                params.append('cursor=' + urllib.parse.quote(cursors[source], safe=''))
            query = '&'.join(params)
        READS[0] = 0
        reply = http.get('/v1/knowledge-graph/canonical' + ('?' + query if query else ''))
        body = reply.json()
        if isinstance(body, dict) and body.get('next_cursor'):
            cursors[case['name']] = body['next_cursor']
        stored = {k: v for k, v in case.items() if k not in ('cursor',)}
        out.append({**stored, 'query': query, 'status': reply.status_code, 'body': body,
                    'state_header': reply.headers.get('x-omi-knowledge-graph-state'), 'python_reads': READS[0]})
        print(f"{case['name']}: {reply.status_code} reads={READS[0]}", file=sys.stderr)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    # One case per line keeps the diff of a re-recording readable.
    lines = ',\n'.join(json.dumps(c, ensure_ascii=False, sort_keys=True, separators=(',', ':')) for c in out)
    head_line = json.dumps({'now': NOW.isoformat().replace('+00:00', 'Z'), 'owner': OWNER})[:-1]
    OUT.write_text(f'{head_line}, "cases": [\n{lines}\n]}}\n')


if __name__ == '__main__':
    main()
